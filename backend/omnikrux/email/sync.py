"""Keeps the header cache fresh: one pass per account every minute, and IDLE on the open folder
(the inbox unless another is open) for every IMAP account, so new mail shows within seconds.

One account never waits for another: each pass is its own task with its own time limit."""

import asyncio
import json
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime

import aiohttp
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from omnikrux.email import cache, invites
from omnikrux.email.accounts import AccountProblem, HubAccounts
from omnikrux.email.mail import update_cache
from omnikrux.email.models import FolderRow, HeaderRow, SyncRow, utc
from omnikrux.email.providers import (
    Endpoints,
    Folder,
    Header,
    ProviderError,
    Query,
    provider_for,
)
from omnikrux.email.providers.imap import LoginGate, header_from, server_name

PASS_LIMIT = 120.0
PAGES = 20
BODIES_MAX = 64 * 2**20  # bytes of whole messages kept in memory, all accounts together
BODY_MAX = 5 * 2**20  # a bigger message is not kept
PREFETCH = 20  # newest inbox messages read ahead after each pass
SYNCED_ROLES = ("inbox", "drafts", "snoozed", "sent")
NOT_GRANTED = "Sign in again in Settings to let Email read mail from this account."
PROVIDER_DOWN = "The mail server could not be reached."
# A dropped connection is retried at once, then after these waits; the problem shows only when
# no pass has worked for GRACE seconds, so a short network drop never reaches the screen.
BACKOFF = (0.0, 2.0, 5.0, 15.0, 30.0, 60.0)
GRACE = 120.0
PASSING = ("provider_unreachable", "hub_unreachable")
# a watch whose connection never lasts (a folder the server keeps refusing) slows down further
WATCH_BACKOFF = (*BACKOFF, 120.0, 300.0)
HOLD = 20.0  # a folder asked for within this many seconds keeps the watch from the unified inbox
POLL = 15.0  # the watch waits this long for folders or a refused login before trying again
STEADY = 60.0  # an IDLE connection that lasted this long starts its retries from the first wait
FLAGGED_EVERY = 60.0  # an open Flagged view searches the server at most this often
FLAGGED_MAX = 500
PENDING = "omnikrux-sent:"  # a sent mail shown until the provider's own Sent copy is synced
log = logging.getLogger(__name__)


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
    failing_since: datetime | None = None
    fails: int = 0
    again: bool = False  # a refresh came while a pass ran: run one more after it
    retry: asyncio.Task | None = None


def problem_of(error: Exception) -> dict:
    if isinstance(error, AccountProblem):
        return {"code": error.code, "message": error.message}
    assert isinstance(error, ProviderError)
    code = {
        "unreachable": "provider_unreachable",
        "auth_failed": "auth_failed",
        "throttled": "provider_throttled",
    }.get(error.code, "provider_unreachable")
    return {"code": code, "message": error.message}


def _key(creds: dict) -> str:
    """What a kept connection was opened with; any change means a new connection."""
    return json.dumps([creds.get("username"), creds.get("password"), creds.get("imap")])


class Bodies:
    """Whole messages by (account, message id), newest use kept, up to BODIES_MAX bytes. Only
    for IMAP, where a message id (folder and UID) always names the same bytes."""

    def __init__(self, limit: int = BODIES_MAX) -> None:
        self._items: OrderedDict[tuple[str, str], bytes] = OrderedDict()
        self._size, self._limit = 0, limit

    def get(self, key: tuple[str, str]) -> bytes | None:
        if (data := self._items.get(key)) is not None:
            self._items.move_to_end(key)
        return data

    def put(self, key: tuple[str, str], data: bytes) -> None:
        if len(data) > BODY_MAX or key in self._items:
            return
        self._items[key] = data
        self._size += len(data)
        while self._size > self._limit:
            self._size -= len(self._items.popitem(last=False)[1])

    def forget(self, account_id: str) -> None:
        for key in [k for k in self._items if k[0] == account_id]:
            self._size -= len(self._items.pop(key))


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
        self._open: dict[str, str | None] = {}  # None: the inbox
        self._inbox: dict[str, str] = {}  # each account's inbox folder id, once known
        self._asked: dict[str, float] = {}  # when a folder view last asked for its watch
        self._kind: dict[str, str | None] = {}  # each account's provider ("imap", "google", ...)
        self._polled: dict[str, float] = {}  # when a folder view last started a pass (no IDLE)
        # local changes per (account, message): how many run now, and when the last one ended
        self._busy: dict[tuple[str, str], int] = {}
        self._ended: dict[tuple[str, str], float] = {}
        self._background: set[asyncio.Task] = set()
        self._folder_locks: dict[tuple[str, str], asyncio.Lock] = {}  # one sync per folder at once
        self._opening: dict[tuple[str, str], asyncio.Task] = {}  # folder syncs a click started
        self._flagged: dict[str, asyncio.Task] = {}  # each account's last flagged search
        self._flagged_at: dict[str, float] = {}
        self._loop: asyncio.Task | None = None
        # IMAP accounts keep one signed-in connection per lane ("user" for what a person
        # clicks, "sync" for passes), plus the IDLE one: at most three per account
        self._pool: dict[tuple[str, str], tuple[str, object]] = {}
        self._gates: dict[str, tuple[str, LoginGate]] = {}
        self.bodies = Bodies()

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
        async with self.sessions() as session, session.begin():
            # their bodies were only in memory
            await session.execute(delete(HeaderRow).where(HeaderRow.message_id.like(f"{PENDING}%")))
        self._loop = asyncio.create_task(self._run())

    async def close(self) -> None:
        tasks = [self._loop, *self._idle.values(), *self._tasks.values(), *self._background]
        for task in tasks:
            if task:
                task.cancel()
        await asyncio.gather(*[t for t in tasks if t], return_exceptions=True)
        await self._drop_pool(None)
        if self._http:
            await self._http.close()

    async def _drop_pool(self, account_id: str | None) -> None:
        held = [k for k in self._pool if account_id is None or k[0] == account_id]
        for key in held:
            _, provider = self._pool.pop(key)
            await provider.close()

    def _gate(self, account_id: str, key: str, host: str) -> LoginGate:
        held = self._gates.get(account_id)
        if held is None or held[0] != key:
            # a password that already synced here is trusted; a new one is not
            trusted = held is None and self._track(account_id).updated_at is not None
            held = (key, LoginGate(server_name(host), trusted=trusted))
            self._gates[account_id] = held
        return held[1]

    def _provider(
        self, account_id: str, lane: str, creds: dict, generation: int, **extra
    ) -> tuple[object, bool]:
        """The provider for one call and whether the caller closes it after: IMAP connections
        are kept per lane while the credentials stay the same, other providers are per call."""
        if creds.get("provider") != "imap" or self._generation.get(account_id, 0) != generation:
            # not IMAP, or the account was removed while its credentials were fetched
            return provider_for(creds, self.endpoints, self._http, **extra), True
        key = _key(creds)
        held = self._pool.get((account_id, lane))
        if held and held[0] == key:
            return held[1], False
        if held:  # new password or server: every kept connection and cached body is stale
            self.bodies.forget(account_id)
            for old in [k for k, (k2, _) in self._pool.items() if k[0] == account_id and k2 != key]:
                self._spawn(self._pool.pop(old)[1].close())
        provider = provider_for(creds, self.endpoints, self._http)
        provider.gate = self._gate(account_id, key, creds["imap"]["host"])
        self._pool[(account_id, lane)] = (key, provider)
        return provider, False

    def _track(self, account_id: str) -> _Track:
        if account_id not in self._tracks:
            self._tracks[account_id] = _Track(since=self.now())
        return self._tracks[account_id]

    def status(self, account_id: str) -> AccountStatus:
        track = self._track(account_id)
        waited = (self.now() - (track.updated_at or track.since)).total_seconds()
        problem = track.problem
        if (
            problem
            and problem["code"] in PASSING
            and track.failing_since
            and (self.now() - track.failing_since).total_seconds() < GRACE
        ):
            problem = None  # still retrying
        held = self._gates.get(account_id)
        if problem and problem["code"] == "provider_throttled" and held:
            problem = {**problem, "message": held[1].message()}  # the wait counts down
        return AccountStatus(track.phase, track.updated_at, waited > self.stale_after, problem)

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
                track.failing_since = track.failing_since or self.now()  # shown only after GRACE
            return
        for account in accounts:
            track = self._track(account["id"])
            if "mail.read" in account["missing"] or "mail.read" not in account["needs"]:
                track.problem = {"code": "need_not_granted", "message": NOT_GRANTED}
            else:
                if not track.lock.locked() and (track.retry is None or track.retry.done()):
                    self._spawn(self.sync_account(account["id"]))  # a planned retry is the pass
                self._kind[account["id"]] = account["provider"]
                # only IMAP has IDLE: the others sync on the minute tick and on folder polls
                watch = self._idle.get(account["id"])
                if account["provider"] == "imap" and (watch is None or watch.done()):
                    self._idle[account["id"]] = self._spawn(self._watch(account["id"]))

    def refresh(self, account_id: str) -> None:
        track = self._track(account_id)
        if track.lock.locked():
            track.again = True  # what changed may have been read already: one more pass
        else:
            self._spawn(self.sync_account(account_id))

    async def sync_account(self, account_id: str) -> None:
        track = self._track(account_id)
        generation = self._generation.get(account_id, 0)
        async with track.lock:
            self._tasks[account_id] = asyncio.current_task()
            track.phase = "syncing"
            try:
                track.again = True
                while track.again:
                    track.again = False
                    await asyncio.wait_for(self._pass(account_id, generation), PASS_LIMIT)
                    track.updated_at, track.problem = self.now(), None
                    track.failing_since, track.fails = None, 0
            except Forgotten:
                return
            except asyncio.CancelledError:
                if self._generation.get(account_id, 0) == generation:
                    raise
                return
            except (TimeoutError, AccountProblem, ProviderError) as error:
                self._failed(account_id, track, error)
            except Exception as error:  # noqa: BLE001 (a bad body or a line too long: show it)
                log.warning("Email sync broke: %s", type(error).__name__)  # never the text
                self._failed(account_id, track, ProviderError("unreachable"))
            finally:
                self._tasks.pop(account_id, None)
                if self._generation.get(account_id, 0) == generation:
                    track.phase = "done"

    def _failed(self, account_id: str, track: _Track, error: Exception) -> None:
        if isinstance(error, TimeoutError):
            track.problem = {"code": "provider_unreachable", "message": PROVIDER_DOWN}
        else:
            track.problem = problem_of(error)
        log.info("Email sync failed: %s", track.problem["code"])  # the code only, never mail
        if track.failing_since is None:
            track.failing_since = self.now()
        delay = None
        if isinstance(error, ProviderError) and error.code == "throttled":
            held = self._gates.get(account_id)
            delay = (held[1].wait() if held else 0) + 1
        elif track.problem["code"] in PASSING:
            delay = BACKOFF[min(track.fails, len(BACKOFF) - 1)]
        if delay is not None and (track.retry is None or track.retry.done()):
            track.retry = self._spawn(self._retry(account_id, delay))
        track.fails += 1

    async def _retry(self, account_id: str, delay: float) -> None:
        """Syncs again after `delay`, not at the next minute tick."""
        await asyncio.sleep(delay)
        if account_id in self._tracks:
            self.refresh(account_id)

    def _alive(self, account_id: str, generation: int) -> None:
        if self._generation.get(account_id, 0) != generation:
            raise Forgotten

    async def _pass(self, account_id: str, generation: int) -> None:
        self._alive(account_id, generation)
        for attempt in (1, 2):
            creds = await self.accounts.creds(account_id, "mail.read")
            self._kind[account_id] = creds.get("provider")
            provider, owned = self._provider(account_id, "sync", creds, generation)
            try:
                folders = await provider.folders()
                self._alive(account_id, generation)
                async with self.sessions() as session, session.begin():
                    await cache.write_folders(session, account_id, folders)
                wanted = [f for f in folders if f.role in SYNCED_ROLES]
                wanted += [f for f in folders if f.folder_id == self._open.get(account_id)]
                for folder in {f.folder_id: f for f in wanted}.values():
                    await self._folder(provider, account_id, folder, generation)
                if not owned:
                    await self._prefetch(provider, account_id, folders)
                    await self._invite_facts(provider, account_id, creds["address"])
                return
            except ProviderError as error:
                if error.code == "auth_failed" and creds["kind"] == "oauth" and attempt == 1:
                    self.accounts.reject(account_id)  # a fresh token, once
                    continue
                raise
            finally:
                if owned:
                    await provider.close()

    async def _invite_facts(self, provider, account_id: str, own_addr: str) -> None:
        try:
            await invites.read_missing_facts(
                self.sessions, self.now(), provider, account_id, own_addr
            )
        except ProviderError as error:  # this account's round ends; the next pass tries again
            log.info("Invitation facts skipped: %s", error.code)
        except Exception as error:  # noqa: BLE001 the facts only help Today: a sync pass finishes without them
            log.warning("Invitation facts not stored: %s", type(error).__name__)

    async def _prefetch(self, provider, account_id: str, folders: list[Folder]) -> None:
        """Reads the newest inbox mails ahead, so opening one needs no round trip to the server."""
        inbox = next((f for f in folders if f.role == "inbox"), None)
        if inbox is None:
            return
        async with self.sessions() as session:
            ids = await session.scalars(
                select(HeaderRow.message_id)
                .where(
                    HeaderRow.account_id == account_id,
                    HeaderRow.folder_id == inbox.folder_id,
                    HeaderRow.has_attachment.is_(False),
                )
                .order_by(HeaderRow.sent_at.desc())
                .limit(PREFETCH)
            )
            wanted = [m for m in ids if self.bodies.get((account_id, m)) is None]
        for message_id in wanted:
            try:
                self.bodies.put((account_id, message_id), await provider.raw(message_id))
            except ProviderError as error:
                # only an optimisation: the headers are written, so a message that can't be read
                # now is skipped (opening it will say why); a lost connection ends the read-ahead
                log.info("Email prefetch skipped: %s", error.code)
                if error.code in ("unreachable", "throttled", "auth_failed"):
                    return

    async def _folder(self, provider, account_id: str, folder: Folder, generation: int) -> None:
        lock = self._folder_locks.setdefault((account_id, folder.folder_id), asyncio.Lock())
        if lock.locked() and asyncio.current_task() is self._opening.get(
            (account_id, folder.folder_id)
        ):
            async with lock:  # a pass is reading this folder: what it writes is as new as a click
                return
        async with lock:
            async with self.sessions() as session:
                row = await session.get(SyncRow, (account_id, folder.folder_id))
                cursor = row.cursor if row else None
                rows = await session.execute(  # three columns, not whole rows: a folder can be huge
                    select(HeaderRow.message_id, HeaderRow.unread, HeaderRow.flagged).where(
                        HeaderRow.account_id == account_id, HeaderRow.folder_id == folder.folder_id
                    )
                )
                known = {m: (u, f) for m, u, f in rows}
            for _ in range(PAGES):
                started = time.monotonic()
                changes = await provider.changes(folder, cursor, known)
                self._alive(account_id, generation)
                keep = self._changed_since(account_id, started)
                async with self.sessions() as session, session.begin():
                    await cache.apply(
                        session, account_id, folder.folder_id, changes, self.now(), keep
                    )
                    if folder.role == "sent":
                        await cache.settle_sent(
                            session, account_id, folder.folder_id, PENDING, self.now()
                        )
                cursor = changes.cursor
                if changes.reset:
                    self.bodies.forget(account_id)  # UIDs now name other messages
                    known = {}
                if not changes.more:
                    break

    async def use(self, account_id: str, work, need="mail.read", lane="user"):
        """Run `work(provider)` with a provider for the account; one retry with a fresh token
        when an OAuth token is refused."""
        generation = self._generation.get(account_id, 0)
        for attempt in (1, 2):
            creds = await self.accounts.creds(account_id, need)
            calendar_token = None
            if need == "calendar" and creds.get("provider") == "google":
                # Google lends a separate token per service: mail for the adapter, this for events
                calendar_token = creds["access_token"]
                creds = await self.accounts.creds(account_id, "mail.read")
            provider, owned = self._provider(
                account_id, lane, creds, generation, calendar_token=calendar_token
            )
            try:
                return await work(provider)
            except ProviderError as error:
                if error.code == "auth_failed" and creds["kind"] == "oauth" and attempt == 1:
                    self.accounts.reject(account_id)
                    continue
                raise
            finally:
                if owned:
                    await provider.close()

    async def raw(self, account_id: str, message_id: str) -> bytes:
        """A whole message, from memory when it was read before."""
        if (data := self.bodies.get((account_id, message_id))) is not None:
            return data

        async def fetch(provider):
            return await provider.raw(message_id), provider in self._held(account_id)

        data, keep = await self.use(account_id, fetch)
        if keep:
            self.bodies.put((account_id, message_id), data)
        return data

    def _held(self, account_id: str) -> list:
        return [p for (a, _), (_, p) in self._pool.items() if a == account_id]

    @contextmanager
    def local(self, account_id: str, message_ids: list[str]):
        """Marks a change made here (read, flag) while it runs and just after: a pass that read
        the server before the change landed keeps the cached state instead of undoing it."""
        keys = [(account_id, m) for m in message_ids]
        for key in keys:
            self._busy[key] = self._busy.get(key, 0) + 1
        try:
            yield
        finally:
            now = time.monotonic()
            for key in keys:
                self._busy[key] -= 1
                if not self._busy[key]:
                    del self._busy[key]
                self._ended[key] = now
            for key in [k for k, t in self._ended.items() if now - t > PASS_LIMIT]:
                del self._ended[key]

    def _changed_since(self, account_id: str, started: float) -> set[str]:
        busy = {m for a, m in self._busy if a == account_id}
        return busy | {m for (a, m), t in self._ended.items() if a == account_id and t >= started}

    def mark_read(self, account_id: str, message_ids: list[str]) -> None:
        """Marks read on the server in the background; the cache says read at once and goes back
        to unread when the server refuses."""

        guard = self.local(account_id, message_ids)
        guard.__enter__()  # before anything can wait, so no pass slips in between

        async def run() -> None:
            try:
                await self.use(account_id, lambda p: p.set_flags(message_ids, unread=False))
            except (AccountProblem, ProviderError):
                await update_cache(self.sessions, account_id, message_ids, unread=True)
            finally:
                guard.__exit__(None, None, None)

        self._spawn(run())

    async def show_sent(
        self,
        account_id: str,
        raw: bytes,
        filed: tuple[str, Header | None] | None,
        *,
        stand_in: str,
        thread_id: str | None,
    ) -> None:
        """Puts a mail that just went out in the cache so it shows at once: the header of the
        copy filed in Sent, or a stand-in until the provider's own copy is synced."""
        folder_id, header = filed or (None, None)
        if header is None:
            async with self.sessions() as session:
                folder_id = (
                    await session.scalars(
                        select(FolderRow.folder_id).where(
                            FolderRow.account_id == account_id, FolderRow.role == "sent"
                        )
                    )
                ).first()
            if folder_id is None:
                return
            found = header_from(folder_id, {"UID": "0", "BODY[HEADER]": raw, "FLAGS": ["\\Seen"]})
            header = replace(
                found,
                message_id=PENDING + stand_in,
                sent_at=self.now(),  # a draft's Date is when it was saved, maybe long ago
                thread_id=thread_id or found.thread_id,
            )
        self.bodies.put((account_id, header.message_id), raw)
        async with self.sessions() as session, session.begin():
            await cache.put_headers(session, account_id, folder_id, [header])

    async def older(self, account_id: str, folder: Folder, before: datetime) -> int:
        headers = await self.use(account_id, lambda p: p.older(folder, before, 50))
        async with self.sessions() as session, session.begin():
            await cache.put_headers(session, account_id, folder.folder_id, headers)
        return len(headers)

    def open_folder(self, account_id: str, folder_id: str | None) -> None:
        """Watches `folder_id` (None: the inbox) for this account from now on. The unified inbox
        does not take the watch from a folder another view keeps asking for, and the inbox folder
        is the same watch as the unified inbox: switching between them logs in again otherwise."""
        now = time.monotonic()
        if folder_id is not None and folder_id == self._inbox.get(account_id):
            folder_id = None
        if folder_id is not None:
            self._asked[account_id] = now
        elif now - self._asked.get(account_id, -HOLD) < HOLD:
            return  # shortcut: two views on two different folders still take turns, rare
        if self._kind.get(account_id, "imap") != "imap":
            # no watch to start; a poll of the folder already open needs a sync only now and then
            fresh = (
                self._open.get(account_id) == folder_id
                and now - self._polled.get(account_id, -POLL) < POLL
            )
            self._open[account_id] = folder_id
            if folder_id is not None and not fresh:
                self._polled[account_id] = now
                self._sync_folder(account_id, folder_id)
            return
        watch = self._idle.get(account_id)
        if self._open.get(account_id) == folder_id and watch is not None and not watch.done():
            return
        self._open[account_id] = folder_id
        if folder_id is not None:  # before the watch, whose login would take the gate first
            self._sync_folder(account_id, folder_id)
        if (old := self._idle.pop(account_id, None)) is not None:
            old.cancel()
        self._idle[account_id] = self._spawn(self._watch(account_id))

    def opening(self, account_id: str, folder_id: str) -> asyncio.Task | None:
        """The sync a click started for this folder, while it runs."""
        task = self._opening.get((account_id, folder_id))
        return task if task is not None and not task.done() else None

    def _sync_folder(self, account_id: str, folder_id: str) -> None:
        """Syncs one folder now, on the lane of what the user clicks: never behind a pass."""
        if self.opening(account_id, folder_id) is None:
            task = self._spawn(self._one_folder(account_id, folder_id))
            self._opening[(account_id, folder_id)] = task

    async def _one_folder(self, account_id: str, folder_id: str) -> None:
        generation = self._generation.get(account_id, 0)
        async with self.sessions() as session:
            row = await session.get(FolderRow, (account_id, folder_id))
        if row is None:  # not listed yet: the pass lists the folders and syncs the open one
            self.refresh(account_id)
            return
        folder = Folder(row.folder_id, row.name, row.role, row.parent)
        try:
            work = self.use(account_id, lambda p: self._folder(p, account_id, folder, generation))
            await asyncio.wait_for(work, PASS_LIMIT)
        except Exception as error:  # noqa: BLE001 (only a head start: the passes say what is wrong)
            log.info("Email folder sync failed: %s", getattr(error, "code", type(error).__name__))

    def watch_flagged(self, account_id: str) -> None:
        """Flagged is read from the cache; while it is open, a flagged search over every folder
        brings in what changed elsewhere, at most once every FLAGGED_EVERY seconds."""
        now = time.monotonic()
        if now - self._flagged_at.get(account_id, -FLAGGED_EVERY) >= FLAGGED_EVERY:
            self._flagged_at[account_id] = now
            self._flagged[account_id] = self._spawn(self._search_flagged(account_id))

    def searching_flagged(self, account_id: str) -> bool:
        task = self._flagged.get(account_id)
        return task is not None and not task.done()

    async def _search_flagged(self, account_id: str) -> None:
        generation = self._generation.get(account_id, 0)
        started = time.monotonic()
        try:
            work = self.use(
                account_id, lambda p: p.search(Query(flagged=True), FLAGGED_MAX), lane="sync"
            )
            found = await asyncio.wait_for(work, PASS_LIMIT)
            self._alive(account_id, generation)
            keep = self._changed_since(account_id, started)
            async with self.sessions() as session, session.begin():
                await cache.put_flagged(
                    session, account_id, found, complete=len(found) < FLAGGED_MAX, keep=keep
                )
        except Exception as error:  # noqa: BLE001 (the cache stays as it was; the passes say why)
            log.info(
                "Email flagged search failed: %s", getattr(error, "code", type(error).__name__)
            )

    async def _watched(self, account_id: str) -> Folder | None:
        wanted = self._open.get(account_id)
        async with self.sessions() as session:
            query = select(FolderRow).where(FolderRow.account_id == account_id)
            if wanted is None:
                query = query.where(FolderRow.role == "inbox")
            else:
                query = query.where(FolderRow.folder_id == wanted)
            row = (await session.scalars(query)).first()
        if row is not None and row.role == "inbox":
            self._inbox[account_id] = row.folder_id
        return Folder(row.folder_id, row.name, row.role, row.parent) if row else None

    async def _watch(self, account_id: str) -> None:
        """Watches the open folder (provider.idle); every change it reports starts a pass. A
        dropped connection is opened again at once, then after the BACKOFF waits."""
        fails = 0
        while True:
            opened = time.monotonic()
            try:
                creds = await self.accounts.creds(account_id, "mail.read")
                if creds.get("provider") != "imap":
                    self._kind[account_id] = creds.get("provider")
                    return  # Microsoft and Google accounts sync on the minute tick
                folder = await self._watched(account_id)
                if folder is None:  # the first pass has not listed the folders yet
                    await asyncio.sleep(POLL)
                    continue
                provider = provider_for(creds, self.endpoints, self._http)
                provider.gate = self._gate(account_id, _key(creds), creds["imap"]["host"])
                try:
                    if fails:
                        self.refresh(account_id)  # what arrived while the connection was down
                    async for _ in provider.idle(folder):
                        fails = 0
                        self.refresh(account_id)
                finally:
                    await provider.close()
                await asyncio.sleep(POLL)  # idle() does not end on its own; never spin if it does
            except Exception as error:  # noqa: BLE001 (any failure: the watch must go on)
                if time.monotonic() - opened > STEADY:
                    fails = 0
                log.info("Email IDLE dropped: %s", getattr(error, "code", type(error).__name__))
                # a refused password or a login limit: no new logins until a pass works again
                while (problem := self._track(account_id).problem) and problem[
                    "code"
                ] not in PASSING:
                    await asyncio.sleep(POLL)
                held = self._gates.get(account_id)
                wait = held[1].wait() if held else 0
                await asyncio.sleep(max(wait, WATCH_BACKOFF[min(fails, len(WATCH_BACKOFF) - 1)]))
                fails += 1

    async def forget(self, account_id: str) -> None:
        self._generation[account_id] = self._generation.get(account_id, 0) + 1
        self._open.pop(account_id, None)
        self._asked.pop(account_id, None)
        self._kind.pop(account_id, None)
        self._polled.pop(account_id, None)
        self._flagged_at.pop(account_id, None)
        tasks = [self._tasks.get(account_id), self._idle.pop(account_id, None)]
        tasks.append(self._flagged.pop(account_id, None))
        for key in [k for k in (*self._opening, *self._folder_locks) if k[0] == account_id]:
            tasks.append(self._opening.pop(key, None))
            self._folder_locks.pop(key, None)
        for task in tasks:
            if task and task is not asyncio.current_task():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        async with self.sessions() as session, session.begin():
            await cache.forget(session, account_id)
        self._tracks.pop(account_id, None)
        self._gates.pop(account_id, None)
        self.bodies.forget(account_id)
        await self._drop_pool(account_id)
