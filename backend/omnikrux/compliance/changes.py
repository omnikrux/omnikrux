"""The change records (G6b, OPS-17): every change to a cluster or a cloud environment since the
earliest open audit period began, from the hub's audit trail, with each cluster's and cloud
environment's second-approver policy from the Kubernetes and Cloud apps through the relay.
Read only: Compliance never changes an approval policy; each fix goes through the owning app.

shortcut: "production" is what the owning app calls production now (a cluster's environment, a
protected cloud environment), not what it was when the change was made; keep the flag in the
audit record when an app starts recording it."""

from datetime import date, datetime
from typing import Any
from urllib.parse import urlencode

from sqlalchemy import select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.compliance.access import _relay
from omnikrux.compliance.checks import Check, _result, _some, _task
from omnikrux.compliance.models import Record
from omnikrux.compliance.security import _words

SECOND = Check(
    "C1", "Production clusters and cloud environments need a second approver", "warning", ("OPS-17",),
    _task("Kubernetes takes a cluster's environment from its kubeconfig context name: put "
          "\"prod\" in each production cluster's context name (a kind cluster is always "
          "development).",
          "Protect each production environment in Cloud (Build, the environment's settings), and "
          "keep it protected: turning protection off fails this check for the audit period.",
          "With compliance mode on, a change to production made in Kubernetes or Cloud then "
          "waits for a second person.",
          "Run the scan again."),
    lambda _: (False, ""),
)  # fmt: skip
ACTORS = Check(
    "C2", "Every change was made by a person or token and approved by someone else on production",
    "warning", ("OPS-17",),
    _task("Find each listed change in the audit trail and record who asked for it and who agreed, "
          "as a record or document under Change management.",
          "Changes by \"local\" come from an install without sign-in: set up sign-in.",
          "If it was expected, accept it as a risk with the reason."),
    lambda _: (False, ""),
)  # fmt: skip
PLANS = Check(
    "C3", "Every cloud apply ran from a saved plan, approved on protected environments", "warning",
    ("OPS-17",),
    _task("Apply cloud changes only from a reviewed plan in Cloud (Build), with compliance mode on "
          "so a protected environment waits for a second person.",
          "Record why each listed apply had no approval, or accept it as a risk."),
    lambda _: (False, ""),
)  # fmt: skip
GLASS = Check(
    "C4", "No change used break-glass", "warning", ("OPS-17",),
    _task("Record why each listed break-glass change was needed (an incident or a Change "
          "management record) and who checked it afterwards.",
          "Change the break-glass password after it was used.",
          "Accept it as a risk with the reason once that is written down."),
    lambda _: (False, ""),
)  # fmt: skip
CHECKS = (SECOND, ACTORS, PLANS, GLASS)
NOT_PEOPLE = {"local": "an install without sign-in", "system": "OmniKrux itself",
              "unknown": "no user or token signs as that now"}  # fmt: skip


async def window(session, today: date) -> tuple[date, date] | None:
    """From the first day of the earliest audit period still open to today; None: none is open."""
    rows = await session.scalars(select(Record).where(Record.kind == "audit-period"))
    starts = [r.fields["from"] for r in rows
              if r.fields.get("status") != "closed" and r.fields["from"] <= today.isoformat()]  # fmt: skip
    return (date.fromisoformat(min(starts)), today) if starts else None


# shortcut: at most 200 pages (about 200,000 changes) a read, the rest said as cut; raise it when
# an install makes more changes than that in its open audit periods.
MAX_PAGES = 200
PLANS_ASKED = 3000  # the plans the Cloud app's evidence takes in one call


async def log(state: Any, start: date, end: date, person=None) -> dict:
    """Every page of the hub's change records from `start` to `end`. A failed first page raises
    (HubAnswered, HubUnreachable); a later one, or more pages than MAX_PAGES, keeps what was read
    and says it as `truncated`. An answer this can't read is {"error": words}."""
    out: dict = {"read_at": None, "changes": [], "sessions": [], "truncated": False}
    after = None
    for _ in range(MAX_PAGES):
        query = {"start": start.isoformat(), "end": end.isoformat()} | (
            {"after": after} if after else {}
        )
        try:
            got = await state.hub.call(
                "GET", f"/internal/compliance/changes?{urlencode(query)}", person=person
            )
        except (HubUnreachable, HubAnswered):
            if after is None:
                raise
            return out | {"truncated": True}
        if not isinstance(got, dict) or not isinstance(got.get("changes"), list):
            if after is None:
                return {"error": "The hub gave an answer this can't read."}
            return out | {"truncated": True}
        out["read_at"] = out["read_at"] or got.get("read_at")
        out["changes"] += got["changes"]
        out["sessions"] += got.get("sessions") or []
        after = got.get("next")
        if not after:  # an older hub with no `next` says a cut read as truncated
            cut = got.get("truncated") or got.get("sessions_truncated")
            return out | {"truncated": bool(cut)}
    return out | {"truncated": True}


async def read(state: Any, now: datetime) -> dict:
    async with state.sessionmaker() as session:
        span = await window(session, now.date())
    changes = None
    if span:
        try:
            changes = await log(state, *span)
        except (HubUnreachable, HubAnswered) as exc:
            changes = {"error": _words(exc, "OmniKrux")}
    plans = sorted({c["plan"] for c in (changes or {}).get("changes", []) if c["plan"]})
    asks = [plans[i : i + PLANS_ASKED] for i in range(0, len(plans), PLANS_ASKED)] or [[]]
    kube = await _relay(state, "kubernetes/evidence", "Kubernetes")
    # one batch at a time: each makes Cloud read its environments again
    clouds = [await _relay(state, "infra/evidence", "Cloud", {"plans": a}) for a in asks]
    bad = [c for c in clouds if c is None or "error" in c]  # None: Cloud is not installed
    cloud = bad[0] if bad else clouds[0] | {"plans": {k: p for c in clouds for k, p in c["plans"].items()}}  # fmt: skip
    return {"window": span and [d.isoformat() for d in span], "changes": changes,
            "kubernetes": kube, "cloud": cloud}  # fmt: skip


def kept(r: dict) -> dict:
    """What a scan keeps: the policies as read and how many changes, never the change list."""
    changes = r["changes"]
    if changes and "error" not in changes:
        changes = {"read_at": changes["read_at"], "count": len(changes["changes"]),
                   "truncated": changes["truncated"],
                   "sessions": len(changes.get("sessions") or [])}  # fmt: skip
    cloud = r["cloud"]
    if cloud and "error" not in cloud:
        cloud = {k: v for k, v in cloud.items() if k != "plans"}
    return r | {"changes": changes, "cloud": cloud}


def _when(c: dict) -> str:
    return c["at"][:16].replace("T", " ")


def _what(c: dict) -> str:
    if c["action"] == "infra_apply":
        return f"apply to {c['name']}"
    if c["action"] == "infra_protect":
        return f"protection {'on' if c['protected'] else 'off'} for {c['name']}"
    where = "/".join(x for x in (c["cluster"], c["namespace"]) if x)
    return f"{c['action']} {c['kind']} {c['name'] or ''} on {where}".replace("  ", " ")


def _said(c: dict) -> str:
    return f"{_when(c)} {_what(c)} by {c['actor']}"


def _policies(r: dict) -> dict:
    """C1, and each change's target: production (True), not (False), or unknown (None)."""
    out: dict = {"missing": [], "unmarked": [], "errors": [], "production": 0, "other": [],
                 "clusters": {}, "environments": {}, "plans": {}}  # fmt: skip
    for app, read, rows in (("Kubernetes", r["kubernetes"], "clusters"),
                            ("Cloud", r["cloud"], "environments")):  # fmt: skip
        if read is None:
            continue  # the app is not installed: nothing of it to check
        if "error" in read:
            out["errors"].append(f"{app}: {read['error']}")
            continue
        for row in read[rows]:
            name = row.get("name") or row.get("label") or row["id"]
            production = row.get("protected", row.get("environment") == "production")
            if row.get("environment") == "unknown":
                out["unmarked"].append(name)
                production = None
            elif production and not row["second_approver"]:
                out["missing"].append(name)
            out["production"] += bool(production)
            if production is False:
                out["other"].append(name)
            out[rows][row["id"]] = production
    if isinstance(r["cloud"], dict):
        out["plans"] = r["cloud"].get("plans", {})
    return out


def _target(c: dict, p: dict) -> bool | None:
    if c["action"] == "infra_apply":
        plan = p["plans"].get(c["plan"])
        return plan and p["environments"].get(plan["environment_id"])
    return p["clusters"].get(c["cluster_id"])


def _verdict(check: Check, bad: list[str], unsure: list[str], why: str, good: str) -> dict:
    if bad:
        said = f"{len(bad)} {why}"  # a change names who made it
        return _result(check, "fail", f"{said}: {_some(bad)}.", anon=f"{said}.")
    if unsure:
        anon = f"Not all could be checked: {len(unsure)}."
        return _result(check, "unread", f"Not all could be checked: {_some(unsure)}.", anon=anon)
    return _result(check, "pass", good, anon=good)


def results(r: dict) -> list[dict]:
    p = _policies(r)
    names = [f"{n} (production not marked)" for n in p["unmarked"]]
    names += [f"{n} (changes go at once)" for n in p["missing"]]
    got = r["changes"]
    read = got is not None and "error" not in got
    # ended: cancelled, never ran
    changes = [c for c in got["changes"] if c["outcome"] != "ended"] if read else []
    cut = ["only the oldest changes were read"] if read and got["truncated"] else []
    names += [f"{_said(c)} (protection turned off)" for c in changes
              if c["action"] == "infra_protect" and c["protected"] is False]  # fmt: skip
    good = (f"All {p['production']} production clusters and environments wait for a second person "
            "on changes made in Kubernetes and Cloud."
            if p["production"] else "No cluster or cloud environment is marked production.")  # fmt: skip
    if p["other"]:
        good += f" Counted as not production: {_some(p['other'])}."
    errors = p["errors"] + cut + ([f"the change log: {got['error']}"] if got and not read else [])
    out = [_verdict(SECOND, names, errors, "without a second approver", good)]
    if not read:
        why = (got or {}).get("error") or "No audit period is open: add one in ISMS, Audit periods."
        return out + [_result(c, "unread", why, anon=why) for c in (ACTORS, PLANS, GLASS)]
    since = f"since {r['window'][0]}"

    bad, unsure = [], list(cut)
    for c in changes:
        production = _target(c, p)
        if c["actor_kind"] in NOT_PEOPLE:
            bad.append(f"{_said(c)} ({NOT_PEOPLE[c['actor_kind']]})")
        elif c["approver"] and c["approver"] == c["actor"]:
            bad.append(f"{_said(c)} (approved by the same person)")
        elif c["action"] == "infra_protect" or c["approver"] or c["break_glass"]:
            continue  # turning protection off is C1's; the person who did it is checked above
        elif production is False:
            continue
        elif production:
            bad.append(f"{_said(c)} (production, no second person)")
        else:
            unsure.append(f"{_said(c)} (production not marked)")
    good = f"All {len(changes)} changes {since} name their person or token and approver."
    out.append(_verdict(ACTORS, bad, unsure, "changes fall short", good))

    applies = [c for c in changes if c["action"] == "infra_apply"]
    bad, unsure = [], list(cut)
    if isinstance(r["cloud"], dict) and "error" in r["cloud"]:
        unsure.append(f"Cloud: {r['cloud']['error']}")
    for c in applies:
        plan = p["plans"].get(c["plan"]) if c["plan"] else None
        if not c["plan"]:
            bad.append(f"{_said(c)} (no plan named)")
        elif plan is None:
            unsure.append(f"{_said(c)} (Cloud no longer has plan {c['plan']})")
        elif plan["audit_id"] != c["id"]:
            bad.append(f"{_said(c)} (not the apply of plan {c['plan']})")
        elif plan["environment_id"] not in p["environments"]:
            unsure.append(f"{_said(c)} (Cloud no longer has its environment)")
        elif p["environments"][plan["environment_id"]] and not (
            plan["decision"] == "approved" or c["break_glass"]
        ):
            bad.append(f"{_said(c)} (protected, the plan was not approved)")
    good = (f"All {len(applies)} cloud applies {since} ran from a saved plan."
            if applies else f"No cloud apply {since}.")  # fmt: skip
    out.append(_verdict(PLANS, bad, unsure, "applies fall short", good))

    glass = [_said(c) for c in changes if c["break_glass"]]
    out.append(
        _verdict(
            GLASS, glass, cut, "changes used break-glass", f"No change {since} used break-glass."
        )
    )
    return out
