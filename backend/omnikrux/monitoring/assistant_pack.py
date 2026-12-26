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


def _change(kind, description, path, props, required, apply=None, *, destructive=False):
    """`apply`: (method, path) of the write the plan stands for; by default `POST /x` adds and
    `PUT /x/{id}` saves."""
    method, write = apply or (
        "PUT" if path.endswith("/{id}/plan") else "POST",
        path.removesuffix("/plan"),
    )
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
        "apply": {"method": method, "path": f"{API}{write}"},
        "destructive": destructive,
    }


_ID = {"type": "string"}
# The smallest document the validator accepts, and what a panel needs. A DELETE has no body: its
# plan's `apply` goes as the query string.
DOCUMENT = (
    "The whole dashboard document. Smallest valid: "
    '{"schemaVersion":1,"title":"T","panels":[{"id":"p1","type":"stat","title":"Up",'
    '"layout":{"x":0,"y":0,"w":6,"h":4},'
    '"queries":[{"ref":"A","source":{"type":"prometheus","id":null},"expr":"up"}]}]}. '
    "Panel types: timeseries, stat, gauge, bar, table, logs (logs: one loki query). Panel id: "
    "lower-case letters, digits, dashes. layout: x 0-22, y 0-999, w 2-24, h 2-40, x+w at most 24, "
    "panels may not overlap. query ref: a different capital letter each. source id null: the "
    "project's own source of that type. Every wrong field is named at once."
)
_SOURCE_PICK = {
    "type": "object",
    "description": (
        "One of {source_id} (a saved source id from list_projects) or {tool:{type: prometheus"
        "|loki|alertmanager, namespace, service, port}} copied from find_tools (port as text, "
        'for example "3100"); optional '
        'filter: a label filter like cluster="a", left out it is the one the setup page '
        'suggests, "" for none'
    ),
}
_RULE_ONLY = {"id": _ID}


PACK = {
    "app": "monitoring",
    "version": "1.0.0",
    "summary": (
        "Monitoring: projects and groups, their metric and log sources, dashboards, alert rules "
        "and silences."
    ),
    "instructions": (
        "No project yet for what was asked (or no data source)? Do not stop: monitoring_clusters, "
        "find_tools for the cluster, pod_data_in_cluster to pick the Prometheus that holds "
        "Kubernetes objects (a Prometheus without kube_pod_* cannot chart pods), then prepare "
        "project_setup (then: the dashboard you will prepare next), then the dashboard or rule "
        "asked for. The project exists but lacks the tool (a Prometheus for pods)? "
        "project_add_source with the tool find_tools found, never a new project_setup. A tool "
        "found that does not answer yet: say so and read find_tools again in a minute, never "
        "settle for less. Otherwise start with list_projects for project ids and sources. A query "
        "always names a project; say which source and time range you read. No data may be a "
        "source that is down: say so, never call it healthy. Everything you change is prepared "
        "for the person to apply; a panel's own alert is not a separate rule. A delete needs "
        "the person's typed name, unless they turned off both asking before changes and before "
        "deleting for their own agent. Pod crash queries (kube-state-metrics): waiting reasons "
        "sum by (namespace,pod,reason) (kube_pod_container_status_waiting_reason == 1) (reason "
        "CrashLoopBackOff, ImagePullBackOff); restarts "
        "sum by (namespace,pod) (increase(kube_pod_container_status_restarts_total[$__rate_interval])) > 0; "
        "last end reason sum by (namespace,pod,reason) "
        '(kube_pod_container_status_last_terminated_reason{reason=~"OOMKilled|Error"} == 1); not ready '
        'kube_pod_status_ready{condition="false"} == 1. A pod crash dashboard: a timeseries of '
        "restarts, a table of waiting reasons and one of last end reasons, a stat of not-ready "
        "pods. Read a panel's data with query before saving it."
    ),
    "tools": [
        _tool(
            "monitoring_clusters",
            "The clusters OmniKrux knows: id, name, provider. Use the id for find_tools.",
            "/assistant/clusters",
            keep=["id", "name", "provider", "environment"],
        ),
        _tool(
            "find_tools",
            "Prometheus, Loki, Alertmanager and Grafana found in one cluster, by their Services: "
            "namespace, service, port and whether each answers. Needs a cluster id from "
            "monitoring_clusters. Use these to set up a project.",
            "/discovery/{cluster_id}",
            {"cluster_id": _str("Cluster id")},
            ["cluster_id"],
            keep=["found", "state", "message"],
            items="found",
        ),
        _tool(
            "pod_data_in_cluster",
            "For each Prometheus found in a cluster: does it hold Kubernetes object data "
            "(kube-state-metrics: pods, restarts) and container data (cAdvisor). Needs a "
            "cluster id. Pick one that holds the objects for pod charts.",
            "/assistant/pod-data/{cluster_id}",
            {"cluster_id": _str("Cluster id")},
            ["cluster_id"],
            keep=["prometheus", "state", "message"],
            items="prometheus",
        ),
        _tool(
            "list_groups",
            "Groups of projects: id, name, project ids.",
            "/groups",
            keep=["id", "name", "project_ids", "version"],
        ),
        _tool(
            "list_contact_points",
            "Contact points by id, name and type (never the address). A rule or panel alert "
            "names them by id.",
            "/assistant/contact-points",
            keep=["id", "name", "type"],
        ),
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
            "list_servers",
            "Plain servers that report to Monitoring: state (waiting, ok or silent), the last "
            "report time, limits and the latest numbers (percent, bytes per second).",
            "/servers",
            keep=["id", "name", "state", "state_since", "last_at", "paused", "limits", "latest"],
        ),
        _tool(
            "list_incidents",
            "Incidents: open ones by default, or closed ones (state=closed), newest first. "
            "`next` is the id to pass as `before` for the next page.",
            "/incidents",
            {
                "state": _str("open or closed", enum=["open", "closed"]),
                "before": _str("Id of the last incident of the previous page"),
            },
            keep=["items", "next"],
            items="items",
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
                "spec": {**_OBJ, "description": DOCUMENT},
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
                "spec": {**_OBJ, "description": DOCUMENT},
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
        _change(
            "project_setup",
            "Set up a project from tools find_tools found (or saved sources), with their filters. "
            "Needs a cluster id for a Kubernetes project.",
            "/setup/plan",
            {
                "name": {"type": "string"},
                "kind": {"type": "string", "enum": ["kubernetes", "docker", "servers", "custom"]},
                "cluster_id": {"type": "string"},
                "sources": {"type": "array", "items": _SOURCE_PICK},
                "without_prometheus": {
                    "type": "boolean",
                    "description": "true only when the person asked for no Prometheus",
                },
            },
            ["name"],
            ("POST", "/setup"),
        ),
        _change(
            "project_add_source",
            "Save a tool find_tools found in the project's own cluster as a source and link it "
            "to a project that exists (id from list_projects). Use it when the project lacks "
            "the tool a dashboard needs.",
            "/projects/{id}/sources/plan",
            {
                "id": _ID,
                "tool": {
                    "type": "object",
                    "description": (
                        "{type: prometheus|loki|alertmanager, namespace, service, port} "
                        'copied from find_tools, port as text, for example "3100"'
                    ),
                },
                "filter": {"type": "string"},
            },
            ["id", "tool"],
            ("POST", "/projects/{id}/sources"),
        ),
        _change(
            "project_rename",
            "Rename a project (id from list_projects).",
            "/projects/{id}/plan",
            {"id": _ID, "name": {"type": "string"}},
            ["id", "name"],
            ("PATCH", "/projects/{id}"),
        ),
        _change(
            "project_link_source",
            "Link a source to a project, or change its filter (ids from list_projects).",
            "/projects/{id}/sources/{source_id}/plan",
            {"id": _ID, "source_id": _ID, "filter": {"type": "string"}},
            ["id", "source_id"],
            ("PUT", "/projects/{id}/sources/{source_id}"),
        ),
        _change(
            "project_unlink_source",
            "Take a source from a project; the source stays (ids from list_projects).",
            "/projects/{id}/sources/{source_id}/unlink/plan",
            {"id": _ID, "source_id": _ID},
            ["id", "source_id"],
            ("DELETE", "/projects/{id}/sources/{source_id}"),
        ),
        _change(
            "group_create",
            "Create a group of projects (project ids from list_projects).",
            "/groups/plan",
            {"name": {"type": "string"}, "project_ids": {"type": "array", "items": _ID}},
            ["name", "project_ids"],
            ("POST", "/groups"),
        ),
        _change(
            "group_save",
            "Rename a group and/or replace its projects; send the group's version from "
            "list_groups with project_ids.",
            "/groups/{id}/plan",
            {
                "id": _ID,
                "name": {"type": "string"},
                "project_ids": {"type": "array", "items": _ID},
                "version": {"type": "string"},
            },
            ["id"],
            ("PATCH", "/groups/{id}"),
        ),
        _change(
            "dashboard_copy",
            "Copy a dashboard to a project or group (ids from list_dashboards, list_projects).",
            "/dashboards/{from_id}/copy/plan",
            {
                "from_id": _ID,
                "owner_kind": {"type": "string", "enum": ["project", "group"]},
                "owner_id": _ID,
                "title": {"type": "string"},
            },
            ["from_id", "owner_kind", "owner_id"],
            ("POST", "/dashboards/copy"),
        ),
        _change(
            "dashboard_restore",
            "Save an older version of a dashboard as its newest (id and version from "
            "list_dashboards and get_dashboard).",
            "/dashboards/{id}/versions/{v}/restore/plan",
            {"id": _ID, "v": {"type": "integer"}, "base_version": {"type": "integer"}},
            ["id", "v", "base_version"],
            ("POST", "/dashboards/{id}/versions/{v}/restore"),
        ),
        _change(
            "dashboard_delete",
            "Delete a dashboard and all its versions (id and version from get_dashboard).",
            "/dashboards/{id}/delete/plan",
            {"id": _ID, "version": {"type": "integer"}},
            ["id", "version"],
            ("DELETE", "/dashboards/{id}"),
            destructive=True,
        ),
        _change(
            "alert_rule_pause",
            "Stop checking an alert rule (id from list_alert_rules).",
            "/alerts/rules/{id}/pause/plan",
            _RULE_ONLY,
            ["id"],
            ("POST", "/alerts/rules/{id}/pause"),
        ),
        _change(
            "alert_rule_resume",
            "Check a paused alert rule again (id from list_alert_rules).",
            "/alerts/rules/{id}/resume/plan",
            _RULE_ONLY,
            ["id"],
            ("POST", "/alerts/rules/{id}/resume"),
        ),
        _change(
            "alert_rule_delete",
            "Delete an alert rule (id from list_alert_rules).",
            "/alerts/rules/{id}/delete/plan",
            _RULE_ONLY,
            ["id"],
            ("DELETE", "/alerts/rules/{id}"),
            destructive=True,
        ),
        _change(
            "silence_end",
            "End a silence now (kind and id from list_silences; source_id for Alertmanager).",
            "/alerts/silences/{kind}/{id}/end/plan",
            {
                "kind": {"type": "string", "enum": ["omnikrux", "alertmanager"]},
                "id": _ID,
                "source_id": _ID,
            },
            ["kind", "id"],
            ("DELETE", "/alerts/silences/{kind}/{id}"),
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
