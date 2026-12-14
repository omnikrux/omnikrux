"""Automatic evidence from Monitoring and Calendar, both through the hub relay and read only: alert
rules, contact points, what is owed, silences and the on-call rota, turned into dated checks. A
fix is made in the owning app; Compliance changes nothing there. A scan keeps counts and ids."""

import asyncio
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from omnikrux.compliance.access import STALE, _relay, _some
from omnikrux.compliance.checks import BY_ID, Check, Unread, _result, _task

WORKED_WITHIN = timedelta(days=90)
OWED_LIMIT = timedelta(hours=1)
SILENCE_LIMIT = timedelta(days=30)
EVALUATED = timedelta(minutes=15)  # or two evaluation intervals, when that is longer
HEALTHY = {"ok", "pending", "firing", "no_data"}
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
CHECKS = (RULES, CONTACTS, NOTIFIED, SILENCES, ROTA)
BY_ID.update({c.id: c for c in CHECKS})  # none of these can be attested
# shortcut: no capacity check, add one when alert rules carry a kind.
# shortcut: M3 looks back only as far as Monitoring keeps history (7 days), not the whole
# audit period; the daily scans add up to the longer record.


async def read(state: Any, now: datetime) -> dict:
    monitoring, calendar = await asyncio.gather(
        _relay(state, "monitoring/evidence", "Monitoring"),
        _relay(state, "calendar/evidence", "Calendar"),
    )
    return {"read_at": now.isoformat(), "monitoring": monitoring, "calendar": calendar}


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


def _tool_rules(rules: list[dict]) -> None:
    """A rule that runs in Prometheus or Loki sends through its own tool: what it sent and whether
    it got there is not ours to see, so it never passes."""
    names = [r["name"] for r in rules if r["engine"] == "tool"]
    if names:
        raise Unread(
            "These rules run in their own tool, so their notifications can't be seen from "
            f"here: {_some(names)}."
        )


def _rules(m: dict, cluster_id: str, now: datetime) -> str:
    found, broken = [], []
    for rule in (r for r in m["rules"] if not r["paused"]):
        for p in rule["projects"]:
            if p["cluster_id"] != cluster_id:
                continue
            last = p["last_eval_at"]
            due = max(EVALUATED, timedelta(seconds=2 * rule["every_seconds"]))
            if p["state"] in HEALTHY and last and now - datetime.fromisoformat(last) <= due:
                found.append(rule["name"])
            else:
                broken.append(f"{rule['name']} in {p['name']} ({p['state'].replace('_', ' ')})")
    if found:
        return f"Active alert rules evaluated: {len(found)}."
    _cut(m)
    if broken:
        raise Failed("No active rule reaches its alert tool: " + _some(broken) + ".")
    raise Failed("No alert rule is active for a project of this cluster.")


class Failed(Exception):
    pass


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
    if bad:
        raise Failed(_some(bad) + ".")
    _cut(m)
    _tool_rules(active)
    return f"Each of {len(active)} active rules sends to a contact point that worked in 90 days."


def _notified(m: dict, now: datetime) -> str:
    names = {c["id"]: c["name"] for c in m["contacts"]}
    late = [
        f"{o['rule']} to {names.get(o['contact_id'], 'a removed contact point')}"
        f" (owed since {o['created_at'][:16].replace('T', ' ')} UTC)"
        for o in m["owed"]
        if now - datetime.fromisoformat(o["created_at"]) > OWED_LIMIT
    ]
    unsent = [
        f"{u['rule']} fired {u['at'][:16].replace('T', ' ')} UTC and sent nothing"
        for u in m["unsent"]
    ]
    if late or unsent:
        raise Failed(_some(late + unsent) + ".")
    active = _active(m)
    _cut(m)
    if m["unproven"]:
        raise Unread(
            f"{m['unproven']} alerts fired before their rule was last changed or removed, so "
            "whether they were sent can't be told."
        )
    _tool_rules(active)
    return (
        f"Nothing is owed. In the last {m['history_days']} days, which Monitoring keeps, "
        f"{m['fired']} alerts fired and each sent a notification."
    )


def _silences(m: dict, now: datetime) -> str:
    old = [
        f"{s['matchers']} on {s['where']}, since {s['starts_at'][:10]}, by {s['created_by']}"
        for s in m["silences"]
        if now - datetime.fromisoformat(s["starts_at"]) > SILENCE_LIMIT
    ]
    if old:
        raise Failed("; ".join(old[:5]) + (f"; and {len(old) - 5} more" if len(old) > 5 else ""))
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

    wrong = []
    if len(c["people"]) < 2:
        who = ", ".join(c["people"]) or "nobody"
        wrong.append(f"Only {who} is on the rota for the next {c['days']} days")
    holes = [f"{when(g['start'])} to {when(g['end'])}" for g in c["gaps"]]
    if holes:
        wrong.append(f"Nobody is on call ({c['zone']}): {_some(holes)}")
    if wrong:
        raise Failed(". ".join(wrong) + ".")
    if c["truncated"]:
        raise Unread("Only part of the rota's gaps was read.")
    return f"{len(c['people'])} people cover every hour of the next {c['days']} days."


def _judge(check: Check, test, target=None, title=None) -> dict:
    try:
        return _result(check, "pass", test(), target, title)
    except Failed as exc:
        return _result(check, "fail", str(exc), target, title)
    except NotSetUp as exc:
        return _result(check, "fail", f"Not set up: {exc}", target, title)
    except Unread as exc:
        return _result(check, "unread", str(exc), target, title)
    except (TypeError, ValueError, AttributeError, KeyError):  # a wrong shape never passes
        return _result(check, "unread", "The app gave a value this can't read.", target, title)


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
    out.append(_judge(NOTIFIED, lambda: _notified(monitoring(), now)))
    out.append(_judge(SILENCES, lambda: _silences(monitoring(), now)))
    out.append(_judge(ROTA, lambda: _rota(_current(v["calendar"], "Calendar", now), now)))
    return out


def kept(v: dict) -> dict:
    """What a scan keeps as evidence: dated counts and ids."""
    m, c = v["monitoring"], v["calendar"]
    if m and "error" not in m:
        m = {
            "read_at": m.get("read_at"),
            "rules": [{"id": r.get("id"), "paused": r.get("paused")} for r in m.get("rules") or []],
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
    return {"read_at": v["read_at"], "monitoring": m, "calendar": c}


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
