"""The Cloud app on its own: its own database (a copy of what runs in the clouds); the logins
stay in the hub, which lends short-lived credentials per call (`hub.py`)."""

import asyncio
import os
from collections import defaultdict
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI

from omnikrux.appkit import (
    AppIdentity,
    HubClient,
    RemoteAudit,
    heartbeat,
    mount_ui,
    own_url,
    secure_app,
)
from omnikrux.cloud import aws
from omnikrux.cloud.http import CloudHttp
from omnikrux.config import Settings, load_settings
from omnikrux.db import INFRA_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.infra import (
    access,
    agents,
    approvals,
    assistant_plan,
    audit_events,
    debug,
    drift,
    grade,
    hub_share,
    identity,
    places,
    snapshots,
)
from omnikrux.infra.codify import Codify
from omnikrux.infra.cost import spend
from omnikrux.infra.engine import closed
from omnikrux.infra.engine.runs import Runs
from omnikrux.infra.hub import HubCloud
from omnikrux.infra.providers import (
    READERS,
    aws_debug,
    azure_debug,
    cloudflare_debug,
    gcp_debug,
    oci_debug,
)
from omnikrux.infra.routes import router
from omnikrux.infra.split_routes import Job
from omnikrux.infra.sync import Syncer
from omnikrux.infra.watch import Watcher
from omnikrux.security.secrets import SecretBox

INFRA_VERSION = "0.1.0"
PORT = 8086
NEEDS_HUB = "0.2.0"
PREFIXES = ["/api/infra"]
DEBUGGERS = {
    "aws": aws_debug,
    "azure": azure_debug,
    "cloudflare": cloudflare_debug,
    "gcp": gcp_debug,
    "oci": oci_debug,
}


def create_app(
    settings: Settings | None = None,
    *,
    port: int = PORT,
    readers: dict | None = None,
    debuggers: dict | None = None,
    aws_call: Callable = aws._call,
    sync_loop: bool = True,
) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    endpoints = settings.endpoints
    me = AppIdentity("infra", "Cloud", INFRA_VERSION, NEEDS_HUB, PREFIXES)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.db_url)
        await init_db(engine, (INFRA_CHAIN,))
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        state = app.state
        state.engine = engine
        state.sessionmaker = make_sessionmaker(engine)
        state.clock = lambda: datetime.now(UTC)
        state.hub_cloud = HubCloud(hub_client, lambda: state.clock())

        state.http = CloudHttp()
        state.endpoints = endpoints
        state.aws_call = aws_call
        state.readers = READERS if readers is None else readers
        state.debuggers = DEBUGGERS if debuggers is None else debuggers
        state.sleep = asyncio.sleep
        state.syncer = Syncer(state)
        state.splitter = Job()
        state.box = SecretBox.from_settings(settings)
        state.audit = RemoteAudit(hub_client, "infra")
        state.compliance_on = hub_client.compliance_on
        state.person_now = hub_client.person_now
        state.codegen = (
            None  # `omnikrux.infra.codegen`, imported on first use; tests set a stand-in
        )
        cache = Path(os.environ.get("OMNIKRUX_TOFU_CACHE") or settings.data_dir / "providers")
        cache.mkdir(parents=True, exist_ok=True)
        closed.lockable()  # says once at start when runs can't be closed in
        state.runs = Runs(state, os.environ.get("OMNIKRUX_TOFU") or "tofu", cache)
        await state.runs.recover()
        state.codify = Codify(state)
        await state.codify.recover()
        state.snapshots_lock = asyncio.Lock()
        state.agents_lock, state.agent_tasks = asyncio.Lock(), set()
        await agents.recover(state)
        state.price_locks = defaultdict(asyncio.Lock)  # one read of a price list at a time
        state.spend_tasks = {}  # account id -> its running read of billing data
        state.size_misses = {}  # resource id -> when its size could not be read
        state.git_locks, state.place_tasks, state.git_protocols = {}, set(), "https"
        await places.recover(state)
        state.sync_loop = sync_loop
        state.drift_asked, state.drift_round, state.drift_wake = False, False, asyncio.Event()
        loop = asyncio.create_task(state.syncer.loop()) if sync_loop else None
        cleaner = asyncio.create_task(snapshots.loop(state)) if sync_loop else None
        checker = asyncio.create_task(drift.loop(state)) if sync_loop else None
        state.watcher = Watcher(state)
        watcher = asyncio.create_task(state.watcher.loop()) if sync_loop else None
        puller = asyncio.create_task(places.loop(state)) if sync_loop else None
        spender = asyncio.create_task(spend.loop(state)) if sync_loop else None
        expiry = asyncio.create_task(approvals.loop(state)) if sync_loop else None
        agent_expiry = asyncio.create_task(agents.loop(state)) if sync_loop else None
        try:
            async with heartbeat(hub_client, me, own_url(settings, port), settings):
                yield
        finally:
            await state.codify.close()
            await state.runs.close()
            for task in [
                loop,
                cleaner,
                checker,
                watcher,
                puller,
                spender,
                expiry,
                agent_expiry,
                *state.agent_tasks,
                *state.spend_tasks.values(),
                *state.place_tasks,
                state.splitter.task,
                *state.syncer.running.values(),
            ]:
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            await state.http.close()
            await hub_client.close()
            await engine.dispose()

    app = FastAPI(title="OmniKrux Cloud", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    from omnikrux.infra import api_v1  # it builds on the UI routes, imported above

    app.include_router(api_v1.router)  # before the UI routes: none may shadow /v1
    app.include_router(router)
    app.include_router(assistant_plan.router)
    app.include_router(grade.internal)
    app.include_router(hub_share.internal)
    app.include_router(access.internal)
    app.include_router(identity.internal)
    app.include_router(agents.internal)
    app.include_router(audit_events.internal)
    app.include_router(debug.router)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
