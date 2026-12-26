"""What needs a person in Monitoring, for the hub's Today (the X71 `attention` topic): the firing
alerts that are not muted, as the alerts overview lists them. Read only, answered from the
overview the app already computes."""

from datetime import UTC, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from omnikrux.monitoring.alerts.api import _SEVERITY_ORDER, overview
from omnikrux.monitoring.incidents.store import incident_out
from omnikrux.monitoring.models import now
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal/hub")
MOST = 50


class Ping(BaseModel):
    """A job's call, relayed by the hub: only the digest of its address, never the address."""

    model_config = ConfigDict(extra="forbid")
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    failed: bool = False


@internal.post("/ping")
async def ping(body: Ping, request: Request) -> dict[str, bool]:
    known = await request.app.state.monitoring.checks.ping(body.digest, body.failed, now())
    return {"known": known}


class ServerReport(BaseModel):
    """A server's report (M26), relayed by the hub: the digest of its key, never the key. The
    hub checked the shape; every value is cleaned again before it is kept (`servers/store.py`)."""

    model_config = ConfigDict(extra="forbid")
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    report: dict


@internal.post("/server-report")
async def server_report(body: ServerReport, request: Request) -> dict[str, bool]:
    known = await request.app.state.monitoring.servers.report(body.digest, body.report, now())
    return {"known": known}


@internal.get("/attention")
async def attention(request: Request) -> dict:
    # the same bar as the alerts overview: Viewer on Monitoring
    if not can(identity_of(request), "monitoring", "viewer"):
        return {"items": [], "partial": []}
    seen = await overview(request)
    store = request.app.state.monitoring.incidents
    # an alert with an open incident shows once, as the incident
    incidents = [incident_out(r) for r in (await store.page(False, None, MOST))[0]]
    held = {i.target_id for i in incidents if i.target_id}
    loud = [
        f
        for f in seen.firing
        if (not f.instances or f.silenced < f.instances) and f.target_id not in held
    ]
    loud.sort(key=lambda f: (_SEVERITY_ORDER.get(f.severity, 2), -f.since.timestamp()))
    items = [
        {
            "id": f"incident:{i.id}",
            "severity": i.severity,
            "label": "Incident",
            "title": i.title[:200],
            "detail": ", ".join(
                p
                for p in (
                    f"{i.taken_by} is on it" if i.taken_by else "Nobody has it yet",
                    i.project_name,
                )
                if p
            )[:300],
            "link": f"#/monitoring/incidents/{quote(i.id, safe='')}",
            "at": i.opened_at.isoformat(),
        }
        for i in sorted(
            incidents, key=lambda i: (i.state != "nobody", _SEVERITY_ORDER.get(i.severity, 2))
        )
    ] + [
        {
            "id": f"{f.rule_id}:{f.target_id}"[:200],
            "severity": f.severity if f.severity in ("critical", "warning") else "info",
            "label": "Alert",
            "title": f.rule_name[:200],
            "detail": ", ".join(p for p in (f.summary, f.project_name, f.where) if p)[:300] or None,
            "link": f"#/monitoring/alerts/{quote(f.rule_id, safe='')}",
            "at": (f.since if f.since.tzinfo else f.since.replace(tzinfo=UTC)).isoformat(),
        }
        for f in loud[:MOST]
    ]
    items = items[:MOST]
    # Today's Get started list reads this id to tell whether Monitoring is set up
    if not await request.app.state.monitoring.sources.list():
        items = items[: MOST - 1] + [
            {
                "id": "setup",
                "severity": "info",
                "label": "Setup",
                "title": "Monitoring has no sources yet",
                "detail": "Connect Prometheus, Loki or another source to see alerts here.",
                "link": "#/monitoring/sources",
                "at": None,
            }
        ]
    cant = seen.counts.cant_check
    partial = (
        [{"name": "Alert rules", "why": f"{cant} could not be checked, so they may be firing"}]
        if cant
        else []
    )
    eng = seen.engine
    if not eng.enabled or not eng.running or eng.behind:
        partial.append(
            {"name": "Alert checks", "why": (eng.note or "Alert checks are not running.")[:120]}
        )
    if len(loud) > MOST:
        partial.append(
            {"name": "Alerts", "why": f"Only the first {MOST} of {len(loud)} are shown."}
        )
    return {"items": items, "partial": partial[:20]}


@internal.get("/incidents")
async def everybody(request: Request) -> dict:
    """The page for everybody (X196): open incidents and those closed in the last 7 days, for
    any signed-in person, with only these fields; nothing when an admin turned it off."""
    store = request.app.state.monitoring.incidents
    if not (await store.settings()).everybody:
        return {"everybody": False, "items": []}
    rows = await store.lately(now() - timedelta(days=7), MOST)
    items = [
        {
            "id": i.id,
            "title": i.title,
            "severity": i.severity,
            "state": i.state,
            "since": i.opened_at.isoformat(),
            "until": i.closed_at.isoformat() if i.closed_at else None,
            "who": i.taken_by,
            "what": i.what[:500] if i.what else None,
            "recovered": i.recovered,
        }
        for i in map(incident_out, rows)
    ]
    return {"everybody": True, "items": items}


@internal.get("/related")
async def related(request: Request) -> dict:
    """The dashboards and firing alerts that belong to one cluster, or that name a namespace or
    workload. Read only, from what Monitoring already holds."""
    if not can(identity_of(request), "monitoring", "viewer"):
        return {"items": [], "partial": []}
    q = request.query_params
    kind = q.get("kind", "")
    if kind not in ("cluster", "namespace", "workload"):
        return {"items": [], "partial": []}
    services = request.app.state.monitoring
    projects = {p.id: p for p in await services.projects.list()}
    if kind == "cluster":
        own = {i for i, p in projects.items() if p.cluster_id == q.get("cluster")}
        boards = [
            d
            for d in await services.dashboards.list()
            if d.owner_kind == "project" and d.owner_id in own
        ]
        firing = [f for f in (await overview(request)).firing if f.project_id in own]
    else:
        # shortcut: a dashboard or alert "names" the object when its text holds the name; upgrade
        # when dashboards carry a cluster and namespace of their own.
        word = q.get("name") if kind == "workload" else q.get("namespace")
        if not word:
            return {"items": [], "partial": []}
        named = set(await services.dashboards.ids_naming(word))
        boards = [d for d in await services.dashboards.list() if d.id in named]
        firing = [
            f
            for f in (await overview(request)).firing
            if word.casefold() in f"{f.where} {f.summary}".casefold()
        ]
    items = [
        {
            "id": f"alert:{f.rule_id}:{f.target_id}"[:200],
            "title": f.rule_name[:200],
            "detail": ", ".join(x for x in (f.summary, f.project_name) if x)[:300] or None,
            "link": f"#/monitoring/alerts/{quote(f.rule_id, safe='')}",
            "severity": f.severity if f.severity in ("critical", "warning") else "info",
            "group": "Alerts firing",
        }
        for f in sorted(firing, key=lambda f: _SEVERITY_ORDER.get(f.severity, 2))
    ] + [
        {
            "id": f"dashboard:{d.id}"[:200],
            "title": d.title[:200],
            "detail": projects[d.owner_id].name[:300] if d.owner_id in projects else None,
            "link": f"#/monitoring/dashboard/{quote(d.id, safe='')}",
            "severity": None,
            "group": "Dashboards",
        }
        for d in boards
    ]
    return {"items": items[:MOST], "partial": []}
