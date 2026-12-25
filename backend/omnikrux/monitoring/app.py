"""The Monitoring app on its own: its own database and secret key; clusters, credentials and
audit come from the hub (`omnikrux.appkit`)."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request

from omnikrux.actions.jobs import JobRunner
from omnikrux.actions.pipeline import PlanStore
from omnikrux.actions.pipeline import router as actions_router
from omnikrux.appkit import (
    AppIdentity,
    HubClient,
    HubClusters,
    RemoteAudit,
    heartbeat,
    mount_ui,
    own_url,
    secure_app,
)
from omnikrux.config import Settings, load_settings
from omnikrux.db import MONITORING_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.kube.connections import ClusterConnections
from omnikrux.monitoring.evidence import internal as evidence_internal
from omnikrux.monitoring.hub_share import internal as hub_share
from omnikrux.monitoring.projects.cluster_uses import cluster_uses
from omnikrux.monitoring.quiet import internal as quiet_internal
from omnikrux.monitoring.roles import check_action_role
from omnikrux.monitoring.router import router as monitoring_router
from omnikrux.monitoring.services import build_services, close_all
from omnikrux.resources.catalog import KindCatalog
from omnikrux.security.secrets import SecretBox

MONITORING_VERSION = "0.1.0"
PORT = 8083
NEEDS_HUB = "0.1.0"
PLAN_PREFIX = "monitoring-"
# Its plans are applied at /api/actions/<plan id>; the id's prefix tells the hub they are its.
PREFIXES = ["/api/monitoring", "/api/actions/" + PLAN_PREFIX]

internal = APIRouter(prefix="/internal")


@internal.post("/clusters/{cluster_id}/forget")
async def forget(cluster_id: str, request: Request) -> dict:
    state = request.app.state
    state.catalog.forget(cluster_id)
    state.connections.forget(cluster_id)
    state.registry.forget(cluster_id)
    await state.jobs.stop_cluster(cluster_id)
    return {}


@internal.post("/clusters/changed")
async def changed(request: Request) -> dict:
    request.app.state.registry.clear()
    return {}


@internal.get("/clusters/{cluster_id}/uses")
async def uses(cluster_id: str, request: Request) -> dict:
    found = await cluster_uses(cluster_id, request)
    items = [
        *({"kind": "project", "name": name, "detail": None} for name in found.projects),
        *({"kind": "source", "name": name, "detail": None} for name in found.sources),
        *({"kind": "grafana", "name": name, "detail": None} for name in found.grafana),
    ]
    if found.install_namespace is not None:
        items.append(
            {"kind": "install", "name": "Monitoring tools", "detail": found.install_namespace}
        )
    return {"items": items}


def create_app(settings: Settings | None = None, *, port: int = PORT) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("monitoring", "Monitoring", MONITORING_VERSION, NEEDS_HUB, PREFIXES)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.db_url)
        try:
            await init_db(engine, (MONITORING_CHAIN,))
        except BaseException:
            await engine.dispose()
            raise
        sessionmaker = make_sessionmaker(engine)
        box = SecretBox.from_settings(settings)
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        clusters = HubClusters(hub_client)
        connections = ClusterConnections(clusters, tokens_for=clusters.tokens_for)
        catalog = KindCatalog(connections, clusters, is_cloud=clusters.is_cloud)
        audit = RemoteAudit(hub_client, "monitoring")
        app.state.engine = engine
        app.state.sessionmaker = sessionmaker
        app.state.registry = clusters
        app.state.connections = connections
        app.state.catalog = catalog
        app.state.audit = audit
        app.state.plans = PlanStore(id_prefix=PLAN_PREFIX)
        jobs = app.state.jobs = JobRunner(audit)
        monitoring = app.state.monitoring = build_services(
            sessionmaker,
            box,
            connections,
            clusters,  # type: ignore[arg-type]  # the hub's clusters, read like the registry
            audit=audit,  # type: ignore[arg-type]  # begin/finish through the hub
            alert_engine=settings.alert_engine,
            settings=settings,
            hub=hub_client,
        )
        try:
            async with heartbeat(hub_client, me, own_url(settings, port), settings):
                # Waits at most 15 s for the rules' targets (see `start_alerts`); the hub may
                # still be starting, and the engine keeps trying.
                await monitoring.start_alerts()
                yield
        finally:
            await close_all(
                jobs.close, monitoring.close, catalog.close, hub_client.close, engine.dispose
            )

    app = FastAPI(title="OmniKrux Monitoring", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.include_router(internal)
    app.include_router(evidence_internal)
    app.include_router(quiet_internal)
    app.include_router(hub_share)
    app.include_router(monitoring_router)
    app.include_router(actions_router, dependencies=[Depends(check_action_role)])
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
