"""Small reads for the assistant (X168): the clusters Monitoring may use, which Prometheus holds a
cluster's pod data, and the contact points by name and type. Each is a GET that changes nothing."""

import asyncio

from fastapi import APIRouter, HTTPException, Request

from omnikrux.monitoring.projects.types import Matcher
from omnikrux.monitoring.services import MonitoringServices
from omnikrux.monitoring.sources.connector import QueryRejected
from omnikrux.monitoring.sources.discovery import CLUSTER_GONE, UnknownCluster, transient_config
from omnikrux.monitoring.sources.health import SECRETS_UNREADABLE
from omnikrux.monitoring.sources.transport import SourceUnreachable
from omnikrux.monitoring.sources.types import ClusterTarget, SourceConfig

router = APIRouter()

# Kubernetes object data (kube-state-metrics) and container data (cAdvisor), by a metric each holds.
KUBE_METRICS = ("kube_pod_info", "kube_pod_container_status_restarts_total")
CONTAINER_METRICS = ("container_cpu_usage_seconds_total", "container_memory_working_set_bytes")
SELECTOR = '{__name__=~"' + "|".join((*KUBE_METRICS, *CONTAINER_METRICS)) + '"}'


async def pod_data(
    services: MonitoringServices, config: SourceConfig, matchers: tuple[Matcher, ...] = ()
) -> tuple[bool | None, bool | None, str | None]:
    """Whether this Prometheus holds Kubernetes object data and container data, `None` for both
    with the words when it could not be read."""
    if config.secrets_unreadable:
        return None, None, SECRETS_UNREADABLE
    try:
        names = await services.connectors.get(config.type).label_values(
            services.transports.for_source(config),
            "__name__",
            matchers=matchers,
            selector=SELECTOR,
            limit=20,
        )
    except (SourceUnreachable, QueryRejected) as exc:
        return None, None, exc.message
    return (
        any(n in names for n in KUBE_METRICS),
        any(n in names for n in CONTAINER_METRICS),
        None,
    )


@router.get("/assistant/clusters")
async def clusters(request: Request) -> list[dict]:
    """The clusters OmniKrux knows, by id and name (Monitoring's own read, for a person who can
    use Monitoring and not the Kubernetes app)."""
    return [
        {"id": c.id, "name": c.name, "provider": c.provider, "environment": c.environment}
        for c in await request.app.state.registry.list()
    ]


@router.get("/assistant/pod-data/{cluster_id}")
async def pod_data_of(cluster_id: str, request: Request) -> dict:
    """For each reachable Prometheus that discovery finds in the cluster: does it hold the pod
    data (kube-state-metrics) and the container data (cAdvisor). Only tools discovery found are
    asked, through the same service proxy and limits."""
    services: MonitoringServices = request.app.state.monitoring
    try:
        found = await services.discovery.find(cluster_id)
    except UnknownCluster:
        raise HTTPException(status_code=404, detail=CLUSTER_GONE) from None
    tools = [t for t in found.found if t.type == "prometheus" and t.state == "reachable"]

    async def one(tool) -> dict:
        target = ClusterTarget(cluster_id, tool.namespace, tool.service, tool.port, tool.scheme)
        config = transient_config(tool.service, "prometheus", target)
        kube, container, message = await pod_data(services, config)
        return {
            "namespace": tool.namespace,
            "service": tool.service,
            "port": tool.port,
            "source_id": tool.existing_source_id,
            "holds_kubernetes_objects": kube,
            "holds_container_data": container,
            "message": message,
        }

    return {
        "cluster_id": cluster_id,
        "state": found.state,
        "message": found.message,
        "prometheus": list(await asyncio.gather(*(one(t) for t in tools))),
    }


@router.get("/assistant/contact-points")
async def contact_points(request: Request) -> list[dict]:
    """Contact points by id, name and type; never the address or a secret."""
    store = request.app.state.monitoring.contact_points
    return [{"id": c.id, "name": c.name, "type": c.type} for c in await store.list()]
