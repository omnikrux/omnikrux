"""Events from every connected account, fetched live on each request. Provider events are never
stored; the last good answer per range is kept in memory so a calendar that is down still shows
what it showed, with "Updated N ago"."""

import asyncio
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta

import aiohttp
from fastapi import APIRouter, Request
from pydantic import BaseModel

from omnikrux.calendar.accounts import HubAccounts
from omnikrux.calendar.audit import begin_change, finish_change
from omnikrux.calendar.providers import (
    DEFAULT_COLOUR,
    PROVIDER_SECONDS,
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
from omnikrux.calendar.web import fail

MAX_DAYS = 62
KEEP_RANGES = 64  # shortcut: in-memory, lost on restart and capped at 64 ranges; move to a table if users ask for offline viewing
NEED_MISSING = "Sign in again in Settings to let Calendar use this account."
NAMES = {"google": "Google Calendar", "microsoft": "Microsoft 365", "caldav": "the CalDAV server"}
STATUS = {
    "sign_in_expired": 409,
    "need_missing": 409,
    "conflict": 409,
    "series_move": 409,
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
        "status": event.status,
    }


def failure_state(code: str) -> str:
    return code if code in ("sign_in_expired", "need_missing") else "unreachable"


class EventsService:
    def __init__(
        self,
        accounts: HubAccounts,
        http: aiohttp.ClientSession,
        endpoints: Endpoints,
        clock: Callable[[], datetime],
    ) -> None:
        self.accounts = accounts
        self._http = http
        self._endpoints = endpoints
        self._clock = clock
        self._last: OrderedDict[tuple, tuple[list[dict], datetime]] = OrderedDict()
        self._known: dict[str, list[CalendarInfo]] = {}

    def provider(self, account: dict) -> Provider:
        return provider_for(account, self.accounts, self._http, self._endpoints)

    async def account_named(self, account_id: str) -> dict:
        for account in await self.accounts.list():
            if account["id"] == account_id:
                return account
        raise ProviderError("not_found", "This account is no longer connected to OmniKrux.")

    async def calendar_name(self, provider: Provider, account_id: str, calendar_id: str) -> str:
        for info in self._known.get(account_id) or await provider.calendars():
            if info.id == calendar_id:
                return info.name
        raise ProviderError("not_found", "This calendar is no longer available.")

    def forget(self, account_id: str) -> int:
        gone = [key for key in self._last if key[0] == account_id]
        for key in gone:
            del self._last[key]
        self._known.pop(account_id, None)
        return len(gone)

    def _remember(self, key: tuple, events: list[dict]) -> None:
        self._last[key] = (events, self._clock())
        self._last.move_to_end(key)
        while len(self._last) > KEEP_RANGES:
            self._last.popitem(last=False)

    def _calendar_out(
        self, account: dict, info: CalendarInfo, state: str, message: str | None, at
    ) -> dict:
        return {
            "key": f"{account['id']}/{info.id}",
            "account_id": account["id"],
            "name": info.name,
            "provider": account["provider"],
            "address": account.get("address"),
            "colour": info.colour,
            "writable": info.writable and state == "ok",
            "state": state,
            "message": message,
            "updated_at": stamp(at) if at else None,
        }

    def _problem(
        self, account: dict, start: datetime, end: datetime, state: str, message: str
    ) -> tuple[list[dict], list[dict]]:
        """Calendars with a reason and no events (or, when unreachable, the last good ones)."""
        known = self._known.get(account["id"]) or [
            CalendarInfo(
                "",
                account.get("name") or account.get("address") or "Account",
                DEFAULT_COLOUR,
                False,
            )
        ]
        calendars, events = [], []
        for info in known:
            kept = (
                self._last.get((account["id"], info.id, start, end))
                if state == "unreachable"
                else None
            )
            calendars.append(
                self._calendar_out(account, info, state, message, kept[1] if kept else None)
            )
            events.extend(kept[0] if kept else [])
        return calendars, events

    async def _fetch_account(self, account: dict, start: datetime, end: datetime):
        name = NAMES.get(account["provider"], "the calendar")
        if account.get("state") == "sign_in_expired":
            message = f"{name} sign-in expired. Sign in again in Settings."
            return self._problem(account, start, end, "sign_in_expired", message)
        if "calendar" in (account.get("missing") or []):
            return self._problem(account, start, end, "need_missing", NEED_MISSING)
        provider = self.provider(account)
        try:
            async with asyncio.timeout(PROVIDER_SECONDS):
                infos = await provider.calendars()
                self._known[account["id"]] = infos
                answers = await asyncio.gather(
                    *(provider.events(info.id, start, end) for info in infos),
                    return_exceptions=True,
                )
        except TimeoutError:
            return self._problem(account, start, end, "unreachable", f"Could not reach {name}.")
        except ProviderError as exc:
            return self._problem(account, start, end, failure_state(exc.code), exc.message)
        calendars, events = [], []
        for info, answer in zip(infos, answers, strict=True):
            key = (account["id"], info.id, start, end)
            if isinstance(answer, ProviderError):
                state = failure_state(answer.code)
                kept = self._last.get(key) if state == "unreachable" else None
                calendars.append(
                    self._calendar_out(
                        account, info, state, answer.message, kept[1] if kept else None
                    )
                )
                events.extend(kept[0] if kept else [])
            elif isinstance(answer, BaseException):
                raise answer
            else:
                out = [event_out(account["id"], info.id, e) for e in answer]
                self._remember(key, out)
                calendars.append(self._calendar_out(account, info, "ok", None, self._clock()))
                events.extend(out)
        return calendars, events

    async def range(self, start: datetime, end: datetime) -> dict:
        accounts = await self.accounts.list()
        parts = await asyncio.gather(*(self._fetch_account(a, start, end) for a in accounts))
        return {
            "calendars": [c for calendars, _ in parts for c in calendars],
            "events": sorted(
                (e for _, events in parts for e in events), key=lambda e: (e["start"], e["key"])
            ),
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


class DeleteIn(BaseModel):
    account_id: str
    calendar_id: str
    event_id: str
    scope: Scope = "this"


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
        return await request.app.state.events.range(start, end)
    except ProviderError as exc:
        raise refused(exc) from None


async def _change(request: Request, account_id: str, calendar_id: str, action, details, work):
    """Look up the account and calendar, write the audit record, make the change, finish it."""
    service: EventsService = request.app.state.events
    try:
        account = await service.account_named(account_id)
        provider = service.provider(account)
        name = await service.calendar_name(provider, account_id, calendar_id)
    except ProviderError as exc:
        raise refused(exc) from None
    record = await begin_change(request, action, "event", name, details)
    try:
        result = await work(provider)
    except ProviderError as exc:
        await finish_change(request, record, False, exc.message)
        raise refused(exc) from None
    except Exception:
        await finish_change(request, record, False, "The change failed.")
        raise
    await finish_change(request, record, True)
    return result


@router.post("/events")
async def create_event(body: CreateIn, request: Request) -> dict:
    event = await _change(
        request,
        body.account_id,
        body.calendar_id,
        "calendar_event_add",
        {"account": body.account_id, "repeat": body.event.repeat},
        lambda p: p.create(body.calendar_id, body.event),
    )
    return event_out(body.account_id, body.calendar_id, event)


CHANGED = "This event changed in the calendar since it was loaded. Reload and try again."


async def _checked_update(provider: Provider, body: EditIn) -> Event:
    """A drag sends what it saw: if the event is no longer like that, nothing is written."""
    if body.seen is not None:
        now = await provider.get_event(body.calendar_id, body.event_id)
        if now is None:
            raise ProviderError("not_found", "This event is no longer in the calendar.")
        if (stamp(now.start), stamp(now.end)) != (body.seen.start, body.seen.end):
            raise ProviderError("conflict", CHANGED)
    return await provider.update(body.calendar_id, body.event_id, body.event, body.scope)


@router.put("/events")
async def edit_event(body: EditIn, request: Request) -> dict:
    event = await _change(
        request,
        body.account_id,
        body.calendar_id,
        "calendar_event_change",
        {"account": body.account_id, "scope": body.scope},
        lambda p: _checked_update(p, body),
    )
    return event_out(body.account_id, body.calendar_id, event)


@router.post("/events/delete", status_code=204)
async def delete_event(body: DeleteIn, request: Request) -> None:
    await _change(
        request,
        body.account_id,
        body.calendar_id,
        "calendar_event_remove",
        {"account": body.account_id, "scope": body.scope},
        lambda p: p.delete(body.calendar_id, body.event_id, body.scope),
    )
