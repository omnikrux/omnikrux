"""Events from every connected account. What each calendar answered is kept in memory per UTC
month and served at once; a sync in the background asks the provider again once that is older
than FRESH (a CalDAV calendar whose ctag has not changed is not read again). A calendar that is
down still shows what it showed, with "Updated N ago"; an event deleted in the provider is gone
after the next sync. Changes made here are written into what is kept."""

import asyncio
import hashlib
import logging
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta

import aiohttp
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import async_sessionmaker

from omnikrux.calendar.accounts import HubAccounts
from omnikrux.calendar.audit import begin_change, finish_change
from omnikrux.calendar.providers import (
    DEFAULT_COLOUR,
    NO_INVITES,
    NOT_ORGANIZER,
    PROVIDER_SECONDS,
    Answer,
    CalendarInfo,
    Endpoints,
    Event,
    EventIn,
    Provider,
    ProviderError,
    Scope,
    as_utc,
    provider_for,
)
from omnikrux.calendar.providers.team import TEAM, TEAM_ID, TeamCalendar
from omnikrux.calendar.web import Session, fail
from omnikrux.calendar.zones import get_zone
from omnikrux.security.identity import Identity, identity_of

MAX_DAYS = 62
FRESH = timedelta(seconds=30)
# Google and Microsoft give no change token, so each read fetches whole months: ask them less often
# (shortcut: a fixed wait, use Google's sync token and Graph's delta when quotas bite).
FRESH_NO_TOKEN = timedelta(seconds=120)
# `at` of a chunk that must be read again at once; it is never shown as a time.
STALE = datetime.min.replace(tzinfo=UTC)
DAY = timedelta(days=1)
# shortcut: kept in memory, so the first open after a restart waits for the provider, and capped
# at 400 calendar months (or 6 for each calendar known, if that is more); move to a table if
# users ask for offline viewing.
KEEP_MONTHS = 400
PER_CALENDAR = 6
PARALLEL = 6  # calendars read from one provider at the same time
KEEP_FAILED_CREATES = 50
log = logging.getLogger(__name__)
NEED_MISSING = "Sign in again in Settings to let Calendar use this account."
NAMES = {"google": "Google Calendar", "microsoft": "Microsoft 365", "caldav": "the CalDAV server"}
STATUS = {
    "sign_in_expired": 409,
    "need_missing": 409,
    "conflict": 409,
    "event_changed": 409,
    "series_move": 409,
    "split_failed": 502,
    "not_found": 404,
    "rejected": 403,
    "unreachable": 502,
}


def stamp(value: datetime | date) -> str:
    if isinstance(value, datetime):
        return as_utc(value).strftime("%Y-%m-%dT%H:%M:%SZ")
    return value.isoformat()


def event_out(account_id: str, calendar_id: str, event: Event) -> dict:
    prefix = f"{account_id}/{calendar_id}"
    return {
        "key": f"{prefix}/{event.id}",
        "calendar": prefix,
        "id": event.id,
        "series_id": event.series_id,
        "title": event.title,
        "start": stamp(event.start),
        "end": stamp(event.end),
        "all_day": event.all_day,
        "description": event.description,
        "location": event.location,
        "status": event.status,
        "etag": event.etag,
        # the rule is known only for one event asked for by itself (`/events/one`)
        "repeat": event.repeat,
        "until": event.until.isoformat() if event.until else None,
        "count": event.count,
        "guests": [asdict(guest) for guest in event.guests],
        "invited": event.invited,
        "my_answer": event.my_answer,
        "free": event.free,
    }


def failure_state(code: str) -> str:
    return code if code in ("sign_in_expired", "need_missing") else "unreachable"


@dataclass
class Chunk:
    """One calendar's events in one UTC month, as the provider last confirmed them."""

    events: list[dict]
    at: datetime
    version: str | None


def next_month(month: datetime) -> datetime:
    return (month + timedelta(days=32)).replace(day=1)


def months_of(start: datetime, end: datetime) -> list[datetime]:
    """The UTC months a range touches, with a day to spare each side for all-day events."""
    first = as_utc(start - DAY)
    month = first.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    out = []
    while month < end + DAY:
        out.append(month)
        month = next_month(month)
    return out


def around(months: list[datetime]) -> list[datetime]:
    """The months shown and one more each side, fetched ahead so the next page is ready."""
    return [(months[0] - DAY).replace(day=1), *months, next_month(months[-1])]


def overlaps(event: dict, start: datetime, end: datetime) -> bool:
    if event["all_day"]:  # dates carry no zone: a day to spare each side
        return event["end"] > stamp((start - DAY).date()) and event["start"] < stamp(
            (end + DAY).date()
        )
    begins, ends = stamp(start), stamp(end)
    return event["start"] < ends and (event["end"] > begins or event["start"] >= begins)


class EventsService:
    def __init__(
        self,
        accounts: HubAccounts,
        http: aiohttp.ClientSession,
        endpoints: Endpoints,
        clock: Callable[[], datetime],
        sessionmaker: async_sessionmaker,
    ) -> None:
        self.accounts = accounts
        self._team = TeamCalendar(sessionmaker)
        self._http = http
        self._endpoints = endpoints
        self._clock = clock
        self._chunks: OrderedDict[tuple[str, str, datetime], Chunk] = OrderedDict()
        self._known: dict[str, list[CalendarInfo]] = {}
        self._listed: dict[str, datetime] = {}  # by account id, when its calendars were listed
        self._failed: dict[str, tuple[str, str]] = {}  # by account id or calendar key
        self._writes: dict[str, int] = {}  # by calendar key, one more for each change made here
        self._forgotten: dict[str, int] = {}  # by account id, one more for each `forget`
        self._syncing: dict[str, asyncio.Task] = {}
        self._failed_at: dict[str, datetime] = {}  # by account id, when its last sync failed
        # the id a create that may have reached the provider was sent with, by what was asked
        self.creates: OrderedDict[str, str] = OrderedDict()

    def provider(self, account: dict) -> Provider:
        if account["id"] == TEAM_ID:
            return self._team
        return provider_for(account, self.accounts, self._http, self._endpoints)

    async def accounts_for(self, person: Identity | None = None) -> list[dict]:
        """The accounts `person` may use, and the Team calendar, which is everyone's. It comes
        last, so a connected calendar is the one a new event starts in."""
        return [*await self.accounts.list(person), TEAM]

    async def account_named(self, account_id: str, person: Identity | None = None) -> dict:
        """`person`: the signed-in caller, who must be allowed to use the account."""
        if account_id == TEAM_ID:
            return TEAM
        for account in await self.accounts.list(person):
            if account["id"] == account_id:
                return account
        raise ProviderError("not_found", "Not found.")

    async def calendar_name(self, provider: Provider, account_id: str, calendar_id: str) -> str:
        return (await self.calendar(provider, account_id, calendar_id)).name

    async def calendar(self, provider: Provider, account_id: str, calendar_id: str) -> CalendarInfo:
        for info in self._known.get(account_id) or await provider.calendars():
            if info.id == calendar_id:
                return info
        raise ProviderError("not_found", "This calendar is no longer available.")

    def guests_seen(self, query: str, accounts: set[str]) -> list[dict]:
        """Addresses on the events kept now that match, the most frequent first. A series counts
        once. Only what the person's own calendars (`accounts`) hold: there is no address book."""
        query = query.strip().lower()
        seen: dict[str, set[str]] = {}
        for (aid, _, _), chunk in self._chunks.items():
            if aid not in accounts:
                continue
            for event in chunk.events:
                for guest in event.get("guests") or []:
                    address = guest["address"].lower()
                    name = (guest["name"] or "").lower()
                    if not guest["me"] and (query in address or query in name):
                        seen.setdefault(address, set()).add(event["series_id"] or event["key"])
        found = sorted(seen.items(), key=lambda item: (-len(item[1]), item[0]))[:6]
        return [{"address": address, "events": len(events)} for address, events in found]

    def forget(self, account_id: str) -> int:
        gone = [key for key in self._chunks if key[0] == account_id]
        for key in gone:
            del self._chunks[key]
        self._known.pop(account_id, None)
        self._failed_at.pop(account_id, None)
        for key in [k for k in self._failed if k.split("/", 1)[0] == account_id]:
            del self._failed[key]
        self._forgotten[account_id] = self._forgotten.get(account_id, 0) + 1
        task = self._syncing.pop(account_id, None)
        if task is not None:
            task.cancel()
        return len(gone)

    def changed(
        self,
        account_id: str,
        calendar_id: str,
        *,
        gone: str | None = None,
        event: dict | None = None,
        whole: bool = False,
        unsure: bool = False,
    ) -> None:
        """A change made here: what is kept follows it at once, and no answer read before it
        may overwrite it. `whole` (a series, a repeat) drops the calendar's months, so the next
        read asks the provider. `unsure` (a change that failed) keeps them but has the next
        read sync them."""
        key = f"{account_id}/{calendar_id}"
        self._writes[key] = self._writes.get(key, 0) + 1
        for (aid, cid, month), chunk in list(self._chunks.items()):
            if (aid, cid) != (account_id, calendar_id):
                continue
            if whole:
                del self._chunks[(aid, cid, month)]
                continue
            if unsure:
                chunk.at, chunk.version = STALE, None
                continue
            chunk.events = [
                e for e in chunk.events if e["key"] not in (gone, event and event["key"])
            ]
            if event is not None and overlaps(event, month, next_month(month)):
                chunk.events.append(event)

    async def close(self) -> None:
        tasks = list(self._syncing.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def settled(self) -> None:
        """Wait for the syncs running now (tests)."""
        await asyncio.gather(*self._syncing.values(), return_exceptions=True)

    def _calendar_out(
        self, account: dict, info: CalendarInfo, state: str, message: str | None, at
    ) -> dict:
        return {
            "key": f"{account['id']}/{info.id}",
            "account_id": account["id"],
            "calendar_id": info.id,
            "name": info.name,
            "provider": account["provider"],
            "address": account.get("address"),
            "colour": info.colour,
            "writable": info.writable and state == "ok",
            "invites": info.invites and info.writable and state == "ok",
            "own": info.own,
            "mine": account.get("mine", True),
            "state": state,
            "message": message,
            "updated_at": stamp(at) if at else None,
        }

    def _problem(self, account: dict, state: str, message: str) -> tuple[list[dict], list[dict]]:
        """Calendars with a reason and no events."""
        known = self._known.get(account["id"]) or [
            CalendarInfo(
                "",
                account.get("name") or account.get("address") or "Account",
                DEFAULT_COLOUR,
                False,
            )
        ]
        return [self._calendar_out(account, info, state, message, None) for info in known], []

    def _keep(self, key: tuple[str, str, datetime], chunk: Chunk) -> None:
        self._chunks[key] = chunk
        self._chunks.move_to_end(key)
        cap = max(KEEP_MONTHS, PER_CALENDAR * sum(len(v) for v in self._known.values()))
        while len(self._chunks) > cap:
            self._chunks.popitem(last=False)

    def _fail(self, key: str, exc: ProviderError) -> None:
        state = failure_state(exc.code)
        self._failed[key] = (state, exc.message)
        if state != "unreachable":  # hidden, not kept: what is shown is never out of date
            for k in [k for k in self._chunks if key in (k[0], f"{k[0]}/{k[1]}")]:
                del self._chunks[k]

    def _complete(self, account_id: str, months: list[datetime]) -> bool:
        """Every month is kept for each calendar that answered last time."""
        if account_id not in self._known:
            return False
        if account_id in self._failed:
            return True
        return all(
            (account_id, info.id, month) in self._chunks
            for info in self._known[account_id]
            if f"{account_id}/{info.id}" not in self._failed
            for month in months
        )

    async def _refresh(self, account: dict, months: list[datetime]) -> None:
        """Ask the provider for the calendars, and for the months of each not confirmed by an
        unchanged version; keep the answers. A failure is kept to be shown, never raised."""
        aid = account["id"]
        name = NAMES.get(account["provider"], "the calendar")
        forgotten = self._forgotten.get(aid, 0)
        provider = self.provider(account)
        try:
            async with asyncio.timeout(PROVIDER_SECONDS):
                infos = await provider.calendars()
        except TimeoutError:
            self._failed[aid] = ("unreachable", f"Could not reach {name}.")
            return
        except ProviderError as exc:
            self._fail(aid, exc)
            return
        if self._forgotten.get(aid, 0) != forgotten:
            return
        self._known[aid] = infos
        self._listed[aid] = self._clock()
        self._failed.pop(aid, None)
        ids = {info.id for info in infos}
        for key in [k for k in self._chunks if k[0] == aid and k[1] not in ids]:
            del self._chunks[key]
        now = self._clock()
        wanted: dict[str, list[datetime]] = {}
        for info in infos:
            wanted[info.id] = []
            for month in months:
                chunk = self._chunks.get((aid, info.id, month))
                if chunk is not None and info.version and chunk.version == info.version:
                    chunk.at = now
                else:
                    wanted[info.id].append(month)
        asks = [info for info in infos if wanted[info.id]]
        writes = {info.id: self._writes.get(f"{aid}/{info.id}", 0) for info in asks}
        gate = asyncio.Semaphore(PARALLEL)

        async def ask(info: CalendarInfo):
            """One calendar's answer, or what went wrong with it: each has its own time limit
            and never costs the others theirs."""
            async with gate:
                try:
                    async with asyncio.timeout(PROVIDER_SECONDS):
                        first, last = wanted[info.id][0], wanted[info.id][-1]
                        return await provider.events(info.id, first, next_month(last))
                except TimeoutError:
                    return ProviderError("unreachable", f"Could not reach {name}.")
                except Exception as exc:  # noqa: BLE001 (any failure is this calendar's alone)
                    return exc

        answers = await asyncio.gather(*(ask(info) for info in asks))
        now = self._clock()
        for info in infos:
            if not wanted[info.id]:
                self._failed.pop(f"{aid}/{info.id}", None)
        for info, answer in zip(asks, answers, strict=True):
            key = f"{aid}/{info.id}"
            if isinstance(answer, Exception) and not isinstance(answer, ProviderError):
                log.warning("calendar read failed: %s", type(answer).__name__)
                answer = ProviderError("unreachable", "Could not read this calendar.")
            if isinstance(answer, ProviderError):
                self._fail(key, answer)
                continue
            self._failed.pop(key, None)
            if (
                self._forgotten.get(aid, 0) != forgotten
                or self._writes.get(key, 0) != writes[info.id]
            ):
                continue  # a change was made here meanwhile: this answer may be from before it
            out = [event_out(aid, info.id, e) for e in answer]
            for month in wanted[info.id]:
                events = [e for e in out if overlaps(e, month, next_month(month))]
                self._keep((aid, info.id, month), Chunk(events, now, info.version))

    def _sync(self, account: dict, months: list[datetime]) -> None:
        """Refresh in the background, one sync per account at a time."""
        aid = account["id"]
        if aid in self._syncing:
            return

        async def run() -> None:
            try:
                await self._refresh(account, months)
            except Exception:  # a sync that breaks must not stop the next one
                log.exception("calendar sync failed")
                self._failed[aid] = ("unreachable", "Could not reach the calendar.")
            finally:
                failed = any(k == aid or k.startswith(f"{aid}/") for k in self._failed)
                if failed:
                    self._failed_at[aid] = self._clock()
                else:
                    self._failed_at.pop(aid, None)
                if self._syncing.get(aid) is task:
                    del self._syncing[aid]

        task = asyncio.create_task(run())
        self._syncing[aid] = task

    def _served(
        self, account: dict, months: list[datetime], start: datetime, end: datetime
    ) -> tuple[list[dict], list[dict], bool]:
        """What is kept for this range, and whether the provider is due to be asked again."""
        aid = account["id"]
        old = self._clock() - (FRESH if account.get("provider") == "caldav" else FRESH_NO_TOKEN)
        # an account with no calendars yet is asked again, or one made later never shows
        due = not self._known[aid] and self._listed[aid] < old
        calendars, events = [], []
        for info in self._known[aid]:
            key = f"{aid}/{info.id}"
            kept = [self._chunks.get((aid, info.id, month)) for month in months]
            have = [chunk for chunk in kept if chunk is not None]
            due = due or len(have) < len(kept) or any(chunk.at < old for chunk in have)
            state, message = self._failed.get(aid) or self._failed.get(key) or ("ok", None)
            at = min((chunk.at for chunk in have if chunk.at != STALE), default=None)
            calendars.append(self._calendar_out(account, info, state, message, at))
            if state not in ("ok", "unreachable"):
                continue
            found: dict[str, dict] = {}
            for month, chunk in zip(months, kept, strict=True):
                if chunk is None:
                    continue
                self._chunks.move_to_end((aid, info.id, month))
                found.update((e["key"], e) for e in chunk.events if overlaps(e, start, end))
            events.extend(found.values())
        return calendars, events, due

    async def _account(self, account: dict, start: datetime, end: datetime):
        aid = account["id"]
        name = NAMES.get(account["provider"], "the calendar")
        if account.get("state") == "sign_in_expired":
            message = f"{name} sign-in expired. Sign in again in Settings."
            return self._problem(account, "sign_in_expired", message)
        if "calendar" in (account.get("missing") or []):
            return self._problem(account, "need_missing", NEED_MISSING)
        months = months_of(start, end)
        for attempt in range(2):  # a change made here meanwhile can leave a refresh keeping nothing
            if self._complete(aid, months) or (attempt and aid in self._failed):
                break
            self._sync(account, months)  # or join the one running: one reader per account
            await asyncio.wait([self._syncing[aid]])
        if aid not in self._known:  # it has never answered
            state, message = self._failed.get(aid) or ("unreachable", f"Could not reach {name}.")
            return self._problem(account, state, message)
        calendars, events, due = self._served(account, months, start, end)
        failed_at = self._failed_at.get(aid)
        resting = failed_at is not None and self._clock() - failed_at < FRESH
        if (due or not self._complete(aid, around(months))) and not resting:
            self._sync(account, around(months))
        return calendars, events

    async def read(self, account: dict, start: datetime, end: datetime) -> tuple[bool, list[dict]]:
        """(unknown, events) of one account for busy times: any calendar that did not answer
        makes the whole account unknown, never free."""
        calendars, events = await self._account(account, start, end)
        own = {c["key"] for c in calendars if c["own"]}
        answered = any(c["state"] == "ok" for c in calendars if c["own"])
        missing = not self._complete(account["id"], months_of(start, end))
        failed = any(c["state"] != "ok" for c in calendars if c["own"])
        # A calendar the person only follows never makes them busy, nor unknown.
        return missing or failed or not answered, [e for e in events if e["calendar"] in own]

    async def range(self, start: datetime, end: datetime, person: Identity | None = None) -> dict:
        accounts = await self.accounts_for(person)
        parts = await asyncio.gather(*(self._account(a, start, end) for a in accounts))
        return {
            "calendars": [c for calendars, _ in parts for c in calendars],
            "events": sorted(
                (e for _, events in parts for e in events), key=lambda e: (e["start"], e["key"])
            ),
            # A sync is running: the browser asks again shortly for its answer.
            "syncing": any(a["id"] in self._syncing for a in accounts),
        }


router = APIRouter()


class CreateIn(BaseModel):
    account_id: str
    calendar_id: str
    event: EventIn


class Seen(BaseModel):
    """The times the person saw before moving the event; a different time now is a conflict."""

    start: str
    end: str


class EditIn(CreateIn):
    event_id: str
    scope: Scope = "this"
    seen: Seen | None = None
    etag: str | None = None  # the `etag` the person loaded: if it changed, nothing is written


class DeleteIn(BaseModel):
    account_id: str
    calendar_id: str
    event_id: str
    scope: Scope = "this"
    etag: str | None = None  # given by a reviewed delete: refused once the event changed


class AnswerIn(DeleteIn):
    answer: Answer


class SuggestIn(BaseModel):  # a POST: a half-typed address stays out of access logs
    query: str = Field(min_length=2, max_length=254)


def refused(exc: ProviderError):
    return fail(STATUS.get(exc.code, 502), exc.code, exc.message)


def aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else as_utc(value)


@router.get("/events")
async def list_events(start: datetime, end: datetime, request: Request) -> dict:
    start, end = aware(start), aware(end)
    if end <= start:
        raise fail(422, "bad_range", "The end of the range must be after its start.")
    if end - start > timedelta(days=MAX_DAYS):
        raise fail(422, "range_too_long", f"Choose at most {MAX_DAYS} days at a time.")
    try:
        got = await request.app.state.events.range(start, end, identity_of(request))
    except ProviderError as exc:
        raise refused(exc) from None
    # the accounts that could not be read, once each (the X71 gap list the assistant names)
    broken = {c["account_id"]: c for c in got["calendars"] if c["state"] != "ok"}
    return got | {
        "partial": [
            {
                "name": (c.get("address") or c["provider"].capitalize())[:80],
                "why": (c.get("message") or "Could not be read.")[:120],
            }
            for c in broken.values()
        ]
    }


@router.get("/events/one")
async def one_event(account_id: str, calendar_id: str, event_id: str, request: Request) -> dict:
    """One event with the rule of its series, for the edit form."""
    service: EventsService = request.app.state.events
    try:
        account = await service.account_named(account_id, identity_of(request))
        event = await service.provider(account).get_event(calendar_id, event_id, with_rule=True)
    except ProviderError as exc:
        raise refused(exc) from None
    if event is None:
        raise fail(404, "not_found", "This event is no longer in the calendar.")
    return event_out(account_id, calendar_id, event)


async def lookup(request: Request, account_id: str, calendar_id: str, invites=False):
    """The provider and calendar a change goes to: the checks both a change and its plan make."""
    service: EventsService = request.app.state.events
    try:
        account = await service.account_named(account_id, identity_of(request))
        provider = service.provider(account)
        info = await service.calendar(provider, account_id, calendar_id)
        if invites and not info.invites:
            raise ProviderError("rejected", NO_INVITES)
    except ProviderError as exc:
        raise refused(exc) from None
    return service, provider, info


async def _change(
    request: Request, account_id: str, calendar_id: str, action, details, work, invites=False
):
    """Look up the account and calendar, write the audit record, make the change, finish it."""
    service, provider, info = await lookup(request, account_id, calendar_id, invites)
    record = await begin_change(request, action, "event", info.name, details)
    try:
        result = await work(provider)
    except ProviderError as exc:
        service.changed(account_id, calendar_id, unsure=True)
        await finish_change(request, record, False, exc.message)
        raise refused(exc) from None
    except BaseException:  # cancelled too: the write may have reached the calendar
        service.changed(account_id, calendar_id, unsure=True)
        await finish_change(request, record, False, "The change failed.")
        raise
    await finish_change(request, record, True)
    return result


async def _created(service: EventsService, p: Provider, body: CreateIn, data: EventIn) -> Event:
    """A create that may have reached the provider is sent again with the same id, so the
    provider keeps one event, not two."""
    key = hashlib.sha256(
        f"{body.account_id}|{body.calendar_id}|{data.model_dump_json()}".encode()
    ).hexdigest()
    data = data.model_copy(update={"uid": service.creates.get(key) or uuid.uuid4().hex})
    try:
        made = await p.create(body.calendar_id, data)
    except ProviderError as exc:
        if exc.code == "unreachable":
            service.creates[key] = data.uid  # type: ignore[assignment]
            while len(service.creates) > KEEP_FAILED_CREATES:
                service.creates.popitem(last=False)
        else:
            service.creates.pop(key, None)
        raise
    except BaseException:
        service.creates[key] = data.uid  # type: ignore[assignment]
        raise
    service.creates.pop(key, None)
    return made


@router.post("/events")
async def create_event(body: CreateIn, request: Request, session: Session) -> dict:
    service: EventsService = request.app.state.events
    data = body.event
    if data.repeat and data.zone is None:  # repeats at the same local time all year
        data = data.model_copy(update={"zone": (await get_zone(session)).key})
    event = await _change(
        request,
        body.account_id,
        body.calendar_id,
        "calendar_event_add",
        # how many guests, never who
        {"account": body.account_id, "repeat": body.event.repeat}
        | ({"guests": len(data.guests)} if data.guests else {}),
        lambda p: _created(service, p, body, data),
        invites=bool(data.guests),
    )
    out = event_out(body.account_id, body.calendar_id, event)
    whole = body.event.repeat is not None
    request.app.state.events.changed(body.account_id, body.calendar_id, event=out, whole=whole)
    return out


EVENT_CHANGED = "This event was changed somewhere else. Reload it and try again."
CHANGED = "This event changed in the calendar since it was loaded. Reload and try again."


async def _checked_update(provider: Provider, body: EditIn) -> Event:
    """A drag sends what it saw, a panel the etag it loaded: if the event is no longer like
    that, nothing is written. shortcut: checked just before the write, not by the provider in
    the same request; the gap left is one request long, upgrade if users report lost edits."""
    if body.scope == "following" and body.event.guests:  # guests are never copied into a split
        raise ProviderError(
            "rejected", "Guests can be set for this event or the whole series, not from here on."
        )
    now = await provider.get_event(body.calendar_id, body.event_id)
    if now is not None and now.invited:
        raise ProviderError("rejected", NOT_ORGANIZER)
    if body.seen is not None or body.etag is not None:
        if now is None:
            raise ProviderError("not_found", "This event is no longer in the calendar.")
        if body.seen is not None and (stamp(now.start), stamp(now.end)) != (
            body.seen.start,
            body.seen.end,
        ):
            raise ProviderError("conflict", CHANGED)
        if body.etag is not None and now.etag != body.etag:
            raise ProviderError("event_changed", EVENT_CHANGED)
    return await provider.update(body.calendar_id, body.event_id, body.event, body.scope)


async def _checked_delete(provider: Provider, body: DeleteIn) -> None:
    # cutting a series rewrites its rule: the organizer's to do
    if body.etag or body.scope == "following":
        now = await provider.get_event(body.calendar_id, body.event_id)
        if body.etag:
            if now is None:
                raise ProviderError("not_found", "This event is no longer in the calendar.")
            if now.etag != body.etag:
                raise ProviderError("event_changed", EVENT_CHANGED)
        if body.scope == "following" and now is not None and now.invited:
            raise ProviderError("rejected", NOT_ORGANIZER)
    await provider.delete(body.calendar_id, body.event_id, body.scope)


@router.put("/events")
async def edit_event(body: EditIn, request: Request) -> dict:
    event = await _change(
        request,
        body.account_id,
        body.calendar_id,
        "calendar_event_change",
        {"account": body.account_id, "scope": body.scope}
        | ({} if body.event.guests is None else {"guests": len(body.event.guests)}),
        lambda p: _checked_update(p, body),
        invites=body.event.guests is not None,
    )
    out = event_out(body.account_id, body.calendar_id, event)
    request.app.state.events.changed(
        body.account_id,
        body.calendar_id,
        gone=f"{body.account_id}/{body.calendar_id}/{body.event_id}",
        event=out,
        whole=body.scope != "this" or body.event.repeat is not None or event.series_id is not None,
    )
    return out


@router.post("/events/answer")
async def answer_event(body: AnswerIn, request: Request) -> dict:
    event = await _change(
        request,
        body.account_id,
        body.calendar_id,
        "calendar_event_change",
        {"account": body.account_id, "scope": body.scope, "answer": body.answer},
        lambda p: p.answer(body.calendar_id, body.event_id, body.answer, body.scope),
        invites=True,
    )
    out = event_out(body.account_id, body.calendar_id, event)
    request.app.state.events.changed(
        body.account_id,
        body.calendar_id,
        gone=f"{body.account_id}/{body.calendar_id}/{body.event_id}",
        event=out,
        whole=body.scope != "this" or event.series_id is not None,
    )
    return out


@router.post("/guests/suggest")
async def suggest_guests(body: SuggestIn, request: Request) -> dict:
    service: EventsService = request.app.state.events
    try:
        mine = {a["id"] for a in await service.accounts.list(identity_of(request))}
    except ProviderError as exc:
        raise refused(exc) from None
    return {"guests": service.guests_seen(body.query, mine)}


@router.post("/events/delete", status_code=204)
async def delete_event(body: DeleteIn, request: Request) -> None:
    await _change(
        request,
        body.account_id,
        body.calendar_id,
        "calendar_event_remove",
        {"account": body.account_id, "scope": body.scope},
        lambda p: _checked_delete(p, body),
    )
    request.app.state.events.changed(
        body.account_id,
        body.calendar_id,
        gone=f"{body.account_id}/{body.calendar_id}/{body.event_id}",
        whole=body.scope != "this",
    )
