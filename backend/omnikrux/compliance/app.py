"""The Compliance app on its own: its own database (scans, tasks, the risk register); the hub
signs people in, keeps the audit and hands out facts about OmniKrux (`omnikrux.appkit`)."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler

from omnikrux.appkit import (
    AppIdentity,
    HubClient,
    RemoteAudit,
    heartbeat,
    mount_ui,
    own_url,
    secure_app,
)
from omnikrux.audit.store import AuditUnavailable, no_audit_message
from omnikrux.compliance import (
    assistant_pack,
    assistant_plan,
    export,
    frameworks,
    hub_share,
    isms,
    reminders,
    reviews,
    scan,
    tasks,
)
from omnikrux.compliance.router import fail
from omnikrux.compliance.router import router as compliance_router
from omnikrux.config import Settings, load_settings
from omnikrux.db import COMPLIANCE_CHAIN, init_db, make_engine, make_sessionmaker

COMPLIANCE_VERSION = "0.1.0"
PORT = 8087
NEEDS_HUB = "0.2.0"
PREFIXES = ["/api/compliance"]


async def no_audit(request: Request, exc: AuditUnavailable):
    """No audit, no change: any route that could not write its record answers 503."""
    refused = fail(503, "audit_unavailable", no_audit_message(exc))
    return await http_exception_handler(request, refused)


def create_app(
    settings: Settings | None = None, *, port: int = PORT, daily: bool = True
) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("compliance", "Compliance", COMPLIANCE_VERSION, NEEDS_HUB, PREFIXES)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.db_url)
        await init_db(engine, (COMPLIANCE_CHAIN,))
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        state = app.state
        state.sessionmaker = make_sessionmaker(engine)
        state.hub = hub_client
        state.audit = RemoteAudit(hub_client, "compliance")
        state.clock = lambda: datetime.now(UTC)
        state.read_facts = scan.read_facts
        state.switched_on = False  # the hub turned it on but no scan has said so yet
        state.writing = asyncio.Lock()  # one change at a time: each checks, then writes
        jobs = (scan.daily, reminders.hourly) if daily else ()
        runners = [asyncio.create_task(job(state)) for job in jobs]
        try:
            async with heartbeat(hub_client, me, own_url(settings, port), settings):
                yield
        finally:
            for runner in runners:
                runner.cancel()
                with suppress(asyncio.CancelledError):
                    await runner
            await hub_client.close()
            await engine.dispose()

    app = FastAPI(title="OmniKrux Compliance", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.add_exception_handler(AuditUnavailable, no_audit)
    app.include_router(compliance_router)
    app.include_router(assistant_pack.router)
    app.include_router(assistant_plan.router)
    app.include_router(tasks.router)
    app.include_router(isms.router)
    app.include_router(isms.mine)
    app.include_router(frameworks.router)
    app.include_router(reviews.router)
    app.include_router(reviews.mine)
    app.include_router(export.router)
    app.include_router(hub_share.internal)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
