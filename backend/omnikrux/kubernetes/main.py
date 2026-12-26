"""The Kubernetes app on its own: watches, resources, logs, exec, actions, metrics and
port-forwards. Clusters, credentials and audit come from the hub (`omnikrux.appkit`); it keeps
no database."""

import asyncio
import logging
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

from fastapi import APIRouter, FastAPI, HTTPException, Path, Request
from pydantic import BaseModel, Field

from omnikrux.actions.approvals import ApprovalStore, sweep_forever
from omnikrux.actions.approvals import router as approvals_router
from omnikrux.actions.jobs import JobRunner
from omnikrux.actions.pipeline import PlanStore, approval_mode
from omnikrux.actions.pipeline import router as actions_router
from omnikrux.appkit import (
    AppIdentity,
    HubAnswered,
    HubClient,
    HubClusters,
    HubUnreachable,
    RemoteAudit,
    heartbeat,
    mount_ui,
    own_url,
    secure_app,
)
from omnikrux.config import Settings, load_settings
from omnikrux.exec.api import _delete_node_shell as delete_and_audit
from omnikrux.exec.api import router as exec_router
from omnikrux.exec.sweep import NodeShellSweeper
from omnikrux.kube.client import CloudApiClient
from omnikrux.kube.connections import ClusterConnections, cloud_kube_error
from omnikrux.kube.http import KUBE_ERRORS
from omnikrux.kube.source import KubeResourceSource
from omnikrux.kube.tokens import ClusterUnavailable
from omnikrux.kubernetes import KUBERNETES_VERSION
from omnikrux.kubernetes.access import summary as access_summary
from omnikrux.kubernetes.assistant_pack import router as assistant_pack_router
from omnikrux.kubernetes.change_watch import ChangeWatch
from omnikrux.kubernetes.falco.routes import router as falco_router
from omnikrux.kubernetes.hub_share import internal as hub_share_internal
from omnikrux.kubernetes.images import images as images_page
from omnikrux.kubernetes.posture import posture as posture_page
from omnikrux.kubernetes.security import summary as security_summary
from omnikrux.kubernetes.security import words
from omnikrux.kubernetes.wazuh.routes import router as wazuh_router
from omnikrux.logs.api import router as logs_router
from omnikrux.metrics.api import router as metrics_router
from omnikrux.metrics.cache import MetricsCache
from omnikrux.portforward.api import router as portforward_router
from omnikrux.portforward.manager import PortForwardManager
from omnikrux.resources.api import router as resources_router
from omnikrux.resources.catalog import KindCatalog
from omnikrux.resources.kinds_api import router as kinds_router
from omnikrux.security.identity import Identity
from omnikrux.stream_sessions import StreamSessions
from omnikrux.watch.api import router as watch_router
from omnikrux.watch.hub import WatchHub

log = logging.getLogger(__name__)

PORT = 8082
NEEDS_HUB = "0.1.0"
PREFIXES = [
    "/api/watch",
    "/api/resources",
    "/api/kinds",
    "/api/logs",
    "/api/exec",
    "/api/actions",
    "/api/metrics",
    "/api/port-forwards",
    "/api/kubernetes",  # its assistant pack
    # One cluster's resources, logs download and metrics, below the hub's /api/clusters/<id>.
    "/api/clusters/*/pods",
    "/api/clusters/*/resources",
    "/api/clusters/*/deployments",
    "/api/clusters/*/nodes",
    "/api/clusters/*/secrets",
    "/api/clusters/*/kind-counts",
    "/api/clusters/*/assistant",  # the assistant pack's list route
]
HOLD_SECONDS = 60  # a removal the hub never finishes lets go of its hold after this long
REMOVING_WAIT_SECONDS = 38  # under the hub's 40 s call limit

internal = APIRouter(prefix="/internal")


class StatusIn(BaseModel):
    ids: list[str] = Field(max_length=1000)


class RemovingIn(BaseModel):
    cluster_id: str | None = None
    account_id: str | None = None


class RemovedIn(BaseModel):
    hold: str


@internal.post("/clusters/status")
async def statuses(body: StatusIn, request: Request) -> dict[str, list]:
    hub, catalog = request.app.state.hub, request.app.state.catalog
    return {cid: [*hub.status(cid), catalog.cached_version(cid)] for cid in body.ids}


@internal.post("/clusters/{cluster_id}/retry")
async def retry(cluster_id: str, request: Request) -> dict:
    await request.app.state.hub.retry(cluster_id)
    return {}


@internal.post("/clusters/{cluster_id}/forget")
async def forget(cluster_id: str, request: Request) -> dict:
    request.app.state.registry.forget(cluster_id)
    await request.app.state.hub.forget(cluster_id)
    return {}


@internal.post("/clusters/changed")
async def changed(request: Request) -> dict:
    request.app.state.registry.clear()
    await request.app.state.hub.clusters_changed()
    request.app.state.changes.clusters_changed()
    return {}


@internal.get("/clusters/{cluster_id}/uses")
async def uses(cluster_id: str) -> dict:
    # Watches, streams and forwards end with the cluster; nothing kept on it to warn about.
    return {"items": []}


@internal.get("/security/{cluster_id}")
async def security(cluster_id: str, request: Request) -> dict:
    """The cluster's security summary, read only, for the Compliance app through the hub relay
    (the relay lets only Compliance ask). A cluster that can't be opened answers in words."""
    state = request.app.state
    try:
        async with state.connections.api(cluster_id) as api:
            return await security_summary(api, datetime.now(UTC))
    except KeyError:
        return {"error": "OmniKrux doesn't know this cluster."}
    except (*KUBE_ERRORS, HubAnswered) as exc:
        cloud = await state.registry.is_cloud(cluster_id)
        return {"error": words(exc, "open the cluster connection", cloud=cloud)}


@internal.get("/images/{cluster_id}/{page}")
async def running_images(cluster_id: str, request: Request, page: int = Path(ge=0)) -> dict:
    """The images running in the cluster, one page, read only, for the Security app through the
    hub relay (the relay lets only Security ask). The page is in the path: the relay drops queries."""
    state = request.app.state
    try:
        async with state.connections.api(cluster_id) as api:
            return await images_page(api, page)
    except KeyError:
        return {"error": "OmniKrux doesn't know this cluster."}
    except (*KUBE_ERRORS, HubAnswered) as exc:
        cloud = await state.registry.is_cloud(cluster_id)
        return {"error": words(exc, "open the cluster connection", cloud=cloud)}


@internal.get("/posture/{cluster_id}/{page}")
async def cluster_posture(cluster_id: str, request: Request, page: int = Path(ge=0)) -> dict:
    """The cluster's workload, GitOps, policy and secret-store objects with every secret value
    removed, one page, read only, for the Security app through the hub relay (the relay lets
    only Security ask). The page is in the path: the relay drops queries."""
    state = request.app.state
    try:
        async with state.connections.api(cluster_id) as api:
            return await posture_page(api, page)
    except KeyError:
        return {"error": "OmniKrux doesn't know this cluster."}
    except (*KUBE_ERRORS, HubAnswered) as exc:
        cloud = await state.registry.is_cloud(cluster_id)
        return {"error": words(exc, "open the cluster connection", cloud=cloud)}


@internal.get("/access/{cluster_id}")
async def access(cluster_id: str, request: Request) -> dict:
    """The cluster's RBAC bindings with their subjects, read only, for the Compliance Access area
    through the hub relay (the relay lets only Compliance ask)."""
    state = request.app.state
    try:
        async with state.connections.api(cluster_id) as api:
            return await access_summary(api, datetime.now(UTC))
    except KeyError:
        return {"error": "OmniKrux doesn't know this cluster."}
    except (*KUBE_ERRORS, HubAnswered) as exc:
        cloud = await state.registry.is_cloud(cluster_id)
        return {"error": words(exc, "open the cluster connection", cloud=cloud)}


@internal.get("/evidence")
async def evidence(request: Request) -> dict:
    """Each cluster's environment and whether a change to it waits for a second person, read
    only, for the Compliance change checks through the hub relay: `approval_mode` asked for a
    person signed in the usual way (break-glass goes at once, and is said in the audit)."""
    state = request.app.state
    person = Identity("user", "", "", "", "sso")
    try:
        clusters = await state.registry.list()
        waits = {
            e: await approval_mode(state, person, e) == "wait"
            for e in {c.environment for c in clusters}
        }
    except HTTPException as exc:  # the hub can't say whether compliance mode is on
        return {"error": exc.detail["message"] if isinstance(exc.detail, dict) else str(exc.detail)}
    except (ClusterUnavailable, HubUnreachable, HubAnswered):
        return {"error": "The cluster list couldn't be read from the hub."}
    rows = [{"id": c.id, "name": c.name, "environment": c.environment.value,
             "second_approver": waits[c.environment]} for c in clusters]  # fmt: skip
    return {"read_at": datetime.now(UTC).isoformat(), "clusters": rows}


@internal.post("/streams/removing")
async def removing(body: RemovingIn, request: Request) -> dict:
    """Stop the sessions that clean up after themselves (node shells) while the cluster and its
    credentials are still there, and keep new ones from starting until `removed`."""
    if (body.cluster_id is None) == (body.account_id is None):
        return {"hold": None}
    holds: dict[str, asyncio.Event] = request.app.state.holds
    streams: StreamSessions = request.app.state.streams
    hold = secrets.token_urlsafe(16)
    entered, done = asyncio.Event(), holds.setdefault(hold, asyncio.Event())

    async def hold_open() -> None:
        try:
            async with streams.removing(cluster_id=body.cluster_id, account_id=body.account_id):
                entered.set()
                with suppress(TimeoutError):
                    await asyncio.wait_for(done.wait(), HOLD_SECONDS)
        finally:
            holds.pop(hold, None)

    task = asyncio.create_task(hold_open())
    request.app.state.hold_tasks.add(task)
    task.add_done_callback(request.app.state.hold_tasks.discard)
    with suppress(TimeoutError):
        await asyncio.wait_for(entered.wait(), REMOVING_WAIT_SECONDS)
    return {"hold": hold}


@internal.post("/streams/removed")
async def removed(body: RemovedIn, request: Request) -> dict:
    if (event := request.app.state.holds.get(body.hold)) is not None:
        event.set()
    return {}


def create_app(settings: Settings | None = None, *, port: int = PORT) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    try:
        forward_ports = settings.forward_ports
        forward_bind = settings.forward_bind
    except ValueError as exc:
        raise SystemExit(f"OmniKrux can't start: {exc}") from None
    me = AppIdentity("kubernetes", "Kubernetes", KUBERNETES_VERSION, NEEDS_HUB, PREFIXES)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        app.state.compliance_on = hub_client.compliance_on
        app.state.person_now = hub_client.person_now
        clusters = HubClusters(hub_client)
        connections = ClusterConnections(clusters, tokens_for=clusters.tokens_for)
        catalog = KindCatalog(connections, clusters, is_cloud=clusters.is_cloud)

        async def source_for(cluster_id: str, kind_key: str) -> KubeResourceSource:
            spec = await catalog.spec(cluster_id, kind_key)
            cloud = await clusters.is_cloud(cluster_id)
            try:
                api = await connections.open_api(cluster_id)
            except Exception as exc:
                if not cloud:
                    raise
                raise cloud_kube_error("open the cluster connection", exc=exc) from None
            return KubeResourceSource(api, spec, cloud=cloud or isinstance(api, CloudApiClient))

        audit = RemoteAudit(hub_client, "kubernetes")

        async def check_owners(refs: list[str]) -> dict:
            return (await hub_client.call("POST", "/internal/people/check", {"refs": refs}))[
                "grants"
            ]

        forwards = PortForwardManager(
            connections,
            clusters,
            audit,
            ports=forward_ports,
            bind=forward_bind,
            published_on=settings.port_forward_host,
            check_owners=check_owners,
        )
        streams = StreamSessions(clusters)
        sweeper = NodeShellSweeper(
            connections,
            clusters,
            lambda conn, c, ns, pod: delete_and_audit(conn, audit, c, ns, pod),
        )
        jobs = JobRunner(audit)

        async def report_changes(body: dict) -> None:
            await hub_client.call("POST", "/internal/changes", body)

        changes = ChangeWatch(connections, clusters, report_changes)

        async def on_forget(cluster_id: str) -> None:
            catalog.forget(cluster_id)
            connections.forget(cluster_id)
            clusters.forget(cluster_id)
            await asyncio.gather(
                forwards.stop_cluster(cluster_id),
                streams.stop_cluster(cluster_id),
                jobs.stop_cluster(cluster_id),
                metrics.forget(cluster_id),
                changes.forget(cluster_id),
            )

        hub = WatchHub(clusters, source_for, on_forget=on_forget)
        app.state.registry = clusters
        app.state.connections = connections
        app.state.catalog = catalog
        app.state.hub = hub
        app.state.audit = audit
        metrics = app.state.metrics = MetricsCache(connections)
        app.state.plans = PlanStore()
        app.state.approvals = ApprovalStore()

        async def notify(body: dict) -> None:
            await hub_client.call("POST", "/internal/notify", body)

        app.state.notify = notify
        app.state.jobs = jobs
        app.state.changes = changes
        app.state.forwards = forwards
        app.state.streams = streams
        app.state.holds = {}
        app.state.hold_tasks = set()
        expiry = asyncio.create_task(sweep_forever(app.state))
        try:
            sweeper.start()
            changes.start()
            async with heartbeat(hub_client, me, own_url(settings, port)):
                yield
        finally:
            expiry.cancel()
            for event in list(app.state.holds.values()):
                event.set()
            await sweeper.close()
            await changes.close()
            await jobs.close()  # first: a stopped drain still writes its audit record
            await forwards.close()
            await streams.close()
            await hub.close()
            await metrics.close()
            await catalog.close()
            await hub_client.close()

    app = FastAPI(title="OmniKrux Kubernetes", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.include_router(internal)
    app.include_router(hub_share_internal)
    app.include_router(assistant_pack_router)
    app.include_router(wazuh_router)
    app.include_router(falco_router)
    app.include_router(watch_router)
    app.include_router(resources_router)
    app.include_router(kinds_router)
    app.include_router(logs_router)
    app.include_router(exec_router)
    app.include_router(actions_router)
    app.include_router(approvals_router)
    app.include_router(metrics_router)
    app.include_router(portforward_router)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
