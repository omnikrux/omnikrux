"""The detections API (S7c), under /api/secops/detections. Viewers read (actors shown as "a user" or
"a service"), Operators mark detections, Admins turn rules on and off and plan the Falco install."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel
from sqlalchemy import and_, or_, select

from omnikrux.audit.store import actor_of
from omnikrux.secops.detections import rules as R
from omnikrux.secops.detections import store
from omnikrux.secops.models import Detection, DetectionRule, DetectionState, utc
from omnikrux.secops.router import WRITE, audited, fail, names_hidden, refuse_cross_origin
from omnikrux.secops.siem import plans
from omnikrux.security.identity import role_check
from omnikrux.stamp import guard

ADMIN = frozenset(
    {"/api/secops/detections/rules/{rule_id}", "/api/secops/detections/falco/{cluster_id}/plan"}
)
router = APIRouter(prefix="/api/secops/detections",
                   dependencies=[Depends(refuse_cross_origin), Depends(role_check("secops", admin=ADMIN))])  # fmt: skip
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
CLUSTER = re.compile(r"^[A-Za-z0-9_-]{1,200}$")
ORDER = {"omnikrux": 0, "cloud": 1, "events": 2, "falco": 3, "k8saudit": 4}


def parse_when(text: str | None, name: str) -> datetime | None:
    if not text:
        return None
    try:
        return R.parse_time(text)
    except ValueError:
        raise fail(
            422, "bad_time", f"{name}: give a date and time like 2026-12-15T10:00:00Z."
        ) from None


@router.get("")
async def listing(
    request: Request,
    severity: Literal["critical", "high", "medium", "low"] | None = None,
    source: Literal["omnikrux", "cloud", "events", "falco", "k8saudit"] | None = None,
    rule: str | None = None,
    state: Literal["new", "looked", "dismissed"] | None = None,
    since: str | None = None,
    until: str | None = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> dict:
    q = select(Detection)
    for col, val in ((Detection.severity, severity), (Detection.source, source), (Detection.rule_id, rule),
                     (Detection.state, state)):  # fmt: skip
        if val is not None:
            q = q.where(col == val)
    if (a := parse_when(since, "since")) is not None:
        q = q.where(Detection.time >= a)
    if (b := parse_when(until, "until")) is not None:
        q = q.where(Detection.time <= b)
    if cursor:
        at, _, last = cursor.partition("|")
        t = parse_when(at, "cursor")
        q = q.where(or_(Detection.time < t, and_(Detection.time == t, Detection.id < last)))
    q = q.order_by(Detection.time.desc(), Detection.id.desc()).limit(limit + 1)
    hide = names_hidden(request)
    async with request.app.state.sessionmaker() as session:
        rows = list(await session.scalars(q))
    more = rows[limit:]
    rows = rows[:limit]
    nxt = f"{utc(rows[-1].time).isoformat()}|{rows[-1].id}" if more else None
    return {"items": [store.out(d, hide) for d in rows], "cursor": nxt}


@router.get("/rules")
async def rules_out(request: Request) -> list[dict]:
    async with request.app.state.sessionmaker() as session:
        on, settings = await store.rule_config(session)
    return [{"id": r.id, "title": r.title, "source": r.source, "severity": r.severity, "on": r.id in on,
             "settings": {**R.defaults(r), **settings.get(r.id, {})},
             "tz": "UTC" if r.night else None, "why": r.why, "check": r.check} for r in R.RULES.values()]  # fmt: skip


class RuleBody(BaseModel):
    """Only what the person changed: `on` and each setting left out keep what is stored."""

    on: bool | None = None
    settings: dict = {}


def checked_settings(rule: R.Rule, given: dict) -> dict:
    if not given:
        return {}
    if set(given) - set(R.defaults(rule)):
        raise fail(422, "bad_settings", "This rule has no such setting.")
    out = {}
    if "leave_out_trivy" in given:
        if not isinstance(given["leave_out_trivy"], bool):
            raise fail(422, "bad_settings", "Leave out Trivy is on or off.")
        out["leave_out_trivy"] = given["leave_out_trivy"]
    if "production_only" in given:
        if not isinstance(given["production_only"], bool):
            raise fail(422, "bad_settings", "Production only is on or off.")
        out["production_only"] = given["production_only"]
    if "night" in given:
        n = given["night"]
        if not isinstance(n, dict) or not n or not set(n) <= {"from", "to"} or not all(
            isinstance(v, str) and HHMM.fullmatch(v) for v in n.values()
        ):  # fmt: skip
            raise fail(422, "bad_settings", "Night hours are two times like 22:00 and 06:00.")
        out["night"] = dict(n)  # one half may come alone; it is merged over the stored hours
    return out


@router.put("/rules/{rule_id}", dependencies=WRITE)
async def set_rule(rule_id: str, body: RuleBody, request: Request) -> dict:
    rule = R.RULES.get(rule_id)
    if rule is None:
        raise fail(404, "no_rule", "There is no such rule.")
    settings = checked_settings(rule, body.settings)
    state = request.app.state

    async def work() -> dict:
        async with guard(f"rule:{rule_id}"), state.sessionmaker() as session:
            # read and written in one step, so two savers of different fields both stay (X150c)
            row = await session.get(DetectionRule, rule_id) or DetectionRule(
                id=rule_id, enabled=True, settings={}
            )
            row.enabled = row.enabled if body.on is None else body.on
            merged = {**row.settings, **settings}
            if "night" in settings:
                stored = row.settings.get("night") or R.defaults(rule).get("night") or {}
                merged["night"] = {**stored, **settings["night"]}
            row.settings = merged
            session.add(row)
            await session.commit()
            return {
                "id": rule_id,
                "on": row.enabled,
                "settings": {**R.defaults(rule), **row.settings},
            }

    # `on` only when it was sent: a settings-only save leaves it out of the audit entry.
    details = ({"on": body.on} if body.on is not None else {}) | {"settings": settings}
    return await audited(
        request, "secops_detection_rule_change", "detection rule", rule.title, details, work
    )


@router.get("/sources")
async def sources(request: Request) -> list[dict]:
    async with request.app.state.sessionmaker() as session:
        rows = [
            r.data
            for r in await session.scalars(
                select(DetectionState).where(DetectionState.key.like("src:%"))
            )
        ]
    return sorted(rows, key=lambda r: (ORDER.get(r["source"], 9), r["place"], r["key"]))


@router.post("/falco/{cluster_id}/plan")
async def falco_plan(cluster_id: str, body: dict, request: Request) -> dict:
    if not CLUSTER.fullmatch(cluster_id):
        raise fail(422, "bad_cluster", "That is not a cluster id.")
    audit = bool(body.get("k8saudit"))

    async def work() -> dict:
        return await plans.forward(request, f"/internal/relay/kubernetes/falco/{cluster_id}/plan",
                                   {"k8saudit": audit})  # fmt: skip

    return await audited(
        request, "secops_falco_plan", "falco", cluster_id, {"k8saudit": audit}, work
    )


@router.get("/{detection_id}")
async def one(detection_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        d = await session.get(Detection, detection_id)
    if d is None:
        raise fail(404, "no_detection", "There is no such detection.")
    hide = names_hidden(request)
    rule = R.RULES.get(d.rule_id)
    fields = {k: v for k, v in d.fields.items() if not (hide and k in store.HIDDEN_FIELDS)}
    return store.out(d, hide) | {
        "why": rule.why if rule else "",
        "check": rule.check if rule else "",
        "fields": fields,
    }


class StateBody(BaseModel):
    state: Literal["looked", "dismissed", "new"]


@router.post("/{detection_id}/state", dependencies=WRITE)
async def set_state(detection_id: str, body: StateBody, request: Request) -> dict:
    state = request.app.state

    async def work() -> dict:
        async with state.sessionmaker() as session:
            d = await session.get(Detection, detection_id)
            if d is None:
                raise fail(404, "no_detection", "There is no such detection.")
            d.state, d.state_by, d.state_at = body.state, actor_of(request), state.clock()
            await session.commit()
            return store.out(d, names_hidden(request))

    return await audited(
        request, "secops_detection_state", "detection", detection_id, {"state": body.state}, work
    )
