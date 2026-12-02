"""What Monitoring keeps that depends on a cluster: shown when the cluster is about to be
removed. Names only, sorted; nothing is changed."""

from fastapi import APIRouter, Request
from pydantic import BaseModel

from omnikrux.monitoring.services import MonitoringServices

router = APIRouter()


class ClusterUsesOut(BaseModel):
    projects: list[str]  # projects whose cluster it is, and projects that link a source inside it
    sources: list[str]  # sources reached inside it
    grafana: list[str]  # Grafana connections reached inside it
    install_namespace: str | None  # where OmniKrux installed its tools in it, if it did


@router.get("/clusters/{cluster_id}/uses")
async def cluster_uses(cluster_id: str, request: Request) -> ClusterUsesOut:
    services: MonitoringServices = request.app.state.monitoring
    inside = {
        s.id: s.name
        for s in await services.sources.list()
        if s.reach == "cluster" and s.cluster is not None and s.cluster.cluster_id == cluster_id
    }
    # A project on another cluster (or none) that links a source reached inside this one loses
    # that source too: it is named with the cluster's own projects, once each.
    projects = {
        p.name
        for p in await services.projects.list()
        if p.cluster_id == cluster_id or any(link.source_id in inside for link in p.links)
    }
    grafana = [
        g.name
        for g in await services.grafana.list()
        if g.reach == "cluster" and g.cluster is not None and g.cluster.cluster_id == cluster_id
    ]
    install = await services.installs.get(cluster_id)
    key = lambda name: (name.casefold(), name)
    return ClusterUsesOut(
        projects=sorted(projects, key=key),
        sources=sorted(inside.values(), key=key),
        grafana=sorted(grafana, key=key),
        install_namespace=install.namespace if install is not None else None,
    )
