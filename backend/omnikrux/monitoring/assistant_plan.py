"""Dry-run plan steps for the assistant's Monitoring changes (spec D21, D23).

Dashboards, alert rules and silences are direct writes (`POST /dashboards`, `PUT /alerts/rules/{id}`,
`POST /alerts/silences`, ...). Each change kind gets one `POST .../plan` here that runs the same
checks the write runs and answers what would change: it stores nothing, writes no audit record and
opens no review in the action pipeline. The person applies from the shared review sheet through the
write route that already exists.

Every answer is `{kind, title, target, changes, before, after, base_version, affects}`: `before` and
`after` are the whole documents (the page draws its ghost from them), `changes` the paths that
differ."""

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, ValidationError

from omnikrux.monitoring.alerts import api as alerts
from omnikrux.monitoring.alerts.silences import matchers_text
from omnikrux.monitoring.dashboards import api as dash
from omnikrux.monitoring.dashboards.store import VersionConflict, _title_free
from omnikrux.monitoring.dashboards.writes import (
    check_document,
    check_notify,
    dashboard_record,
    owner_of,
    refuse_ready_made,
    version_conflict,
)
from omnikrux.monitoring.models import now as now_utc
from omnikrux.monitoring.sources.types import NameTaken

router = APIRouter()
MAX_CHANGES = 200


def _flat(value: Any, path: str, out: dict[str, Any]) -> None:
    """Leaves of a document by path; a list of objects with an `id` is keyed by it."""
    if isinstance(value, dict):
        for key, inner in value.items():
            _flat(inner, f"{path}.{key}" if path else str(key), out)
    elif (
        isinstance(value, list) and value and all(isinstance(v, dict) and "id" in v for v in value)
    ):
        for item in value:
            _flat(item, f"{path}[{item['id']}]", out)
    else:
        out[path] = value


def diff(before: dict | None, after: dict) -> list[dict]:
    """The paths whose value differs, `before` null when the object is new."""
    old: dict[str, Any] = {}
    new: dict[str, Any] = {}
    _flat(before or {}, "", old)
    _flat(after, "", new)
    paths = [p for p in [*old, *(p for p in new if p not in old)] if old.get(p) != new.get(p)]
    return [
        {"path": p, "before": old.get(p), "after": new.get(p)} for p in paths[:MAX_CHANGES]
    ]  # shortcut: cut at MAX_CHANGES, when a plan needs more


def _answer(
    kind: str,
    title: str,
    target: dict,
    before: dict | None,
    after: dict,
    *,
    base_version: int | None = None,
    affects: dict | None = None,
    apply: dict | None = None,
) -> dict:
    return {
        "kind": kind,
        "title": title,
        "target": target,
        "changes": diff(before, after),
        "before": before,
        "after": after,
        "base_version": base_version,
        "affects": affects,
        **({"apply": apply} if apply else {}),  # the body to send, when it differs from the draft
    }


# -- dashboards ---------------------------------------------------------------------------------


async def _free_title(request: Request, owner_kind: str, owner_id: str, title: str, id: str | None):
    sessionmaker = request.app.state.monitoring.sessionmaker
    async with sessionmaker() as session:  # a read only
        try:
            await _title_free(session, owner_kind, owner_id, title, besides=id)
        except NameTaken as exc:
            raise dash.name_taken(exc) from None


@router.post("/dashboards/plan")
async def plan_dashboard_create(request: Request) -> dict:
    """What `POST /dashboards` would create."""
    body = await dash._body(request, dash.DashboardCreateIn)
    services = request.app.state.monitoring
    owner = await owner_of(services, body.owner_kind, body.owner_id)
    doc = check_document(body.spec, owner)
    await check_notify(services, doc)
    await _free_title(request, owner.kind, owner.id, doc["title"], None)
    target = {"kind": "dashboard", "id": None, "name": doc["title"], "owner": owner.name}
    return _answer("dashboard_create", f"Add dashboard {doc['title']}", target, None, doc)


@router.post("/dashboards/{id}/plan")
async def plan_dashboard_save(id: str, request: Request) -> dict:
    """What `PUT /dashboards/{id}` would save as the next version."""
    body = await dash._body(request, dash.DashboardSaveIn)
    refuse_ready_made(id)
    services = request.app.state.monitoring
    current = await dashboard_record(services, id)
    owner = await owner_of(services, current.owner_kind, current.owner_id)
    doc = check_document(body.spec, owner)
    await check_notify(services, doc)
    if current.version != body.base_version:
        raise version_conflict(VersionConflict(current.version))
    await _free_title(request, owner.kind, owner.id, doc["title"], id)
    target = {"kind": "dashboard", "id": id, "name": current.title, "owner": owner.name}
    return _answer(
        "dashboard_save",
        f"Save dashboard {current.title}",
        target,
        current.spec,
        doc,
        base_version=current.version,
    )


# -- alert rules --------------------------------------------------------------------------------


def _rule_view(rule: Any, names: Any) -> dict:
    """A rule (stored or about to be) as the words a person reads."""
    cond = rule.condition
    return {
        "name": rule.name,
        "scope": {"kind": rule.scope_kind, "name": names.scope(rule.scope_kind, rule.scope_id)},
        "source": {"type": rule.source_type, "id": rule.source_id},
        "expr": rule.expr,
        "condition": {
            "of": cond.of,
            "op": cond.op,
            "threshold": cond.threshold,
            "for_seconds": cond.for_seconds,
            "every_seconds": cond.every_seconds,
        },
        "severity": rule.severity,
        "message": rule.message,
        "channel": (
            {"receiver": rule.channel.receiver, "labels": dict(rule.channel.labels)}
            if rule.channel
            else None
        ),
        "contact_points": [
            names.contact_points[i].name
            for i in rule.contact_point_ids
            if i in names.contact_points
        ],
        "engine": rule.engine,
    }


async def _rule_after(request: Request, body: alerts.RuleIn):
    services = request.app.state.monitoring
    try:
        spec = await alerts._spec(services, body)
        if (bad := await alerts._unparsable(services, body)) is not None:
            raise bad
    except alerts.RuleRefused as exc:
        raise exc.http() from None
    return services, spec, await alerts._names(services)


@router.post("/alerts/rules/plan")
async def plan_rule_create(body: alerts.RuleIn, request: Request) -> dict:
    """What `POST /alerts/rules` would create."""
    _, spec, names = await _rule_after(request, body)
    target = {"kind": "alert_rule", "id": None, "name": spec.name}
    return _answer(
        "alert_rule_create", f"Add alert {spec.name}", target, None, _rule_view(spec, names)
    )


class RulePatchIn(BaseModel):
    """The fields to change; every other field keeps what the rule has now."""

    model_config = ConfigDict(extra="forbid")

    base_version: int
    name: str | None = None
    scope: alerts.ScopeIn | None = None
    source: alerts.SourceRefIn | None = None
    expr: str | None = None
    condition: dict | None = None
    severity: alerts.Severity | None = None
    message: str | None = None
    contact_point_ids: list[str] | None = None
    engine: alerts.Engine | None = None
    channel: alerts.ChannelIn | None = None


def _rule_now(rule: Any) -> dict:
    """The live rule as the body `PUT /alerts/rules/{id}` takes."""
    cond = alerts._condition_out(rule.condition)
    chan = getattr(rule, "channel", None)
    return {
        "name": rule.name,
        "scope": {"kind": rule.scope_kind, "id": rule.scope_id},
        "source": {"type": rule.source_type, "id": rule.source_id},
        "expr": rule.expr,
        "condition": {
            "of": cond.of, "op": cond.op, "threshold": cond.threshold,
            "for": cond.for_, "every": cond.every,
        },
        "severity": rule.severity,
        "message": rule.message,
        "contact_point_ids": list(rule.contact_point_ids),
        "engine": rule.engine,
        "channel": {"receiver": chan.receiver, "labels": dict(chan.labels)} if chan else None,
    }  # fmt: skip


@router.post("/alerts/rules/{id}/plan")
async def plan_rule_save(id: str, patch: RulePatchIn, request: Request) -> dict:
    """What `PUT /alerts/rules/{id}` would save, for the fields sent (the rest stay as they are)."""
    services = request.app.state.monitoring
    rule = await alerts._live_rule(services, id)
    try:
        if (refusal := await alerts._panel_refusal(services, rule)) is not None:
            raise refusal
        if rule.version != patch.base_version:
            raise alerts._stale(rule.version)
    except alerts.RuleRefused as exc:
        raise exc.http() from None
    sent = patch.model_dump(exclude_unset=True, exclude={"base_version"})
    merged = _rule_now(rule) | {k: v for k, v in sent.items() if k != "condition"}
    merged["condition"] = merged["condition"] | (sent.get("condition") or {})
    try:
        body = alerts.RuleSaveIn.model_validate(merged | {"base_version": patch.base_version})
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from None
    _, spec, names = await _rule_after(request, body)
    target = {"kind": "alert_rule", "id": id, "name": rule.name}
    return _answer(
        "alert_rule_save",
        f"Change alert {rule.name}",
        target,
        _rule_view(rule, names),
        _rule_view(spec, names),
        base_version=rule.version,
        apply=body.model_dump(mode="json", by_alias=True),
    )


# -- silences -----------------------------------------------------------------------------------


@router.post("/alerts/silences/plan")
async def plan_silence_create(body: alerts.SilenceIn, request: Request) -> dict:
    """What `POST /alerts/silences` would add, and what it would mute now."""
    services = request.app.state.monitoring
    silence = alerts._checked(body, now_utc())
    where = "OmniKrux"
    if isinstance(body.where, alerts.AlertmanagerWhereIn):
        where = (
            f"Alertmanager · {(await alerts._alertmanager(services, body.where.source_id)).name}"
        )
    preview = await alerts.preview_silence(body, request)
    after = {
        "where": where,
        "matchers": matchers_text(silence.matchers),
        "starts_at": silence.starts_at.isoformat(),
        "ends_at": silence.ends_at.isoformat(),
        "comment": silence.comment,
    }
    target = {"kind": "silence", "id": None, "name": after["matchers"]}
    return _answer(
        "silence_create",
        f"Silence {after['matchers']}",
        target,
        None,
        after,
        affects={"alerts": preview.affects, "rules": preview.rules},
    )
