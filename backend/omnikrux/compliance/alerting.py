"""Automatic evidence from Monitoring and Calendar, both through the hub relay and read only: alert
rules, contact points, what is owed, silences and the on-call rota, turned into dated checks. A
fix is made in the owning app; Compliance changes nothing there. A scan keeps counts and ids, and a
ledger: which stretches of time Monitoring's history covered and what was not sent, so M3 can
answer for the whole audit period although Monitoring keeps only 7 days."""

import asyncio
import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from omnikrux.compliance.access import STALE, _relay, _some
from omnikrux.compliance.changes import window
from omnikrux.compliance.checks import BY_ID, Check, Unread, _result, _task
from omnikrux.compliance.models import Scan

WORKED_WITHIN = timedelta(days=90)
OWED_LIMIT = timedelta(hours=1)
SILENCE_LIMIT = timedelta(days=30)
EVALUATED = timedelta(minutes=15)  # or two evaluation intervals, when that is longer
HEALTHY = {"ok", "pending", "firing", "no_data"}
CLOCKS = timedelta(minutes=5)  # how far Monitoring's clock may lag behind ours
LEDGER_KEPT = timedelta(days=1100)  # longer than any audit period
LEDGER_BAD = 500  # the newest; one is enough to fail
HEADER = ["scan", "when (UTC)", "target", "status", "title", "found"]


def _check(cid: str, title: str, controls: tuple, app: str, *steps: str) -> Check:
    link = {"href": f"#/{app.lower()}", "label": f"Open {app}"}
    return Check(cid, title, "warning", controls, _task(*steps) | {"link": link}, None)


RULES = _check(
    "M1",
    "Has an active alert rule that reaches its alert tool",
    ("OPS-10",),
    "Monitoring",
    "Add an alert rule to a project of this cluster, or resume a paused one.",
    "Check the project's source answers, so the rule is evaluated.",
)
CONTACTS = _check(
    "M2",
    "Every active alert rule sends to a contact point that works",
    ("OPS-10", "INC-2"),
    "Monitoring",
    "Give each listed rule a contact point.",
    "Test the contact point, so a delivery that works is recorded.",
)
NOTIFIED = _check(
    "M3",
    "Every alert that fired sent its notification",
    ("INC-2", "INC-3"),
    "Monitoring",
    "Fix the contact point each listed notification waits for, then test it.",
    "A day is covered only when a scan read complete history for it: keep the daily scan on.",
    "Accept what can't be changed any more as a risk with the reason.",
)
SILENCES = _check(
    "M4",
    "No silence has been active for more than 30 days",
    ("INC-2",),
    "Monitoring",
    "End each listed silence, or replace it with a change to the rule.",
)
ROTA = _check(
    "M5",
    "Somebody is on call at every hour of the next 14 days",
    ("INC-1", "INC-3"),
    "Calendar",
    "Put at least two people on the on-call rota.",
    "Cover each listed time, days off included.",
)
CAPACITY = _check(
    "M6",
    "Has an alert rule that watches capacity",
    ("OPS-1",),
    "Monitoring",
    "Add an alert rule on disk, memory, CPU or volume fill that queries this source.",
    'If a rule already watches it under another metric name, put "[capacity]" in its name.',
)
CHECKS = (RULES, CONTACTS, NOTIFIED, SILENCES, ROTA, CAPACITY)
BY_ID.update({c.id: c for c in CHECKS})  # none of these can be attested


async def read(state: Any, now: datetime) -> dict:
    async with state.sessionmaker() as session:
        span = await window(session, now.date())
        held = func.json_extract(Scan.facts, "$.alerting.ledger")
        before = await session.scalar(
            select(held).where(held.is_not(None)).order_by(Scan.finished_at.desc()).limit(1)
        )
    monitoring, calendar = await asyncio.gather(
        _relay(state, "monitoring/evidence", "Monitoring"),
        _relay(state, "calendar/evidence", "Calendar"),
    )
    return {
        "read_at": now.isoformat(),
        "monitoring": monitoring,
        "calendar": calendar,
        "since": span and span[0].isoformat(),
        "ledger": advance(json.loads(before) if before else None, monitoring, now),
    }


def advance(before: dict | None, got: dict | None, now: datetime) -> dict:
    """The ledger with what this read adds: the failures it saw, and the time it speaks for, only
    when nothing in it was cut or unproven."""
    old = before or {"covered": [], "bad": []}
    try:
        m = _current(got, "Monitoring", now)
        bad = [
            {"what": f"{u['rule']} fired {_stamp(u['at'])} and sent nothing", "at": u["at"]}
            for u in m["unsent"]
        ]
        active = [r for r in m["rules"] if not r["paused"]]
        unknown = False
        for r in (r for r in active if r["engine"] == "tool"):
            state, why = _delivered(r)
            if state == "failed":
                when = r["delivery"].get("failed_at")
                day = (when or m["read_at"])[:10]
                # the counts in `why` change daily, which would list one failure again and again
                said = "notifications were given up on" if when else why
                bad.append({"what": f"{r['name']} on {day}: {said}", "at": day + "T00:00:00+00:00"})
            unknown = unknown or state == "unknown"
        span = []
        _, broken = _evaluated(m["rules"], lambda p: True, now)  # a rule not running: no data
        if active and not (m["truncated"] or m["unproven"] or unknown or broken):
            start = datetime.fromisoformat(m["history_from"])
            end = datetime.fromisoformat(m["read_at"]) - OWED_LIMIT
            span = [[start.isoformat(), end.isoformat()]] if start < end else []
        oldest = now - LEDGER_KEPT
        merged: list[list[datetime]] = []
        for a, b in sorted(
            [datetime.fromisoformat(a), datetime.fromisoformat(b)] for a, b in old["covered"] + span
        ):
            if merged and a <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], b)
            elif b > oldest:
                merged.append([a, b])
        seen = {b["what"]: b for b in old["bad"] + bad}
        kept_bad = sorted(seen.values(), key=lambda b: datetime.fromisoformat(b["at"]))
        return {
            "covered": [[a.isoformat(), b.isoformat()] for a, b in merged],
            "bad": [b for b in kept_bad if datetime.fromisoformat(b["at"]) > oldest][-LEDGER_BAD:],
        }
    except (NotSetUp, Unread, TypeError, ValueError, AttributeError, KeyError):
        return old


def _stamp(at: str) -> str:
    return f"{at[:16].replace('T', ' ')} UTC"


def _delivered(rule: dict) -> tuple[str, str]:
    got = rule.get("delivery") or {}
    return got.get("state", "unknown"), got.get("why") or "Monitoring did not say"


def _coverage(covered: list, since: date, now: datetime) -> tuple[str, bool]:
    """Which days from `since` to today the history covers, in words, and whether all of them."""
    spans = [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in covered]
    days, holes = 0, []
    day = since
    while day <= now.date():
        start = datetime.combine(day, time(), UTC)
        end = min(start + timedelta(days=1), now - OWED_LIMIT - CLOCKS)
        if start < end:
            days += 1
            if not any(a <= start and b >= end for a, b in spans):
                if holes and holes[-1][1] == day - timedelta(days=1):
                    holes[-1][1] = day
                else:
                    holes.append([day, day])
        day += timedelta(days=1)
    missing = sum((b - a).days + 1 for a, b in holes)
    words = f"Since {since}, {days - missing} of {days} days are covered."
    if holes:
        named = [str(a) if a == b else f"{a} to {b}" for a, b in holes]
        words += f" Not covered: {_some(named)}."
    return words, not holes


def _current(got: dict | None, app: str, now: datetime) -> dict:
    """The read, or Unread (why) / NotSetUp. Never an old one."""
    if got is None:
        raise NotSetUp(f"the {app} app is not installed.")
    if "error" in got:
        raise Unread(got["error"])
    if now - datetime.fromisoformat(got["read_at"]) > STALE:
        raise Unread(f"The {app} app's answer is from {got['read_at'][:10]}, over two days ago.")
    return got


class NotSetUp(Exception):
    pass


def _cut(m: dict) -> None:
    if m["truncated"]:
        raise Unread("Only part of what Monitoring holds was read.")


def _active(m: dict) -> list[dict]:
    active = [r for r in m["rules"] if not r["paused"]]
    if not active:
        _cut(m)
        raise NotSetUp("no alert rule is active.")
    return active


def _evaluated(rules: list[dict], mine, now: datetime, healthy=None) -> tuple[list[str], list[str]]:
    """The active rules `mine` picks a project of: those evaluated lately, and those not."""
    found, broken = [], []
    for rule in (r for r in rules if not r["paused"]):
        for p in rule["projects"]:
            if not mine(p):
                continue
            last = p["last_eval_at"]
            due = max(EVALUATED, timedelta(seconds=2 * rule["every_seconds"]))
            if (
                p["state"] in (healthy or HEALTHY)
                and last
                and now - datetime.fromisoformat(last) <= due
            ):
                found.append(rule["name"])
            else:
                broken.append(f"{rule['name']} in {p['name']} ({p['state'].replace('_', ' ')})")
    return found, broken


def _rules(m: dict, cluster_id: str, now: datetime) -> str:
    found, broken = _evaluated(m["rules"], lambda p: p["cluster_id"] == cluster_id, now)
    if found:
        return f"Active alert rules evaluated: {len(found)}."
    _cut(m)
    if broken:
        raise Failed("No active rule reaches its alert tool: " + _some(broken) + ".")
    raise Failed("No alert rule is active for a project of this cluster.")


def _sends(rule: dict) -> bool:
    if rule["engine"] == "tool":
        return _delivered(rule)[0] != "failed"
    return bool(rule["contact_ids"])


def _capacity(m: dict, source_id: str, now: datetime) -> str:
    watching = [r for r in m["rules"] if r["capacity"]]
    rules = [r for r in watching if _sends(r)]
    # a capacity rule that reads no data watches nothing
    found, broken = _evaluated(
        rules, lambda p: p["source_id"] == source_id, now, HEALTHY - {"no_data"}
    )
    if found:
        return f"Capacity alert rules evaluated: {_some(sorted(set(found)))}."
    _cut(m)
    broken += [
        f"{r['name']} (sends nowhere)"
        for r in watching
        if r not in rules
        and not r["paused"]
        and any(p["source_id"] == source_id for p in r["projects"])
    ]
    if broken:
        raise Failed("No capacity rule reaches its alert tool: " + _some(broken) + ".")
    raise Failed(
        "No alert rule watches disk, memory, CPU or volume fill of this source. Add one, or "
        'put "[capacity]" in the name of the rule that does.'
    )


class Failed(Exception):
    def __init__(self, said: str, anon: str | None = None) -> None:
        super().__init__(said)
        self.anon = anon or said  # the same without people's names


def _contacts(m: dict, now: datetime) -> str:
    active = _active(m)
    points = {c["id"]: c for c in m["contacts"]}
    bad = []
    for rule in (r for r in active if r["engine"] != "tool"):
        mine = [points[i] for i in rule["contact_ids"] if i in points]
        if any(
            c["last_ok_at"] and now - datetime.fromisoformat(c["last_ok_at"]) <= WORKED_WITHIN
            for c in mine
        ):
            continue
        if len(mine) < len(rule["contact_ids"]):
            _cut(m)  # the point that works may be among those left out
        where = ", ".join(p["name"] for p in rule["projects"] if p["name"])
        name = f"{rule['name']} in {where}" if where else rule["name"]
        if not mine:
            bad.append(f"{name} (no contact point)")
        else:
            points_named = ", ".join(c["name"] for c in mine)
            bad.append(f"{name} ({points_named}: no delivery that worked on record in 90 days)")
    unsure = []
    for rule in (r for r in active if r["engine"] == "tool"):
        state, why = _delivered(rule)
        if state == "failed":
            bad.append(f"{rule['name']} ({why})")
        elif state != "ok":
            unsure.append(f"{rule['name']} ({why})")
    if bad:
        anon = f"{len(bad)} active rules have no delivery that worked on record."
        raise Failed(_some(bad) + ".", anon)
    _cut(m)
    if unsure:
        said = f"Delivery of rules that run in their tool isn't proven: {_some(unsure)}."
        raise Unread(said, f"Delivery of {len(unsure)} rules that run in their tool isn't proven.")
    return f"Each of {len(active)} active rules sends to a contact point that worked in 90 days."


def _notified(v: dict, now: datetime) -> str:
    since = date.fromisoformat(v["since"]) if v["since"] else None
    start = since or (now - timedelta(days=7)).date()
    ledger = v["ledger"]
    wrong = [b["what"] for b in ledger["bad"] if b["at"][:10] >= start.isoformat()]
    # a read can't speak for the whole of the day 7 days back
    words, whole = _coverage(ledger["covered"], since or (now - timedelta(days=6)).date(), now)
    if not since:
        words = "No audit period is open, so this looks at the last 7 days."
    got = v["monitoring"]
    if got and "error" not in got:
        names = {c["id"]: c["name"] for c in got["contacts"]}
        wrong += [
            f"{o['rule']} to {names.get(o['contact_id'], 'a removed contact point')}"
            f" (owed since {_stamp(o['created_at'])})"
            for o in got["owed"]
            if now - datetime.fromisoformat(o["created_at"]) > OWED_LIMIT
        ]
    if wrong:
        anon = f"{len(wrong)} notifications are owed or were not sent. {words}"
        raise Failed(f"{_some(wrong)}. {words}", anon)
    m = _current(got, "Monitoring", now)
    active = _active(m)
    _cut(m)
    if m["unproven"]:
        raise Unread(
            f"{m['unproven']} alerts fired before their rule was last changed or removed, or run "
            f"in a tool whose delivery isn't proven, so whether they were sent can't be told. {words}"
        )
    unsure = [f"{r['name']} ({_delivered(r)[1]})" for r in active
              if r["engine"] == "tool" and _delivered(r)[0] == "unknown"]  # fmt: skip
    if unsure:
        said = f"Delivery of these can't be read: {_some(unsure)}. {words}"
        raise Unread(said, f"Delivery of {len(unsure)} rules can't be read. {words}")
    if not whole:
        raise Unread(f"Nothing unsent was seen, but not every day is covered. {words}")
    return f"Nothing is owed and every alert seen sent its notification. {words}"


def _silences(m: dict, now: datetime) -> str:
    old = [
        f"{s['matchers']} on {s['where']}, since {s['starts_at'][:10]}, by {s['created_by']}"
        for s in m["silences"]
        if now - datetime.fromisoformat(s["starts_at"]) > SILENCE_LIMIT
    ]
    if old:
        more = f"; and {len(old) - 5} more" if len(old) > 5 else ""
        anon = f"{len(old)} silences have been active for more than 30 days."
        raise Failed("; ".join(old[:5]) + more, anon)
    _cut(m)
    if m["problems"]:
        raise Unread("Not every silence was read: " + _some(m["problems"]))
    _active(m)
    return f"{len(m['silences'])} silences are active, none for more than 30 days."


def _rota(c: dict, now: datetime) -> str:
    if not c["configured"]:
        raise NotSetUp("Calendar has no on-call rota.")
    zone = ZoneInfo(c["zone"])

    def when(stamp: str) -> str:
        t = datetime.fromisoformat(stamp).astimezone(zone)
        return f"{t:%a} {t.day} {t:%b %H:%M}"

    wrong, few = [], []
    if len(c["people"]) < 2:
        who = ", ".join(c["people"]) or "nobody"
        wrong.append(f"Only {who} is on the rota for the next {c['days']} days")
        few.append(f"People on the rota for the next {c['days']} days: {len(c['people'])}")
    holes = [f"{when(g['start'])} to {when(g['end'])}" for g in c["gaps"]]
    if holes:
        wrong.append(f"Nobody is on call ({c['zone']}): {_some(holes)}")
    if wrong:
        anon = ". ".join(few + wrong[len(few) :]) + "."
        raise Failed(". ".join(wrong) + ".", anon)
    if c["truncated"]:
        raise Unread("Only part of the rota's gaps was read.")
    return f"{len(c['people'])} people cover every hour of the next {c['days']} days."


def _judge(check: Check, test, target=None, title=None) -> dict:
    try:
        said = test()  # a pass names nobody
        return _result(check, "pass", said, target, title, said)
    except Failed as exc:
        return _result(check, "fail", str(exc), target, title, exc.anon)
    except NotSetUp as exc:
        said = f"Not set up: {exc}"
        return _result(check, "fail", said, target, title, said)
    except Unread as exc:
        return _result(check, "unread", str(exc), target, title, exc.anon)
    except (TypeError, ValueError, AttributeError, KeyError):  # a wrong shape never passes
        words = "The app gave a value this can't read."
        return _result(check, "unread", words, target, title, words)


def results(v: dict, clusters: list[dict] | str, now: datetime) -> list[dict]:
    def monitoring() -> dict:
        return _current(v["monitoring"], "Monitoring", now)

    out = []
    if isinstance(clusters, str):
        why = f"The cluster list could not be read: {clusters}"
        out.append(_result(RULES, "unread", why))
    elif not clusters:
        out.append(_result(RULES, "fail", "Not set up: no cluster is connected."))
    else:
        for c in clusters:
            if isinstance(c, dict) and isinstance(c.get("id"), str):
                title = f"{c.get('name') or c['id']}: {RULES.title.lower()}"
                out.append(
                    _judge(RULES, lambda c=c: _rules(monitoring(), c["id"], now), c["id"], title)
                )
    out.append(_judge(CONTACTS, lambda: _contacts(monitoring(), now)))
    out.append(_judge(NOTIFIED, lambda: _notified(v, now)))
    out.append(_judge(SILENCES, lambda: _silences(monitoring(), now)))
    out.append(_judge(ROTA, lambda: _rota(_current(v["calendar"], "Calendar", now), now)))
    try:
        m = monitoring()
        sources = [s for s in m["sources"] if s["type"] == "prometheus"]
        if not sources:
            _cut(m)
            raise NotSetUp("Monitoring has no Prometheus source.")
    except (NotSetUp, Unread, TypeError, KeyError) as exc:

        def why(error: Exception = exc) -> str:
            raise error

        out.append(_judge(CAPACITY, why))
    else:
        for x in sources:
            title = f"{x['name']}: {CAPACITY.title.lower()}"
            test = lambda x=x: _capacity(m, x["id"], now)
            out.append(_judge(CAPACITY, test, x["id"], title))
        if m["truncated"]:  # a source left out has no item of its own

            def cut() -> str:
                raise Unread("Only part of the sources was read.")

            out.append(_judge(CAPACITY, cut))
    return out


def kept(v: dict) -> dict:
    """What a scan keeps as evidence: dated counts and ids."""
    m, c = v["monitoring"], v["calendar"]
    if m and "error" not in m:
        m = {
            "read_at": m.get("read_at"),
            "rules": [
                {k: r.get(k) for k in ("id", "paused", "capacity", "delivery")}
                for r in m.get("rules") or []
            ],
            "sources": m.get("sources"),
            "history_from": m.get("history_from"),
            "contacts": [
                {"id": p.get("id"), "last_ok_at": p.get("last_ok_at")}
                for p in m.get("contacts") or []
            ],
            "owed": len(m.get("owed") or []),
            "fired": m.get("fired"),
            "unsent": len(m.get("unsent") or []),
            "unproven": m.get("unproven"),
            "silences": len(m.get("silences") or []),
            "history_days": m.get("history_days"),
            "truncated": m.get("truncated"),
        }
    if c and "error" not in c:
        c = {k: c.get(k) for k in ("read_at", "zone", "configured", "gaps", "truncated")} | {
            "people": len(c.get("people") or [])
        }
    return {k: v[k] for k in ("read_at", "since", "ledger")} | {"monitoring": m, "calendar": c}


def files(check: Check, scans) -> tuple[list, list]:
    """One check's evidence over the period's scans: rows for the CSV, records for the JSON."""
    rows, records = [], []
    for s in scans:
        read = (s.facts.get("alerting") or {}).get("calendar" if check is ROTA else "monitoring")
        for r in s.results:
            if r["check"] != check.id:
                continue
            when = f"{s.finished_at:%Y-%m-%d %H:%M}"
            rows.append([s.id, when, r["target"] or "", r["status"], r["title"], r["found"]])
            records.append(
                {"scan": s.id, "when": when, "target": r["target"], "status": r["status"],
                 "found": r["found"], "read": read}
            )  # fmt: skip
    return rows, records
