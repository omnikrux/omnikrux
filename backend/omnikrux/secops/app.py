"""The Security app on its own: its own database (connections, repos, findings, fix PRs); the
hub signs people in, keeps the audit and sends the notices (`omnikrux.appkit`)."""

import asyncio
import os
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from sqlalchemy import update

from omnikrux.appkit import (
    AppIdentity,
    RemoteAudit,
    heartbeat,
    mount_ui,
    own_url,
    secure_app,
)
from omnikrux.audit.store import AuditUnavailable, no_audit_message
from omnikrux.config import Settings, load_settings
from omnikrux.db import SECOPS_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.secops import (
    api,
    assistant_pack,
    assistant_plan,
    clusterapi,
    code,
    evidence,
    exploits,
    exposureapi,
    fixes,
    hub_share,
    pipelines,
    scanner,
)
from omnikrux.secops.detections import api as detections_api
from omnikrux.secops.models import Fix
from omnikrux.secops.platforms import make_platform
from omnikrux.secops.registries import make_registry
from omnikrux.secops.router import fail, hide_names_for_viewers
from omnikrux.secops.router import router as secops_router
from omnikrux.secops.siem import api as siem_api
from omnikrux.secops.siem import sending, sending_api
from omnikrux.security.secrets import SecretBox

SECOPS_VERSION = "0.1.0"
PORT = 8088
NEEDS_HUB = "0.2.0"
PREFIXES = ["/api/secops"]
STOPPED = (
    "OmniKrux stopped while opening this PR. Check the platform for its branch, then plan again."
)


async def no_audit(request: Request, exc: AuditUnavailable):
    """No audit, no change: any route that could not write its record answers 503."""
    refused = fail(503, "audit_unavailable", no_audit_message(exc))
    return await http_exception_handler(request, refused)


def create_app(
    settings: Settings | None = None, *, port: int = PORT, daily: bool = True
) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("secops", "Security", SECOPS_VERSION, NEEDS_HUB, PREFIXES)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.db_url)
        await init_db(engine, (SECOPS_CHAIN,))
        async with make_sessionmaker(engine)() as session:  # a stop while opening a PR
            await session.execute(
                update(Fix).where(Fix.status == "opening").values(status="failed", error=STOPPED)
            )
            await session.commit()
        hub_client = scanner.Hub(settings.hub_url, settings.join_key or "")
        state = app.state
        state.sessionmaker = make_sessionmaker(engine)
        state.hub = hub_client
        state.audit = RemoteAudit(hub_client, "secops")
        state.clock = lambda: datetime.now(UTC)
        state.box = SecretBox.from_settings(settings)
        state.make_platform = make_platform
        state.make_registry = make_registry
        state.tools = code.Tools()
        state.fetch = exploits.download  # KEV and EPSS, replaced in tests
        state.data_dir = settings.data_dir
        state.trivy_cache = settings.data_dir / "trivy"
        state.trivy_lock = asyncio.Lock()  # one Trivy database refresh at a time
        shutil.rmtree(settings.data_dir / "tmp", ignore_errors=True)  # copies a stopped scan left
        state.scans = {}  # scan id to its running task
        state.retry_at, state.retries = None, 0  # the live scan's next try after a miss
        state.fixes_looked_at = None
        state.writing = asyncio.Lock()  # one change at a time: each checks, then writes
        state.starting = asyncio.Lock()  # one scan start at a time (add_connection holds writing)
        runner = asyncio.create_task(scanner.jobs(state)) if daily else None
        sender = asyncio.create_task(sending.loop(state)) if daily else None
        try:
            async with heartbeat(hub_client, me, own_url(settings, port), settings):
                yield
        finally:
            for task in [runner, sender, *state.scans.values()]:
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            await hub_client.close()
            await engine.dispose()

    app = FastAPI(title="OmniKrux Security", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.middleware("http")(hide_names_for_viewers)
    app.add_exception_handler(AuditUnavailable, no_audit)
    app.include_router(secops_router)
    app.include_router(assistant_pack.router)
    app.include_router(assistant_plan.router)
    app.include_router(fixes.router)
    app.include_router(pipelines.router)
    app.include_router(api.router)
    app.include_router(clusterapi.router)
    app.include_router(exposureapi.router)
    app.include_router(evidence.internal)
    app.include_router(hub_share.internal)
    app.include_router(siem_api.router)
    app.include_router(sending_api.router)
    app.include_router(detections_api.router)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
