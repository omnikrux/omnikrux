"""Monitoring's assistant pack (spec 2026-12-16 section 6): what the assistant may read here and
the changes it may prepare. Served at `GET /api/monitoring/assistant/pack`.

Read tools are the app's own GET routes, plus two thin GET wrappers for what only had a POST or a
different gap shape: a query (always through a project's filter) and the silences with their gaps.
Every change names a dry-run plan step (`assistant_plan.py`) and the write it stands for (`apply`),
which only the person's browser calls."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request

from omnikrux.appkit_assistant import validate_pack
from omnikrux.monitoring.alerts import api as alerts
from omnikrux.monitoring.query.api import http_error
from omnikrux.monitoring.query.run import QueryError, query_request, run_query

router = APIRouter()
API = "/api/monitoring"
MAX_POINTS = 30  # points kept per series, newest last
MAX_LINES = 50  # log lines kept per stream


def _str(description: str, **more) -> dict:
    return {"type": "string", "description": description, **more}


def _tool(name, description, path, props=None, required=(), *, keep, limit=100, **shape):
    return {
        "name": name,
        "description": description,
        "method": "GET",
        "path": f"{API}{path}",
        "args_schema": {
            "type": "object",
            "properties": props or {},
            "required": list(required),
            "additionalProperties": False,
        },
        "shape": {"keep": list(keep), "limit": limit, "items": None, "coverage": None} | shape,
    }


_OBJ = {"type": "object"}
_RULE_BODY = {
    "name": {"type": "string"},
    "scope": {"type": "object", "description": "{kind: project|group, id}"},
    "source": {"type": "object", "description": "{type: prometheus|loki, id: source id or null}"},
    "expr": {"type": "string"},
    "condition": {
        "type": "object",
        "description": "{of, op: above|below, threshold, for: like 5m, every: like 1m}",
    },
    "severity": {"type": "string", "enum": ["info", "warning", "critical"]},
    "message": {"type": "string"},
    "contact_point_ids": {"type": "array", "items": {"type": "string"}},
    "engine": {"type": "string", "enum": ["omnikrux", "tool"]},
    "channel": {"type": "object", "description": "{receiver, labels}, for the tool engine"},
}


def _change(kind, description, path, props, required):
    return {
        "kind": kind,
        "description": description,
        "args_schema": {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
        "plan": {"method": "POST", "path": f"{API}{path}"},
        # The write each plan stands for: `POST /x` adds, `PUT /x/{id}` saves.
        "apply": {
            "method": "PUT" if path.endswith("/{id}/plan") else "POST",
            "path": f"{API}{path.removesuffix('/plan')}",
        },
        "destructive": False,
    }


PACK = {
    "app": "monitoring",
    "version": "1.0.0",
    "summary": (
        "Monitoring: projects and groups, their metric and log sources, dashboards, alert rules "
        "and silences."
    ),
    "instructions": (
        "Start with list_projects to learn project ids and their linked sources. A query always "
        "names a project; it is filtered to that project and refused otherwise. Say which source "
        "and time range you read. A rule or dashboard that shows no data may be a source that is "
        "down: say so, never call it healthy. Changes (dashboards, alert rules, silences) are "
        "prepared as a plan with a diff; the person reviews and applies them. A panel's own "
        "alert is part of its dashboard, not a separate rule."
    ),
    "tools": [
        _tool(
            "list_projects",
            "Projects with their linked sources (ids you need for queries).",
            "/projects",
            keep=["id", "name", "kind", "cluster_name", "links", "group_ids"],
        ),
        _tool(
            "list_dashboards",
            "Saved dashboards: id, title, owner, version, panel count.",
            "/dashboards",
            keep=["id", "title", "owner_kind", "owner_id", "version", "panel_count"],
        ),
        _tool(
            "get_dashboard",
            "One dashboard with its whole document (panels, queries, thresholds, variables).",
            "/dashboards/{id}",
            {"id": _str("Dashboard id")},
            ["id"],
            keep=["id", "title", "owner_name", "version", "spec"],
        ),
        _tool(
            "list_alert_rules",
            "Alert rules with their state; filter by scope.",
            "/alerts/rules",
            {
                "scope_kind": _str("project or group", enum=["project", "group"]),
                "scope_id": _str("Project or group id"),
            },
            keep=[
                "id",
                "name",
                "scope",
                "expr",
                "condition",
                "severity",
                "state",
                "paused",
                "engine",
                "version",
                "message",
            ],
        ),
        _tool(
            "get_alert_rule",
            "One alert rule with its targets (where it checks) and state.",
            "/alerts/rules/{id}",
            {"id": _str("Rule id")},
            ["id"],
            keep=[
                "id",
                "name",
                "scope",
                "source_type",
                "source_id",
                "expr",
                "condition",
                "severity",
                "message",
                "contact_points",
                "engine",
                "channel",
                "state",
                "targets",
                "version",
            ],
        ),
        _tool(
            "alerts_overview",
            "What is firing now, rule counts, and whether the alert engine is running.",
            "/alerts/overview",
            keep=["counts", "firing", "engine"],
        ),
        _tool(
            "list_silences",
            "Active and recent silences in OmniKrux and every linked Alertmanager. "
            "`gaps` names an Alertmanager that could not be read.",
            "/assistant/silences",
            keep=["silences", "gaps"],
            items="silences",
            coverage="gaps",
        ),
        _tool(
            "query",
            "Run one PromQL or LogQL query through a project's filter. Instant or range; "
            "times are Unix seconds.",
            "/assistant/query",
            {
                "project_id": _str("Project id"),
                "source_id": _str("A source linked to that project"),
                "kind": _str("instant or range", enum=["instant", "range"]),
                "query": _str("The query", maxLength=2000),
                "start": {"type": "number"},
                "end": {"type": "number"},
                "step": {"type": "number", "minimum": 1},
            },
            ["project_id", "source_id", "kind", "query"],
            keep=[
                "source_name",
                "applied_filter",
                "result_type",
                "series",
                "streams",
                "warnings",
                "truncated",
            ],
        ),
    ],
    "changes": [
        _change(
            "dashboard_create",
            "Add a dashboard to a project or group.",
            "/dashboards/plan",
            {
                "owner_kind": {"type": "string", "enum": ["project", "group"]},
                "owner_id": {"type": "string"},
                "spec": {**_OBJ, "description": "The whole dashboard document"},
            },
            ["owner_kind", "owner_id", "spec"],
        ),
        _change(
            "dashboard_save",
            "Save a dashboard as its next version: send the whole new document.",
            "/dashboards/{id}/plan",
            {
                "id": {"type": "string"},
                "base_version": {"type": "integer"},
                "spec": {**_OBJ, "description": "The whole dashboard document"},
            },
            ["id", "base_version", "spec"],
        ),
        _change(
            "alert_rule_create",
            "Add an alert rule.",
            "/alerts/rules/plan",
            _RULE_BODY,
            ["name", "scope", "source", "expr", "condition"],
        ),
        _change(
            "alert_rule_save",
            "Change an alert rule: send only the fields to change; scope as {kind, id}.",
            "/alerts/rules/{id}/plan",
            {"id": {"type": "string"}, "base_version": {"type": "integer"}, **_RULE_BODY},
            ["id", "base_version"],
        ),
        _change(
            "silence_create",
            "Silence alerts that match, for a time.",
            "/alerts/silences/plan",
            {
                "where": {
                    **_OBJ,
                    "description": "{kind: omnikrux} or {kind: alertmanager, source_id}",
                },
                "matchers": {"type": "string", "description": 'like alertname="HighErrors"'},
                "starts_at": {"type": "string"},
                "ends_at": {"type": "string"},
                "comment": {"type": "string"},
            },
            ["where", "matchers", "ends_at", "comment"],
        ),
    ],
    "related": {"path": "/internal/hub/related"},
}
validate_pack(PACK)


@router.get("/assistant/pack")
async def pack() -> dict:
    return PACK


@router.get("/assistant/silences")
async def silences(request: Request) -> dict:
    """The silences, with an Alertmanager that could not be read as a gap (name and why)."""
    out = await alerts.list_silences(request)
    return {
        "silences": [s.model_dump(mode="json") for s in out.silences],
        "gaps": [{"name": p.source_name, "why": p.message} for p in out.problems],
    }


@router.get("/assistant/query")
async def query(
    request: Request,
    project_id: str,
    source_id: str,
    kind: Literal["instant", "range"],
    q: Annotated[str, Query(alias="query", min_length=1, max_length=2000)],
    start: float | None = None,
    end: float | None = None,
    step: Annotated[float | None, Query(gt=0)] = None,
) -> dict:
    """`POST /query` for the assistant: a project is always named (the filter is applied), and the
    answer is cut to the newest points and lines."""
    try:
        req = query_request(
            {
                "source_id": source_id,
                "project_id": project_id,
                "kind": kind,
                "query": q,
                "start": start,
                "end": end,
                "step": step,
            }
        )
        res = await run_query(request.app.state.monitoring, req)
    except QueryError as exc:
        raise http_error(exc) from None
    return {
        "source_name": res.source_name,
        "applied_filter": res.applied_filter,
        "result_type": res.result_type,
        "series": [
            {"labels": s.labels, "points": s.points[-MAX_POINTS:]} for s in res.series[:100]
        ],
        "streams": [
            {"labels": s.labels, "entries": s.entries[:MAX_LINES]} for s in res.streams[:20]
        ],
        "warnings": res.warnings,
        "truncated": res.truncated
        or len(res.series) > 100
        or len(res.streams) > 20
        or any(len(s.points) > MAX_POINTS for s in res.series)
        or any(len(s.entries) > MAX_LINES for s in res.streams),
    }
