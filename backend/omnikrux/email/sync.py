"""Keeps the header cache fresh: one pass per account every minute, IDLE on the open folder.

One account never waits for another: each pass is its own task with its own time limit."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import aiohttp
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from omnikrux.email import cache
from omnikrux.email.accounts import AccountProblem, HubAccounts
from omnikrux.email.models import FolderRow, HeaderRow, SyncRow, utc
from omnikrux.email.providers import Endpoints, Folder, ProviderError, provider_for

PASS_LIMIT = 120.0
PAGES = 20
SYNCED_ROLES = ("inbox", "drafts", "snoozed")
NOT_GRANTED = "Sign in again in Settings to let Email read mail from this account."
PROVIDER_DOWN = "The mail server could not be reached."


class Forgotten(Exception):
    """The account was removed while a pass was running."""


@dataclass
class AccountStatus:
    phase: str = "waiting"  # waiting | syncing | done
    updated_at: datetime | None = None
    stale: bool = False
    problem: dict | None = None


@dataclass
class _Track:
    since: datetime
    updated_at: datetime | None = None
    problem: dict | None = None
    phase: str = "waiting"
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def problem_of(error: Exception) -> dict:
    if isinstance(error, AccountProblem):
        return {"code": error.code, "message": error.message}
    assert isinstance(error, ProviderError)
    code = {"unreachable": "provider_unreachable", "auth_failed": "auth_failed"}.get(
        error.code, "provider_unreachable"
    )
    return {"code": code, "message": error.message}


class Sync:
    def __init__(
        self,
        sessionmaker: async_sessionmaker,
        accounts: HubAccounts,
        endpoints: Endpoints,
        *,
        now: Callable[[], datetime],
        interval: float = 60.0,
        stale_after: float = 180.0,
    ) -> None:
        self.sessions, self.accounts, self.endpoints = sessionmaker, accounts, endpoints
        self.now, self.interval, self.stale_after = now, interval, stale_after
        self._http: aiohttp.ClientSession | None = None
        self._tracks: dict[str, _Track] = {}
        self._generation: dict[str, int] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._idle: dict[str, asyncio.Task] = {}
        self._open: dict[str, str] = {}
        self._background: set[asyncio.Task] = set()
        self._loop: asyncio.Task | None = None

    async def start(self) -> None:
        self._http = aiohttp.ClientSession()
        async with self.sessions() as session:
            rows = await session.execute(
                select(SyncRow.account_id, func.max(SyncRow.last_ok_at)).group_by(
                    SyncRow.account_id
                )
            )
            for account_id, last_ok in rows:
                self._track(account_id).updated_at = utc(last_ok)
        self._loop = asyncio.create_task(self._run())

    async def close(self) -> None:
        tasks = [self._loop, *self._idle.values(), *self._tasks.values(), *self._background]
        for task in tasks:
            if task:
                task.cancel()
        await asyncio.gather(*[t for t in tasks if t], return_exceptions=True)
        if self._http:
            await self._http.close()

    def _track(self, account_id: str) -> _Track:
        if account_id not in self._tracks:
            self._tracks[account_id] = _Track(since=self.now())
        return self._tracks[account_id]

    def status(self, account_id: str) -> AccountStatus:
        track = self._track(account_id)
        waited = (self.now() - (track.updated_at or track.since)).total_seconds()
        return AccountStatus(
            track.phase, track.updated_at, waited > self.stale_after, track.problem
        )

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        return task

    async def _run(self) -> None:
        while True:
            await self._tick()
            await asyncio.sleep(self.interval)

    async def _tick(self) -> None:
        try:
            accounts = await self.accounts.list()
        except AccountProblem as error:
            for track in self._tracks.values():
                track.problem = problem_of(error)
            return
        for account in accounts:
            track = self._track(account["id"])
            if "mail.read" in account["missing"] or "mail.read" not in account["needs"]:
                track.problem = {"code": "need_not_granted", "message": NOT_GRANTED}
            elif not track.lock.locked():
                self._spawn(self.sync_account(account["id"]))

    def refresh(self, account_id: str) -> None:
        if not self._track(account_id).lock.locked():
            self._spawn(self.sync_account(account_id))

    async def sync_account(self, account_id: str) -> None:
        track = self._track(account_id)
        generation = self._generation.get(account_id, 0)
        async with track.lock:
            self._tasks[account_id] = asyncio.current_task()
            track.phase = "syncing"
            try:
                await asyncio.wait_for(self._pass(account_id, generation), PASS_LIMIT)
                track.updated_at, track.problem = self.now(), None
            except Forgotten:
                return
            except asyncio.CancelledError:
                if self._generation.get(account_id, 0) == generation:
                    raise
                return
            except TimeoutError:
                track.problem = {"code": "provider_unreachable", "message": PROVIDER_DOWN}
            except (AccountProblem, ProviderError) as error:
                track.problem = problem_of(error)
            finally:
                self._tasks.pop(account_id, None)
                if self._generation.get(account_id, 0) == generation:
                    track.phase = "done"

    def _alive(self, account_id: str, generation: int) -> None:
        if self._generation.get(account_id, 0) != generation:
            raise Forgotten

    async def _pass(self, account_id: str, generation: int) -> None:
        self._alive(account_id, generation)
        for attempt in (1, 2):
            creds = await self.accounts.creds(account_id, "mail.read")
            provider = provider_for(creds, self.endpoints, self._http)
            try:
                folders = await provider.folders()
                self._alive(account_id, generation)
                async with self.sessions() as session, session.begin():
                    await cache.write_folders(session, account_id, folders)
                wanted = [f for f in folders if f.role in SYNCED_ROLES]
                wanted += [f for f in folders if f.folder_id == self._open.get(account_id)]
                for folder in {f.folder_id: f for f in wanted}.values():
                    await self._folder(provider, account_id, folder, generation)
                return
            except ProviderError as error:
                if error.code == "auth_failed" and creds["kind"] == "oauth" and attempt == 1:
                    self.accounts.reject(account_id)  # a fresh token, once
                    continue
                raise
            finally:
                await provider.close()

    async def _folder(self, provider, account_id: str, folder: Folder, generation: int) -> None:
        async with self.sessions() as session:
            row = await session.get(SyncRow, (account_id, folder.folder_id))
            cursor = row.cursor if row else None
            rows = await session.scalars(
                select(HeaderRow).where(
                    HeaderRow.account_id == account_id, HeaderRow.folder_id == folder.folder_id
                )
            )
            known = {h.message_id: (h.unread, h.flagged) for h in rows}
        for _ in range(PAGES):
            changes = await provider.changes(folder, cursor, known)
            self._alive(account_id, generation)
            async with self.sessions() as session, session.begin():
                await cache.apply(session, account_id, folder.folder_id, changes, self.now())
            cursor = changes.cursor
            if changes.reset:
                known = {}
            if not changes.more:
                break

    async def use(self, account_id: str, work, need="mail.read"):
        """Run `work(provider)` with a provider for the account; one retry with a fresh token
        when an OAuth token is refused."""
        for attempt in (1, 2):
            creds = await self.accounts.creds(account_id, need)
            calendar_token = None
            if need == "calendar" and creds.get("provider") == "google":
                # Google lends a separate token per service: mail for the adapter, this for events
                calendar_token = creds["access_token"]
                creds = await self.accounts.creds(account_id, "mail.read")
            provider = provider_for(
                creds, self.endpoints, self._http, calendar_token=calendar_token
            )
            try:
                return await work(provider)
            except ProviderError as error:
                if error.code == "auth_failed" and creds["kind"] == "oauth" and attempt == 1:
                    self.accounts.reject(account_id)
                    continue
                raise
            finally:
                await provider.close()

    async def older(self, account_id: str, folder: Folder, before: datetime) -> int:
        creds = await self.accounts.creds(account_id, "mail.read")
        provider = provider_for(creds, self.endpoints, self._http)
        try:
            headers = await provider.older(folder, before, 50)
        finally:
            await provider.close()
        async with self.sessions() as session, session.begin():
            await cache.put_headers(session, account_id, folder.folder_id, headers)
        return len(headers)

    def open_folder(self, account_id: str, folder_id: str) -> None:
        if self._open.get(account_id) == folder_id and account_id in self._idle:
            return
        self._open[account_id] = folder_id
        if (old := self._idle.pop(account_id, None)) is not None:
            old.cancel()
        self._idle[account_id] = self._spawn(self._watch(account_id, folder_id))
        self.refresh(account_id)

    async def _watch(self, account_id: str, folder_id: str) -> None:
        # shortcut: a dropped IDLE is not retried until the folder is opened again; the
        # minute poll still runs. Upgrade when users report slow mail on flaky servers.
        try:
            creds = await self.accounts.creds(account_id, "mail.read")
            if creds.get("provider") != "imap":
                return
            async with self.sessions() as session:
                row = await session.get(FolderRow, (account_id, folder_id))
            if row is None:
                return
            provider = provider_for(creds, self.endpoints, self._http)
            try:
                folder = Folder(row.folder_id, row.name, row.role, row.parent)
                async for _ in provider.idle(folder):
                    self.refresh(account_id)
            finally:
                await provider.close()
        except (AccountProblem, ProviderError):
            return

    async def forget(self, account_id: str) -> None:
        self._generation[account_id] = self._generation.get(account_id, 0) + 1
        self._open.pop(account_id, None)
        for task in (self._tasks.get(account_id), self._idle.pop(account_id, None)):
            if task and task is not asyncio.current_task():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        async with self.sessions() as session, session.begin():
            await cache.forget(session, account_id)
        self._tracks.pop(account_id, None)
