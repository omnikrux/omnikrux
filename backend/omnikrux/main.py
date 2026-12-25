"""All of OmniKrux in one process: the hub, Kubernetes and Monitoring, one database.

The images run them apart (`omnikrux.hub`, `omnikrux.kubernetes.main`,
`omnikrux.monitoring.app`); this composition stays for the tests and for running from source."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from omnikrux.actions.approvals import ApprovalStore
from omnikrux.actions.approvals import router as approvals_router
from omnikrux.actions.jobs import JobRunner
from omnikrux.actions.pipeline import PlanStore
from omnikrux.actions.pipeline import router as actions_router
from omnikrux.audit.api import router as audit_router
from omnikrux.audit.store import AuditLog
from omnikrux.cloud.adapters import make_adapters
from omnikrux.cloud.api import router as cloud_router
from omnikrux.cloud.discovery import CloudDiscovery
from omnikrux.cloud.exec_bridge import ExecBridge
from omnikrux.cloud.http import CloudHttp
from omnikrux.cloud.store import CloudAccountStore
from omnikrux.cloud.tokens import CloudServices, TokenBroker
from omnikrux.clusters.api import router as clusters_router
from omnikrux.clusters.registry import ClusterRegistry
from omnikrux.config import Settings, load_settings
from omnikrux.db import init_db, make_engine, make_sessionmaker
from omnikrux.exec.api import _delete_node_shell as delete_and_audit
from omnikrux.exec.api import router as exec_router
from omnikrux.exec.sweep import NodeShellSweeper
from omnikrux.hub.startup import import_kubeconfig_files, mark_interrupted
from omnikrux.kube.client import CloudApiClient
from omnikrux.kube.connections import ClusterConnections, cloud_kube_error
from omnikrux.kube.source import KubeResourceSource
from omnikrux.kubernetes.assistant_pack import router as assistant_pack_router
from omnikrux.kubernetes.link import LocalApps
from omnikrux.logs.api import router as logs_router
from omnikrux.metrics.api import router as metrics_router
from omnikrux.metrics.cache import MetricsCache
from omnikrux.monitoring.router import router as monitoring_router
from omnikrux.monitoring.services import build_services
from omnikrux.portforward.api import router as portforward_router
from omnikrux.portforward.manager import PortForwardManager
from omnikrux.resources.api import router as resources_router
from omnikrux.resources.catalog import KindCatalog
from omnikrux.resources.kinds_api import router as kinds_router
from omnikrux.security.secrets import SecretBox
from omnikrux.stream_sessions import StreamSessions
from omnikrux.validation import validation_error
from omnikrux.watch.api import router as watch_router
from omnikrux.watch.hub import WatchHub
from omnikrux.web import mount_spa
from omnikrux.web_security import CrossOriginWriteGuard

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        settings = load_settings()
    try:
        forward_ports = settings.forward_ports
        forward_bind = settings.forward_bind
        endpoints = settings.endpoints
        if settings.cloud_discovery_seconds < 60:
            raise ValueError(
                "OMNIKRUX_CLOUD_DISCOVERY_SECONDS must be at least 60, "
                f"not {settings.cloud_discovery_seconds}."
            )
    except ValueError as exc:  # said in plain words, without a traceback
        raise SystemExit(f"OmniKrux can't start: {exc}") from None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.db_url)
        await init_db(engine)
        sessionmaker = make_sessionmaker(engine)
        box = SecretBox.from_settings(settings)
        registry = ClusterRegistry(sessionmaker, box, endpoints=endpoints)

        http = CloudHttp()
        store = CloudAccountStore(sessionmaker, box)
        dirs = settings.cloud_dirs
        adapters = make_adapters(http, endpoints, dirs, settings.onprem_hosts)
        broker = TokenBroker(registry, store, adapters)
        bridge = ExecBridge(dirs, endpoints, http)
        connections = ClusterConnections(
            registry, tokens_for=broker.tokens_for, exec_resolver=bridge.resolve
        )
        catalog = KindCatalog(connections, registry, is_cloud=registry.is_cloud)

        async def source_for(cluster_id: str, kind_key: str) -> KubeResourceSource:
            spec = await catalog.spec(cluster_id, kind_key)  # KindNotServed: the cache says so
            cloud = await registry.is_cloud(cluster_id)
            try:
                api = await connections.open_api(cluster_id)
            except Exception as exc:
                if not cloud:
                    raise
                raise cloud_kube_error("open the cluster connection", exc=exc) from None
            return KubeResourceSource(api, spec, cloud=cloud or isinstance(api, CloudApiClient))

        audit = AuditLog(sessionmaker, registry)
        forwards = PortForwardManager(
            connections,
            registry,
            audit,
            ports=forward_ports,
            bind=forward_bind,
            published_on=settings.port_forward_host,
        )
        streams = StreamSessions(registry)
        sweeper = NodeShellSweeper(
            connections,
            registry,
            lambda conn, c, ns, pod: delete_and_audit(conn, audit, c, ns, pod),
        )

        async def on_forget(cluster_id: str) -> None:
            catalog.forget(cluster_id)
            connections.forget(cluster_id)
            broker.forget(cluster_id)
            await asyncio.gather(
                forwards.stop_cluster(cluster_id),
                streams.stop_cluster(cluster_id),
                app.state.jobs.stop_cluster(cluster_id),
                metrics.forget(cluster_id),
            )

        hub = WatchHub(registry, source_for, on_forget=on_forget)
        apps = app.state.apps = LocalApps(app.state)
        discovery = CloudDiscovery(
            store, adapters, registry, apps, broker, interval=settings.cloud_discovery_seconds
        )
        await audit.start_chain()
        await mark_interrupted(audit)
        app.state.engine = engine
        app.state.sessionmaker = sessionmaker
        app.state.registry = registry
        app.state.cloud = CloudServices(store, adapters, broker, http, discovery)
        app.state.connections = connections
        app.state.catalog = catalog
        app.state.hub = hub
        app.state.audit = audit
        metrics = app.state.metrics = MetricsCache(connections)
        app.state.plans = PlanStore()
        app.state.approvals = ApprovalStore()  # never used without a hub: no identity, no switch
        jobs = app.state.jobs = JobRunner(audit)
        app.state.forwards = forwards
        app.state.streams = streams
        monitoring = app.state.monitoring = build_services(
            sessionmaker,
            box,
            connections,
            registry,
            audit=audit,
            alert_engine=settings.alert_engine,
            settings=settings,
        )
        try:
            for cluster_id in await import_kubeconfig_files(settings, registry):
                await hub.forget(cluster_id)
            discovery.start()
            sweeper.start()
            # Every rule's targets follow its scope's projects and links as they are now (waited
            # for at most 15 s), then the alert engine starts (nothing starts with
            # OMNIKRUX_ALERT_ENGINE=false).
            await monitoring.start_alerts()
            yield
        finally:
            await discovery.close()
            await sweeper.close()
            await jobs.close()  # first: a stopped drain still writes its audit record
            await forwards.close()  # likewise: every forward's record is finished
            await streams.close()
            await hub.close()
            await metrics.close()
            await monitoring.close()
            await catalog.close()
            await broker.close()
            await bridge.close()
            await http.close()
            await engine.dispose()

    app = FastAPI(
        title="OmniKrux", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.add_exception_handler(RequestValidationError, validation_error)
    app.state.settings = settings
    # No login yet, so no session cookie to check either: refuse writes that another site's
    # page sends (it could otherwise start a node shell or delete a cluster).
    app.add_middleware(CrossOriginWriteGuard)
    # No login yet: only answer to the hosts the user reaches us by, so a DNS-rebinding page can't.
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts, www_redirect=False
    )
    app.include_router(clusters_router)
    app.include_router(cloud_router)
    app.include_router(watch_router)
    app.include_router(resources_router)
    app.include_router(kinds_router)
    app.include_router(assistant_pack_router)
    app.include_router(logs_router)
    app.include_router(exec_router)
    app.include_router(audit_router)
    app.include_router(actions_router)
    app.include_router(approvals_router)
    app.include_router(metrics_router)
    app.include_router(portforward_router)
    app.include_router(monitoring_router)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    if settings.static_dir is not None and settings.static_dir.is_dir():
        mount_spa(app, settings.static_dir)  # last: must not shadow /api/*

    return app


app = create_app()
