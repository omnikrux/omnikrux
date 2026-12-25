"""The Email app on its own: its own database; accounts, tokens, audit and notices come from
the hub (`omnikrux.appkit`)."""

import asyncio
import logging
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, Response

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
from omnikrux.email import cache
from omnikrux.email.accounts import AccountProblem
from omnikrux.email.hub_share import internal as hub_share_internal
from omnikrux.email.providers import DEFAULT_ENDPOINTS, Endpoints, ProviderError
from omnikrux.email.router import router as email_router

EMAIL_VERSION = "0.1.0"
PORT = 8084
NEEDS_HUB = "0.2.0"
PREFIXES = ["/api/email"]
NEEDS = ["mail.read", "mail.send", "calendar"]

HUB_RETRY_SECONDS = 10.0

internal = APIRouter(prefix="/internal")

log = logging.getLogger(__name__)


def utcnow() -> datetime:
    return datetime.now(UTC)


@internal.post("/accounts/{account_id}/forget", status_code=204)
async def forget(account_id: str, request: Request) -> Response:
    await forget_account(request.app.state, account_id)
    return Response(status_code=204)


async def forget_account(state, account_id: str) -> None:
    state.accounts.drop(account_id)
    for part in state.forgetters:
        await part(account_id)


async def forget_removed(state, held: set[str]) -> None:
    """The hub asks once to forget a removed account; an app that was away then catches up
    here at start. Nothing is dropped until the hub answers."""
    while True:
        try:
            listed = {account["id"] for account in await state.accounts.list()}
            break
        except AccountProblem:
            await asyncio.sleep(HUB_RETRY_SECONDS)
    if held and not listed:
        # shortcut: a hub on a fresh or restored volume lists nothing; keep everything rather
        # than drop it all. A hub list of removed account ids would cover partial restores.
        log.warning("The hub lists no accounts; keeping the data of %d held ones", len(held))
        return
    for account_id in held - listed:
        await forget_account(state, account_id)


def failure(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"detail": {"code": code, "message": message}}, status_code=status)


async def provider_failed(request: Request, error: ProviderError) -> JSONResponse:
    code = {"unreachable": "provider_unreachable", "throttled": "provider_throttled"}
    status = {"not_found": 404, "throttled": 503}.get(error.code, 502)
    return failure(status, code.get(error.code, error.code), error.message)


async def account_failed(request: Request, error: AccountProblem) -> JSONResponse:
    status = {"sign_in_expired": 409, "need_not_granted": 403, "account_not_found": 404}
    return failure(status.get(error.code, 502), error.code, error.message)


def create_app(
    settings: Settings | None = None,
    *,
    port: int = PORT,
    endpoints: Endpoints = DEFAULT_ENDPOINTS,
    now: Callable[[], datetime] = utcnow,
) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("email", "Email", EMAIL_VERSION, NEEDS_HUB, PREFIXES, needs=NEEDS)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        from omnikrux.email.accounts import HubAccounts
        from omnikrux.email.jobs import Jobs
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
        app.state.background = set()
        app.state.jobs = Jobs(app.state)

        async def forget_jobs(account_id: str) -> None:
            count = await app.state.jobs.forget(account_id)
            if count:
                plural = "s" if count != 1 else ""
                task = asyncio.create_task(
                    app.state.accounts.notify(
                        f"Removed with the account: {count} scheduled mail{plural}", link=None
                    )
                )
                app.state.background.add(task)
                task.add_done_callback(app.state.background.discard)

        # the jobs are counted before the sync forgets (and deletes) them
        app.state.forgetters = [forget_jobs, app.state.sync.forget]
        async with app.state.sessionmaker() as session:
            held = await cache.account_ids(session)
        try:
            async with heartbeat(hub_client, me, own_url(settings, port), settings):
                await app.state.sync.start()
                await app.state.jobs.start()
                catch_up = asyncio.create_task(forget_removed(app.state, held))
                app.state.background.add(catch_up)
                catch_up.add_done_callback(app.state.background.discard)
                yield
        finally:
            await app.state.jobs.close()
            await app.state.sync.close()
            for task in list(app.state.background):
                task.cancel()
            await asyncio.gather(*app.state.background, return_exceptions=True)
            await hub_client.close()
            await engine.dispose()

    app = FastAPI(title="OmniKrux Email", lifespan=lifespan)
    app.state.settings = settings
    app.add_exception_handler(ProviderError, provider_failed)
    app.add_exception_handler(AccountProblem, account_failed)
    secure_app(app, settings)
    app.include_router(internal)
    app.include_router(email_router)
    app.include_router(hub_share_internal)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
