"""Dry-run plan steps for the assistant's changes to what already exists (X168): copy, restore and
delete a dashboard, pause, resume and delete an alert rule, end a silence.

Like `assistant_plan.py`, each step runs the checks of the write route it stands for, in the same
order and through the same functions, and stores nothing, audits nothing and starts nothing. The
person applies through the write route. A DELETE route takes its review token or version as a query
string: those go in the answer's `apply`, which the window sends as that query."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from omnikrux.monitoring.alerts import api as alerts
from omnikrux.monitoring.alerts.silences import UnknownSilence, matchers_text
from omnikrux.monitoring.assistant_plan import _free_title, _rule_view, checked_document
from omnikrux.monitoring.assistant_plan_common import answer as _answer
from omnikrux.monitoring.dashboards import api as dash
from omnikrux.monitoring.dashboards.store import UnknownDashboard, VersionConflict
from omnikrux.monitoring.dashboards.writes import (
    check_document,
    dashboard_gone,
    dashboard_record,
    owner_of,
    refuse_ready_made,
    version_conflict,
)

router = APIRouter()


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# -- dashboards ---------------------------------------------------------------------------------


class CopyIn(_Body):
    owner_kind: Literal["project", "group"]
    owner_id: str
    title: str | None = None


@router.post("/dashboards/{from_id}/copy/plan")
async def plan_dashboard_copy(from_id: str, body: CopyIn, request: Request) -> dict:
    """What `POST /dashboards/copy` would add."""
    services = request.app.state.monitoring
    owner, doc, source_title, _ = await dash.copy_document(
        services, dash.DashboardCopyIn(from_id=from_id, **body.model_dump())
    )
    doc, blocked = await checked_document(services, doc, owner)
    if blocked:
        return blocked
    await _free_title(request, owner.kind, owner.id, doc["title"], None)
    target = {"kind": "dashboard", "id": None, "name": doc["title"], "owner": owner.name}
    return _answer(
        "dashboard_copy",
        f"Copy dashboard {source_title} to {owner.name}",
        target,
        None,
        doc,
        apply={"from_id": from_id, **body.model_dump(exclude_none=True)},
    )


class RestoreIn(_Body):
    base_version: int


@router.post("/dashboards/{id}/versions/{v}/restore/plan")
async def plan_dashboard_restore(id: str, v: str, body: RestoreIn, request: Request) -> dict:
    """What `POST /dashboards/{id}/versions/{v}/restore` would save as the next version."""
    refuse_ready_made(id)
    services = request.app.state.monitoring
    current = await dashboard_record(services, id)
    old, old_spec = await dash._version(services, id, v)
    known = {cp.id for cp in await services.contact_points.list()}
    spec, gone = dash._without_unknown_contact_points(old_spec, known)
    owner = await owner_of(services, current.owner_kind, current.owner_id)
    check_document(spec, owner)
    if current.version != body.base_version:
        raise version_conflict(VersionConflict(current.version))
    target = {"kind": "dashboard", "id": id, "name": current.title, "owner": owner.name}
    return _answer(
        "dashboard_restore",
        f"Restore dashboard {current.title} to version {old.version}",
        target,
        current.spec,
        spec,
        base_version=current.version,
        warnings=(
            ["A contact point an alert of that version named is gone and is left out."]
            if gone
            else None
        ),
    )


class VersionIn(_Body):
    version: int


@router.post("/dashboards/{id}/delete/plan")
async def plan_dashboard_delete(id: str, body: VersionIn, request: Request) -> dict:
    """What `DELETE /dashboards/{id}` would remove."""
    refuse_ready_made(id)
    services = request.app.state.monitoring
    current = await dashboard_record(services, id)
    try:
        versions = len(await services.dashboards.versions(id))
    except UnknownDashboard:
        raise dashboard_gone() from None
    if current.version != body.version:
        raise version_conflict(VersionConflict(current.version))
    owner = await owner_of(services, current.owner_kind, current.owner_id)
    alert_panels = sum(
        1 for p in current.spec.get("panels", []) if isinstance(p, dict) and p.get("alert")
    )
    target = {"kind": "dashboard", "id": id, "name": current.title, "owner": owner.name}
    return _answer(
        "dashboard_delete",
        f"Delete dashboard {current.title}",
        target,
        current.spec,
        None,
        base_version=current.version,
        affects={"versions_removed": versions, "panels_with_an_alert": alert_panels},
        apply={"version": current.version},
        warnings=[
            f"All {versions} saved versions of it go too and cannot be brought back.",
            *(
                [f"{alert_panels} panel alert(s) keep running as page rules."]
                if alert_panels
                else []
            ),
        ],
        confirm_text=current.title,
    )


# -- alert rules --------------------------------------------------------------------------------


async def _rule_for_plan(request: Request, id: str):
    services = request.app.state.monitoring
    rule = await alerts._live_rule(services, id)
    return services, rule, await alerts._names(services)


def _rule_target(rule, names) -> dict:
    return {
        "kind": "alert_rule",
        "id": rule.id,
        "name": rule.name,
        "scope": names.scope(rule.scope_kind, rule.scope_id),
    }


@router.post("/alerts/rules/{id}/pause/plan")
async def plan_rule_pause(id: str, request: Request) -> dict:
    """What `POST /alerts/rules/{id}/pause` would do."""
    services, rule, names = await _rule_for_plan(request, id)
    targets = await services.alerts.targets(rule_id=id)
    if any(t.engine == "tool" and not t.leaving for t in targets):
        raise alerts.RuleRefused(409, "tool_rule", alerts.TOOL_RULE).http()
    blocked = ["This alert is paused already."] if rule.paused else None
    return _answer(
        "alert_rule_pause",
        f"Pause alert {rule.name}",
        _rule_target(rule, names),
        {"paused": rule.paused},
        {"paused": True},
        blocked=blocked,
        warnings=["While it is paused OmniKrux does not check it and no one is told."],
    )


@router.post("/alerts/rules/{id}/resume/plan")
async def plan_rule_resume(id: str, request: Request) -> dict:
    """What `POST /alerts/rules/{id}/resume` would do."""
    _, rule, names = await _rule_for_plan(request, id)
    blocked = None if rule.paused else ["This alert is not paused."]
    return _answer(
        "alert_rule_resume",
        f"Resume alert {rule.name}",
        _rule_target(rule, names),
        {"paused": rule.paused},
        {"paused": False},
        blocked=blocked,
    )


@router.post("/alerts/rules/{id}/delete/plan")
async def plan_rule_delete(id: str, request: Request) -> dict:
    """What `DELETE /alerts/rules/{id}` would remove, as its review shows it."""
    _, rule, names = await _rule_for_plan(request, id)
    review = await alerts._delete_review(request, rule)
    removals = [r.project_name for r in review.cluster_removals + review.loki_removals]
    warnings = []
    if review.panel is not None:
        warnings.append("It belongs to a dashboard panel: the panel's alert is taken off.")
    if removals:
        warnings.append("It is also removed from the tool it runs in, for: " + ", ".join(removals))
    return _answer(
        "alert_rule_delete",
        f"Delete alert {rule.name}",
        _rule_target(rule, names),
        _rule_view(rule, names),
        None,
        base_version=rule.version,
        affects={"removed_from_tools": removals},
        apply={"token": review.token},
        warnings=warnings or None,
        confirm_text=rule.name,
    )


# -- silences -----------------------------------------------------------------------------------


class EndIn(_Body):
    source_id: str | None = None


@router.post("/alerts/silences/{kind}/{id}/end/plan")
async def plan_silence_end(
    kind: Literal["omnikrux", "alertmanager"], id: str, body: EndIn, request: Request
) -> dict:
    """What `DELETE /alerts/silences/{kind}/{id}` would end now."""
    services = request.app.state.monitoring
    if kind == "omnikrux":
        try:
            held = await services.silences.get(id)
        except UnknownSilence:
            raise alerts._silence_error(404, "not_found", alerts.SILENCE_GONE) from None
        where = alerts.WHERE_OMNIKRUX_WORDS
        apply = None
    else:
        if not body.source_id:
            raise alerts._silence_error(
                422, "invalid_silence", alerts.NEEDS_ALERTMANAGER, "source_id"
            )
        source = await alerts._alertmanager(services, body.source_id)
        try:
            held = await alerts._am_client(services, source).find(id, alerts.now_utc())
        except alerts.AlertmanagerFailed as exc:
            code = {404: "not_found", 422: "refused"}.get(exc.status, "unreachable")
            raise alerts._silence_error(exc.status, code, exc.message) from None
        where = f"Alertmanager · {source.name}"
        apply = {"source_id": body.source_id}
    text = matchers_text(held.matchers)
    target = {"kind": "silence", "id": id, "name": text}
    ends = held.ended_at if kind == "omnikrux" else held.ends_at  # a tool's silence has no ended_at
    if ends <= alerts.now_utc():
        raise HTTPException(409, "That silence has ended already.")
    return _answer(
        "silence_end",
        f"End silence {text}",
        target,
        {"where": where, "matchers": text, "ends_at": held.ends_at.isoformat()},
        {"where": where, "matchers": text, "ends_at": alerts.now_utc().isoformat()},
        apply=apply,
        warnings=["The alerts it muted are sent again from now on."],
    )
