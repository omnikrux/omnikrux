"""The Compliance app on its own: the hub signs people in, keeps the audit and hands out
facts about OmniKrux (`omnikrux.appkit`)."""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from omnikrux.appkit import AppIdentity, HubClient, heartbeat, mount_ui, own_url, secure_app
from omnikrux.compliance.router import router as compliance_router
from omnikrux.config import Settings, load_settings

COMPLIANCE_VERSION = "0.1.0"
PORT = 8087
NEEDS_HUB = "0.2.0"
PREFIXES = ["/api/compliance"]


def create_app(settings: Settings | None = None, *, port: int = PORT) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("compliance", "Compliance", COMPLIANCE_VERSION, NEEDS_HUB, PREFIXES)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        app.state.hub = hub_client
        try:
            async with heartbeat(hub_client, me, own_url(settings, port)):
                yield
        finally:
            await hub_client.close()

    app = FastAPI(title="OmniKrux Compliance", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.include_router(compliance_router)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
