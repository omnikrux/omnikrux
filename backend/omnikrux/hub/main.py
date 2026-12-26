"""The hub process: clusters, cloud accounts, audit, the shell's files and the apps' doorway."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlencode

import aiohttp
import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from omnikrux.appkit import BodyLimitGuard, mount_ui
from omnikrux.audit.api import keep_days
from omnikrux.audit.api import router as audit_router
from omnikrux.audit.store import AuditLog, keep_audit
from omnikrux.cloud.adapters import make_adapters
from omnikrux.cloud.api import router as cloud_router
from omnikrux.cloud.discovery import CloudDiscovery
from omnikrux.cloud.exec_bridge import ExecBridge
from omnikrux.cloud.http import CloudHttp
from omnikrux.cloud.store import CloudAccountStore
from omnikrux.cloud.tokens import CloudServices, TokenBroker
from omnikrux.clusters.api import router as clusters_router
from omnikrux.clusters.registry import ClusterRegistry
from omnikrux.config import Settings, join_key_problem, load_settings, missing_join_keys
from omnikrux.db import HUB_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.hub import INTERNAL_PORT, KNOWN_APPS
from omnikrux.hub.accounts.routes import internal as accounts_internal
from omnikrux.hub.accounts.routes import router as accounts_router
from omnikrux.hub.accounts.service import AccountService
from omnikrux.hub.accounts.store import AccountStore
from omnikrux.hub.across import router as across_router
from omnikrux.hub.agent_apply import router as agent_apply_router
from omnikrux.hub.alive import Alive
from omnikrux.hub.alive import router as alive_router
from omnikrux.hub.api import router as hub_router
from omnikrux.hub.apps import AppDirectory, RemoteApps
from omnikrux.hub.backups import internal as backups_internal
from omnikrux.hub.backups import router as backups_router
from omnikrux.hub.backups import run_hub as run_backups
from omnikrux.hub.changes import internal as changes_internal
from omnikrux.hub.changes import keep_changes
from omnikrux.hub.changes import router as changes_router
from omnikrux.hub.compliance import internal as compliance_internal
from omnikrux.hub.compliance import router as compliance_router
from omnikrux.hub.compliance import strict_notices, watch
from omnikrux.hub.incidents import router as incidents_router
from omnikrux.hub.internal import router as internal_router
from omnikrux.hub.notify.channels import ChannelStore
from omnikrux.hub.notify.notices import Notices
from omnikrux.hub.notify.notifier import Notifier
from omnikrux.hub.notify.routes import internal as notify_internal
from omnikrux.hub.notify.routes import router as notify_router
from omnikrux.hub.open_links import router as open_links_router
from omnikrux.hub.people.credentials import new_setup_code
from omnikrux.hub.people.directory import Directory
from omnikrux.hub.people.directory import router as directory_router
from omnikrux.hub.people.gate import SignInGate
from omnikrux.hub.people.oidc import Oidc
from omnikrux.hub.people.routes import Failures
from omnikrux.hub.people.routes import router as people_router
from omnikrux.hub.people.store import People
from omnikrux.hub.people.streams import Streams
from omnikrux.hub.ping import router as ping_router
from omnikrux.hub.proxy import CONNECT_SECONDS
from omnikrux.hub.proxy import router as proxy_router
from omnikrux.hub.secops import internal as secops_internal
from omnikrux.hub.server_report import router as server_report_router
from omnikrux.hub.startup import import_kubeconfig_files, mark_interrupted
from omnikrux.hub.unlocks import Unlocks
from omnikrux.hub.unlocks import router as unlocks_router
from omnikrux.joinkey import InternalGate
from omnikrux.kube.connections import ClusterConnections
from omnikrux.security.secrets import SecretBox
from omnikrux.validation import validation_error
from omnikrux.web import mount_spa
from omnikrux.web_security import CrossOriginWriteGuard, SecurityHeaders

log = logging.getLogger(__name__)


class UntrustedProxyWarning:
    """Logs once when a peer outside OMNIKRUX_TRUSTED_PROXIES says the browser came over HTTPS:
    its header is ignored, so the session cookie loses Secure until the variable is set."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.warned = False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            not self.warned
            and scope["type"] in ("http", "websocket")
            and scope["scheme"] not in ("https", "wss")
            and b"https" in dict(scope["headers"]).get(b"x-forwarded-proto", b"").lower()
        ):
            self.warned = True
            peer = (scope.get("client") or ("unknown",))[0]
            log.warning(
                "%s sent X-Forwarded-Proto: https but is not in OMNIKRUX_TRUSTED_PROXIES, so the "
                "header is ignored and session cookies are not marked Secure. Add the proxy's "
                "address to OMNIKRUX_TRUSTED_PROXIES.",
                peer,
            )
        await self.app(scope, receive, send)


class PublicTrustedHost(TrustedHostMiddleware):
    """Only the hosts the user reaches OmniKrux by, on the public port (no DNS rebinding); apps
    reach the internal port by the hub's container name, behind the join key."""

    def __init__(
        self, app: ASGIApp, *, internal_port: int, app_addresses: set[str], **options: Any
    ) -> None:
        super().__init__(app, **options)
        self.internal_port = internal_port
        self.app_addresses = app_addresses

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        server = scope.get("server")
        if server is not None and server[1] == self.internal_port:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and scope.get("path") == "/api/health":
            # The container's health check calls by 127.0.0.1 whatever the allowed hosts are.
            await self.app(scope, receive, send)
            return
        client = scope.get("client")
        if scope["type"] in ("http", "websocket") and client and client[0] in self.app_addresses:
            # An app container has no business on the public port (it would skip its join key).
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await JSONResponse({"detail": "Apps use the internal port."}, status_code=403)(
                scope, receive, send
            )
            return
        await super().__call__(scope, receive, send)


def create_app(
    settings: Settings | None = None,
    *,
    internal_port: int = INTERNAL_PORT,
    outside_http: httpx.AsyncClient | None = None,
) -> FastAPI:
    """`outside_http` is the client for providers and channels (tests pass a faked transport)."""
    if settings is None:
        settings = load_settings()
    if problem := join_key_problem(settings):
        raise SystemExit(f"OmniKrux can't start: {problem}")
    if note := missing_join_keys(settings):
        log.warning(note)
    try:
        endpoints = settings.endpoints
        if settings.cloud_discovery_seconds < 60:
            raise ValueError(
                "OMNIKRUX_CLOUD_DISCOVERY_SECONDS must be at least 60, "
                f"not {settings.cloud_discovery_seconds}."
            )
    except ValueError as exc:
        raise SystemExit(f"OmniKrux can't start: {exc}") from None

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.db_url)
        await init_db(engine, (HUB_CHAIN,))
        sessionmaker = make_sessionmaker(engine)
        box = SecretBox.from_settings(settings)
        registry = ClusterRegistry(sessionmaker, box, endpoints=endpoints)
        http = CloudHttp()
        store = CloudAccountStore(sessionmaker, box)
        adapters = make_adapters(http, endpoints, settings.cloud_dirs, settings.onprem_hosts)
        broker = TokenBroker(registry, store, adapters)
        bridge = ExecBridge(settings.cloud_dirs, endpoints, http)
        connections = ClusterConnections(
            registry, tokens_for=broker.tokens_for, exec_resolver=bridge.resolve
        )
        audit = AuditLog(sessionmaker, registry)
        directory = AppDirectory(
            sessionmaker,
            audit,
            join_keys=settings.app_join_keys,
            app_hosts=tuple(settings.app_hosts),
        )
        await directory.load()
        apps = RemoteApps(directory)
        discovery = CloudDiscovery(
            store, adapters, registry, apps, broker, interval=settings.cloud_discovery_seconds
        )
        outside = outside_http or httpx.AsyncClient(timeout=15, follow_redirects=False)
        notices = Notices(sessionmaker)
        people = People(sessionmaker, box)
        app.state.people = people
        audit.stream = await people.strict()  # from the first record written at this start
        await audit.start_chain()
        await mark_interrupted(audit, opened_by=None)  # the hub's own; apps' close on restart
        keeper = keep_audit(audit, lambda: keep_days(settings, sessionmaker))
        changes_keeper = asyncio.create_task(keep_changes(sessionmaker))
        app.state.oidc = Oidc(outside)
        app.state.sso_directory = sso_directory = Directory(
            sessionmaker, box, people, outside, audit
        )
        app.state.streams = streams = Streams(people)
        app.state.unlocks = unlocks = Unlocks(people, audit)
        app.state.failures = Failures()
        app.state.setup_lock = asyncio.Lock()
        app.state.setup_code = None
        if not await people.claimed():
            # A new code at every start until someone claims the install; it lives only here.
            app.state.setup_code = new_setup_code()
            log.warning(
                "OmniKrux is not set up. Setup code: %s (enter it in the browser to create "
                "the first administrator)",
                app.state.setup_code,
            )
        checker = asyncio.create_task(streams.run())
        app.state.engine = engine
        app.state.sessionmaker = sessionmaker
        app.state.registry = registry
        app.state.cloud = CloudServices(store, adapters, broker, http, discovery)
        app.state.connections = connections
        app.state.audit = audit
        app.state.directory = directory
        app.state.apps = apps
        app.state.notices = notices
        app.state.accounts = AccountService(
            AccountStore(sessionmaker, box), outside, directory, notices, people
        )
        app.state.notifier = Notifier(
            ChannelStore(sessionmaker, box), notices, app.state.accounts, audit, outside
        )
        # No pool cap: every open stream holds a connection, and the all-in-one had no limit.
        app.state.proxy_http = aiohttp.ClientSession(
            cookie_jar=aiohttp.DummyCookieJar(),
            auto_decompress=False,
            connector=aiohttp.TCPConnector(limit=0),
            timeout=aiohttp.ClientTimeout(total=None, connect=CONNECT_SECONDS),
        )
        app.state.alive = alive = Alive(sessionmaker, box, outside)
        await strict_notices(app.state)
        watcher = asyncio.create_task(watch(app.state))
        caller = asyncio.create_task(alive.run())
        backups = run_backups(app.state)
        reader = asyncio.create_task(sso_directory.run())
        try:
            for cluster_id in await import_kubeconfig_files(settings, registry):
                await apps.forget(cluster_id)
            discovery.start()
            yield
        finally:
            checker.cancel()
            watcher.cancel()
            reader.cancel()
            caller.cancel()
            backups.cancel()
            await asyncio.gather(checker, watcher, reader, caller, backups, return_exceptions=True)
            await streams.close()
            await unlocks.lock_all(None, "OmniKrux stopped.")
            keeper.cancel()
            changes_keeper.cancel()
            await asyncio.gather(keeper, changes_keeper, return_exceptions=True)
            await discovery.close()
            await app.state.proxy_http.close()
            await directory.close()
            await broker.close()
            await bridge.close()
            await http.close()
            if outside_http is None:
                await outside.aclose()
            await engine.dispose()

    # No generated API pages (X230): the kept addresses are on omnikrux.com/docs/user/api.
    app = FastAPI(
        title="OmniKrux hub", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.add_exception_handler(RequestValidationError, validation_error)
    app.state.settings = settings
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
    app.add_middleware(CrossOriginWriteGuard)
    app.add_middleware(BodyLimitGuard)
    app.add_middleware(SignInGate)  # inside the trusted-host check, before any body is read
    app.add_middleware(UntrustedProxyWarning)  # inside the proxy headers: sees what they set
    if settings.trusted_proxies:
        # Inside the host and join-key checks, which judge the real peer; the gate and the
        # routes see the browser's scheme and address as the trusted proxy reports them.
        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.trusted_proxies)
    # shortcut: addresses are learned from the first join-key call, so right after a restart an
    # app address is not yet refused on the public port; resolve the service names at start.
    app_addresses: set[str] = set()
    app.add_middleware(
        PublicTrustedHost,
        app_addresses=app_addresses,
        allowed_hosts=settings.allowed_hosts,
        www_redirect=False,
        internal_port=internal_port,
    )
    # Outermost: the internal port answers only /internal/* with the join key (apps reach it by
    # the hub's container name, so the trusted-host check doesn't apply there).
    app.add_middleware(
        InternalGate,
        keys=settings.app_join_keys,
        internal_port=internal_port,
        app_addresses=app_addresses,
    )
    app.add_middleware(
        SecurityHeaders, static_dir=settings.static_dir
    )  # on every answer, refusals included
    app.include_router(internal_router)
    app.include_router(agent_apply_router)
    app.include_router(compliance_internal)
    app.include_router(secops_internal)
    app.include_router(compliance_router)
    app.include_router(people_router)
    app.include_router(directory_router)
    app.include_router(accounts_internal)
    app.include_router(notify_internal)
    app.include_router(hub_router)
    app.include_router(across_router)
    app.include_router(incidents_router)
    app.include_router(accounts_router)
    app.include_router(notify_router)
    app.include_router(alive_router)
    app.include_router(backups_router)
    app.include_router(backups_internal)
    app.include_router(clusters_router)
    app.include_router(unlocks_router)
    app.include_router(cloud_router)
    app.include_router(audit_router)
    app.include_router(changes_internal)
    app.include_router(changes_router)

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/auth/callback", include_in_schema=False)
    async def chatgpt_callback(request: Request) -> Response:
        """Where OpenAI sends the browser after "Continue with ChatGPT" (X164). No session needed
        (the browser may be on `localhost`, the redirect is to `127.0.0.1`): it stores nothing and
        hands the values to the Settings page in the fragment, on the host named by the state's
        first letter, never one from the request."""
        q = request.query_params
        host = {"l": "localhost", "i": "127.0.0.1"}.get(q.get("state", "")[:1])
        port = request.url.port
        if host is None or (port is not None and not 1 <= port <= 65535):
            return Response(
                "This sign-in link is not valid.", status_code=400, media_type="text/plain"
            )
        keep = {k: q[k][:2000] for k in ("code", "state", "client_id", "error") if k in q}
        to = f"http://{host}{f':{port}' if port else ''}/#/settings/assistant?{urlencode(keep)}"
        return Response(
            status_code=303,
            headers={"Location": to, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    # The scripts that run in the hub's origin come from the hub's own files, never from an app.
    @app.get("/apps/{app_id}/", include_in_schema=False)
    async def app_page(app_id: str) -> RedirectResponse:
        return RedirectResponse(f"/#/{app_id}")  # a browser address: the shell

    for app_id in KNOWN_APPS:
        mount_ui(app, app_id, settings.ui_root / app_id)
    app.include_router(ping_router)
    app.include_router(open_links_router)
    app.include_router(server_report_router)
    app.include_router(proxy_router)  # after the hub's own routes: it takes the rest of /api
    if settings.static_dir is not None and settings.static_dir.is_dir():
        mount_spa(app, settings.static_dir)  # last: must not shadow /api/* or /apps/*
    return app
