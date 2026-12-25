"""The Assistant app on its own: its own database (providers, models, usage); the hub signs people
in, keeps the audit and hands out facts about OmniKrux (`omnikrux.appkit`). It never imports the
hub: the pack contract lives in `omnikrux.appkit_assistant` on the hub's side."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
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
from omnikrux.assistant import chatgpt, chats, drafts, files, loop, mcp
from omnikrux.assistant.egress import Egress
from omnikrux.assistant.packs import Hub
from omnikrux.assistant.router import fail
from omnikrux.assistant.router import router as assistant_router
from omnikrux.audit.store import AuditUnavailable, no_audit_message
from omnikrux.config import Settings, load_settings
from omnikrux.db import ASSISTANT_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.security.secrets import SecretBox

ASSISTANT_VERSION = "0.1.0"
PORT = 8089
NEEDS_HUB = "0.2.0"
PREFIXES = ["/api/assistant"]


async def no_audit(request: Request, exc: AuditUnavailable):
    """No audit, no change: any route that could not write its record answers 503."""
    refused = fail(503, "audit_unavailable", no_audit_message(exc))
    return await http_exception_handler(request, refused)


def create_app(
    settings: Settings | None = None, *, port: int = PORT, daily: bool = True
) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("assistant", "OmniKrux assistant", ASSISTANT_VERSION, NEEDS_HUB, PREFIXES)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.db_url)
        await init_db(engine, (ASSISTANT_CHAIN,))
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        state = app.state
        state.sessionmaker = make_sessionmaker(engine)
        state.hub = hub_client
        state.audit = RemoteAudit(hub_client, "assistant")
        state.clock = lambda: datetime.now(UTC)
        state.box = SecretBox.from_settings(settings)
        state.egress = Egress()
        state.wire = chatgpt.Wire()  # where OpenAI is; tests point it at a fake
        state.refreshing = {}  # one ChatGPT token refresh at a time per provider
        state.signins = chatgpt.SignIns()
        state.writing = asyncio.Lock()  # one change at a time: each checks, then writes
        state.assistant_hub = Hub(settings.hub_url, settings.join_key or "")
        try:
            async with heartbeat(hub_client, me, own_url(settings, port), settings):
                yield
        finally:
            await state.assistant_hub.close()
            await hub_client.close()
            await engine.dispose()

    app = FastAPI(title="OmniKrux assistant", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.add_exception_handler(AuditUnavailable, no_audit)
    app.include_router(assistant_router)
    app.include_router(loop.router)
    app.include_router(drafts.router)
    app.include_router(chats.router)
    app.include_router(files.router)
    app.include_router(drafts.internal)
    app.include_router(mcp.router)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
