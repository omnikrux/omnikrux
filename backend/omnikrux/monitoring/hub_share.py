"""What needs a person in Monitoring, for the hub's Today (the X71 `attention` topic): the firing
alerts that are not muted, as the alerts overview lists them. Read only, answered from the
overview the app already computes."""

from datetime import UTC
from urllib.parse import quote

from fastapi import APIRouter, Request

from omnikrux.monitoring.alerts.api import _SEVERITY_ORDER, overview
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal/hub")
MOST = 50


@internal.get("/attention")
async def attention(request: Request) -> dict:
    # the same bar as the alerts overview: Viewer on Monitoring
    if not can(identity_of(request), "monitoring", "viewer"):
        return {"items": [], "partial": []}
    seen = await overview(request)
    loud = [f for f in seen.firing if not f.instances or f.silenced < f.instances]
    loud.sort(key=lambda f: (_SEVERITY_ORDER.get(f.severity, 2), -f.since.timestamp()))
    items = [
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
    return {"items": items, "partial": partial}
