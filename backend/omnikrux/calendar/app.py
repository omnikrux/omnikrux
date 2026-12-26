"""The Calendar app on its own: its own database; accounts, credentials, channels and audit
come from the hub (`omnikrux.appkit`). Provider events are kept in memory only (`events.py`)."""

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

import aiohttp
from fastapi import APIRouter, FastAPI, Request, Response
from sqlalchemy import select

from omnikrux.appkit import (
    AppIdentity,
    HubClient,
    RemoteAudit,
    heartbeat,
    mount_ui,
    own_url,
    secure_app,
)
from omnikrux.calendar import invites, links, notes, reminders
from omnikrux.calendar.accounts import HubAccounts
from omnikrux.calendar.events import EventsService
from omnikrux.calendar.evidence import internal as evidence_internal
from omnikrux.calendar.hub_share import internal as hub_share_internal
from omnikrux.calendar.key_dates import internal as key_dates_internal
from omnikrux.calendar.models import Note, Reminder
from omnikrux.calendar.providers import Endpoints, ProviderError
from omnikrux.calendar.providers.team import TEAM_ID
from omnikrux.calendar.reminders import Scheduler
from omnikrux.calendar.router import router as calendar_router
from omnikrux.calendar.windows import internal as windows_internal
from omnikrux.config import Settings, load_settings
from omnikrux.db import CALENDAR_CHAIN, init_db, make_engine, make_sessionmaker

CALENDAR_VERSION = "0.1.0"
PORT = 8085
NEEDS_HUB = "0.3.0"  # who is in the team, and the roles they stand for
PREFIXES = ["/api/calendar"]
NEEDS = ["calendar"]

HUB_RETRY_SECONDS = 10.0

internal = APIRouter(prefix="/internal")

log = logging.getLogger(__name__)


@internal.post("/accounts/{account_id}/forget", status_code=204)
async def forget(account_id: str, request: Request) -> Response:
    """The hub removed an account: drop what Calendar kept for it. Not audited (the hub audits
    the removal); each part that removed something says so in `calendar_dropped`."""
    await forget_account(request.app.state, account_id)
    return Response(status_code=204)


async def forget_account(state, account_id: str) -> None:
    state.accounts.forget(account_id)
    state.events.forget(account_id)
    await invites.forget(state, account_id)
    async with state.sessionmaker() as session:
        await notes.forget(session, account_id)
        await reminders.forget(session, account_id)
        await session.commit()


async def held_accounts(state) -> set[str]:
    """Every account Calendar keeps something for: event notes and reminders (keyed
    `<account>/<event>`) and the invite calendar."""
    async with state.sessionmaker() as session:
        held = {
            key.split("/", 1)[0]
            for table in (Note, Reminder)
            for key in await session.scalars(
                select(table.target_key).where(table.target_kind == "event")
            )
        }
        found = await invites.chosen(session)
    held |= {found["account_id"]} if found else set()
    return held - {TEAM_ID}  # the Team calendar is never removed


async def forget_removed(state, held: set[str]) -> None:
    """The hub asks once to forget a removed account; an app that was away then catches up
    here at start. Nothing is dropped until the hub answers."""
    while True:
        try:
            listed = {account["id"] for account in await state.accounts.list()}
            break
        except ProviderError:
            await asyncio.sleep(HUB_RETRY_SECONDS)
    if held and not listed:
        # shortcut: a hub on a fresh or restored volume lists nothing; keep everything rather
        # than drop it all. A hub list of removed account ids would cover partial restores.
        log.warning("The hub lists no accounts; keeping the data of %d held ones", len(held))
        return
    for account_id in held - listed:
        await forget_account(state, account_id)


def create_app(
    settings: Settings | None = None,
    *,
    port: int = PORT,
    endpoints: Endpoints = Endpoints(),  # noqa: B008 (frozen)
    scheduler: bool = True,
) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("calendar", "Calendar", CALENDAR_VERSION, NEEDS_HUB, PREFIXES, needs=NEEDS)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings.db_url)
        await init_db(engine, (CALENDAR_CHAIN,))
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        http = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        state = app.state
        state.engine = engine
        state.sessionmaker = make_sessionmaker(engine)
        state.hub = hub_client
        state.audit = RemoteAudit(hub_client, "calendar")
        state.clock = lambda: datetime.now(UTC)
        state.accounts = HubAccounts(hub_client, lambda: state.clock())
        state.http = http
        state.events = EventsService(
            state.accounts, http, endpoints, lambda: state.clock(), state.sessionmaker
        )
        state.scheduler = Scheduler(state)
        runner = asyncio.create_task(state.scheduler.run()) if scheduler else None
        held = await held_accounts(state)
        catch_up = None
        try:
            async with heartbeat(hub_client, me, own_url(settings, port), settings):
                catch_up = asyncio.create_task(forget_removed(state, held))
                yield
        finally:
            for task in (runner, catch_up):
                if task is not None:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
            await state.events.close()
            await http.close()
            await hub_client.close()
            await engine.dispose()

    app = FastAPI(title="OmniKrux Calendar", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.include_router(internal)
    app.include_router(evidence_internal)
    app.include_router(hub_share_internal)
    app.include_router(key_dates_internal)
    app.include_router(windows_internal)
    app.include_router(invites.internal)
    app.include_router(links.internal)
    app.include_router(calendar_router)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
