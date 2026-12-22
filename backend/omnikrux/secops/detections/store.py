"""Detections (S7c): saving a match, its finding, the bell notice, what the screens and the SIEM
get. One detection per source event; a high or critical one also makes or refreshes a finding."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select

from omnikrux.secops.detections import rules as R
from omnikrux.secops.models import (
    Detection,
    DetectionRule,
    DetectionState,
    Finding,
    new_id,
    utc,
)

log = logging.getLogger(__name__)
KEEP = timedelta(days=90)
NOTICE_EVERY = timedelta(hours=1)
PLACE = "detections"  # the repo id of every detection finding
LOUD = ("high", "critical")
HIDDEN_FIELDS = frozenset(
    {"user", "ka_user", "output", "detail", "details", "message", "proc_cmdline"}
)


async def get(session, key: str) -> dict:
    row = await session.get(DetectionState, key)
    return dict(row.data) if row else {}


async def put(session, key: str, data: dict) -> None:
    row = await session.get(DetectionState, key) or DetectionState(key=key)
    row.data = data
    session.add(row)


async def rule_config(session) -> tuple[set[str], dict[str, dict]]:
    """(rules that are on, settings per rule with defaults left out)."""
    rows = {r.id: r for r in await session.scalars(select(DetectionRule))}
    on = {i for i in R.RULES if i not in rows or rows[i].enabled}
    return on, {i: r.settings for i, r in rows.items()}


def place_text(place: dict) -> str:
    where = place.get("cluster") or place.get("account") or "OmniKrux"
    tail = " / ".join(x for x in (place.get("namespace"), place.get("resource")) if x)
    if not tail and place.get("cluster"):
        return f"{where}, the cluster itself"
    return f"{where}, {tail}" if tail else where


def safe_place(d_source: str, place: dict) -> str:
    """Place text without a cloud resource name (it is often a person): for findings, notices, the SIEM."""
    return place_text({**place, "resource": None} if d_source == "cloud" else place)


def actor_label(kind: str) -> str:
    return "a service" if kind in ("service", "role") else "a user"


def title_of(d: Detection, rule) -> str:
    """The catch-all Falco rule shows the alert's own rule name, so rows tell apart."""
    if d.rule_id == "det.falco-other" and (d.fields or {}).get("falco_rule"):
        return str(d.fields["falco_rule"])
    return rule.title if rule else d.rule_id


def out(d: Detection, hide: bool) -> dict:
    """The list shape. Viewers get "a user" or "a service" and no resource name of a cloud account."""
    rule = R.RULES.get(d.rule_id)
    place = dict(d.place)
    if hide and d.source == "cloud":
        place["resource"] = None
    return {"id": d.id, "time": utc(d.time).isoformat(), "rule_id": d.rule_id,
            "rule_title": title_of(d, rule), "severity": d.severity, "source": d.source,
            "actor": actor_label(d.actor_kind) if hide else d.actor, "actor_kind": d.actor_kind,
            "place": place, "state": d.state, "finding_id": d.finding_id}  # fmt: skip


async def notice_due(session, rule_id: str, place_key: str, now: datetime) -> bool:
    seen = await get(session, "notices")
    seen = {k: v for k, v in seen.items() if now - R.parse_time(v) < NOTICE_EVERY}
    key = f"{rule_id}|{place_key}"
    due = key not in seen
    if due:
        seen[key] = now.isoformat()
    await put(session, "notices", seen)
    return due


async def finding_for(session, d: Detection, now: datetime) -> str:
    """Make or refresh the finding of this rule and place; it links to the latest detection."""
    from omnikrux.secops.scanner import LIVE, due_for

    rule = R.RULES[d.rule_id]
    f = (await session.scalars(select(Finding).where(Finding.repo_id == PLACE, Finding.check_id == d.rule_id,
                                                      Finding.path == d.place_key, Finding.evidence == ""))).first()  # fmt: skip
    where = safe_place(d.source, d.place)
    if f is None:
        f = Finding(id=new_id("fnd"), repo_id=PLACE, check_id=d.rule_id, path=d.place_key, evidence="",
                    area="detections", system="any", target_kind="detection", line=None, edits=[],
                    first_seen=now, status="open", due=due_for(d.severity, now.date()))  # fmt: skip
        session.add(f)
    elif f.status not in LIVE:
        f.status, f.closed_at, f.note = "open", None, "Detected again after it was closed."
        f.due = due_for(d.severity, now.date())
    f.severity, f.title, f.why, f.steps = d.severity, title_of(d, rule), rule.why, rule.check
    f.place, f.last_seen, f.target = where, now, {"place": where, "detection_id": d.id}
    return f.id


class Notice(str):
    """A bell notice text that also says whether its finding is critical."""

    critical = False


async def record(state: Any, session, m: R.Match, source: str, event_id: str, when: datetime,
                 on: set[str]) -> str | None:  # fmt: skip
    """Save one match; the notice text when a new bell notice is due, else None."""
    if m.rule_id not in on:
        return None
    if await session.scalar(select(Detection.id).where(Detection.source == source,
                                                       Detection.source_event_id == event_id)):  # fmt: skip
        return None
    now = state.clock()
    d = Detection(id=new_id("det"), source=source, source_event_id=event_id, time=when, rule_id=m.rule_id,
                  severity=m.severity, actor=m.actor, actor_kind=m.actor_kind, place=m.place,
                  place_key=m.place_key, fields=m.fields, state="new", sent=False, created_at=now)  # fmt: skip
    session.add(d)
    if m.severity not in LOUD:
        return None
    d.finding_id = await finding_for(session, d, now)
    if await notice_due(session, m.rule_id, m.place_key, now):
        note = Notice(f"{title_of(d, R.RULES[m.rule_id])}: {safe_place(source, m.place)}")
        note.critical = m.severity == "critical"
        return note
    return None


async def notify_all(state: Any, titles: list[str]) -> None:
    from omnikrux.secops.scanner import notify

    for title in titles:
        await notify(state, title, "critical" if getattr(title, "critical", False) else "warning")


async def prune(session, now: datetime) -> None:
    await session.execute(delete(Detection).where(Detection.time < now - KEEP))


async def detection_events(session, now: datetime) -> list[dict]:
    """Not yet offered detections for the SIEM sending; high and critical go, the rest are marked
    so they are not looked at again. Names never go: the actor is "a user" or "a service"."""
    events = []
    for d in await session.scalars(select(Detection).where(Detection.sent.is_(False))):
        d.sent = True
        if d.severity in LOUD:
            rule = R.RULES.get(d.rule_id)
            events.append({"type": "detection", "at": utc(d.time).isoformat(), "source": "omnikrux",
                           "change": "new", "id": d.id, "detection_source": d.source, "rule_id": d.rule_id,
                           "check_id": d.rule_id, "title": rule.title if rule else d.rule_id,
                           "severity": d.severity, "actor": actor_label(d.actor_kind),
                           "actor_kind": d.actor_kind, "place": safe_place(d.source, d.place), "state": d.state,
                           "url": f"/api/secops/detections/{d.id}"})  # fmt: skip
    return events
