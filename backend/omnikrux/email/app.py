"""The Email app on its own: its own database; accounts, tokens, audit and notices come from
the hub (`omnikrux.appkit`)."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import Response

from omnikrux.appkit import (
    AppIdentity,
    HubClient,
    RemoteAudit,
    heartbeat,
    mount_ui,
    own_url,
    secure_app,
)
from omnikrux.config import Settings, load_settings
from omnikrux.db import EMAIL_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.email.providers import DEFAULT_ENDPOINTS, Endpoints
from omnikrux.email.router import router as email_router

EMAIL_VERSION = "0.1.0"
PORT = 8084
NEEDS_HUB = "0.2.0"
PREFIXES = ["/api/email"]
NEEDS = ["mail.read", "mail.send", "calendar"]

internal = APIRouter(prefix="/internal")


def utcnow() -> datetime:
    return datetime.now(UTC)


@internal.post("/accounts/{account_id}/forget", status_code=204)
async def forget(account_id: str, request: Request) -> Response:
    state = request.app.state
    state.accounts.drop(account_id)
    for part in state.forgetters:
        await part(account_id)
    return Response(status_code=204)


def create_app(
    settings: Settings | None = None,
    *,
    port: int = PORT,
    endpoints: Endpoints = DEFAULT_ENDPOINTS,
    now: Callable[[], datetime] = utcnow,
) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("email", "Email", EMAIL_VERSION, NEEDS_HUB, PREFIXES)
    # shortcut: AppIdentity has no `needs` field until X8 lands; then pass needs=NEEDS above.

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        from omnikrux.email.accounts import HubAccounts
        from omnikrux.email.sync import Sync

        engine = make_engine(settings.db_url)
        await init_db(engine, (EMAIL_CHAIN,))
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        app.state.engine = engine
        app.state.sessionmaker = make_sessionmaker(engine)
        app.state.hub = hub_client
        app.state.audit = RemoteAudit(hub_client, "email")
        app.state.accounts = HubAccounts(hub_client, now=now)
        app.state.endpoints = endpoints
        app.state.now = now
        app.state.sync = Sync(app.state.sessionmaker, app.state.accounts, endpoints, now=now)
        app.state.forgetters = [app.state.sync.forget]
        app.state.background = set()
        try:
            async with heartbeat(hub_client, me, own_url(settings, port)):
                await app.state.sync.start()
                yield
        finally:
            await app.state.sync.close()
            for task in list(app.state.background):
                task.cancel()
            await asyncio.gather(*app.state.background, return_exceptions=True)
            await hub_client.close()
            await engine.dispose()

    app = FastAPI(title="OmniKrux Email", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.include_router(internal)
    app.include_router(email_router)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
