"""Busy times of colleagues who share an account "only when I am busy", and a time that suits
everybody. Only blocks leave this module: no title, place, guest, calendar or event id."""

import asyncio
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from omnikrux.calendar.events import MAX_DAYS, EventsService, aware, refused
from omnikrux.calendar.providers import ProviderError
from omnikrux.calendar.web import Session, fail
from omnikrux.calendar.zones import get_zone, zone_of
from omnikrux.security.identity import identity_of

MAX_FIND_DAYS = 14
MAX_SLOTS = 20
QUARTER = timedelta(minutes=15)
router = APIRouter()


def _edge(value: str, all_day: bool, zone: ZoneInfo) -> datetime:
    # shortcut: an all-day event covers the day in Calendar's one zone, not each person's own;
    # keep a zone per person if teams spread over zones ask
    if all_day:
        day = date.fromisoformat(value)
        return datetime.combine(day, time(), tzinfo=zone).astimezone(UTC)
    return datetime.fromisoformat(value).astimezone(UTC)


def blocks(
    events: list[dict], start: datetime, end: datetime, zone: ZoneInfo
) -> list[tuple[datetime, datetime]]:
    """When these events keep somebody busy, joined, sorted and cut to the range. Free,
    declined and cancelled events do not count."""
    spans = sorted(
        (max(a, start), min(b, end))
        for e in events
        if not e.get("free") and e.get("status") not in ("declined", "cancelled")
        for a, b in [(_edge(e["start"], e["all_day"], zone), _edge(e["end"], e["all_day"], zone))]
        if a < end and b > start and a < b
    )
    joined: list[tuple[datetime, datetime]] = []
    for a, b in spans:
        if joined and a <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], b))
        else:
            joined.append((a, b))
    return joined


def _stamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _whole_days(a: datetime, b: datetime, zone: ZoneInfo) -> bool:
    local = (a.astimezone(zone), b.astimezone(zone))
    return all(t.time() == time() for t in local)


async def readable(service: EventsService, person) -> dict[str, tuple[dict, dict | None]]:
    """By id, the accounts the person may use or see as busy: (account, busy answer or None)."""
    mine = {a["id"]: a for a in await service.accounts.list(person)}
    seen = {b["id"]: b for b in await service.accounts.busy(person)}
    everyone = {a["id"]: a for a in await service.accounts.list()} if seen else {}
    found = {i: (a, None) for i, a in mine.items()}
    # full use wins when somebody has both
    found |= {i: (everyone[i], b) for i, b in seen.items() if i in everyone and i not in mine}
    return found


async def read_blocks(service, account, start, end, zone) -> tuple[bool, list]:
    try:
        unknown, events = await service.read(account, start, end)
    except ProviderError:
        return True, []
    return unknown, ([] if unknown else blocks(events, start, end, zone))


def _range(start: datetime, end: datetime, days: int) -> tuple[datetime, datetime]:
    start, end = aware(start), aware(end)
    if end <= start:
        raise fail(422, "bad_range", "The end of the range must be after its start.")
    if end - start > timedelta(days=days):
        raise fail(422, "range_too_long", f"Choose at most {days} days at a time.")
    return start, end


@router.get("/busy")
async def list_busy(start: datetime, end: datetime, request: Request, session: Session) -> dict:
    """The colleagues' accounts shared as busy only, with their blocks of time and nothing else."""
    start, end = _range(start, end, MAX_DAYS)
    service: EventsService = request.app.state.events
    zone = await get_zone(session)
    try:
        seen = await service.accounts.busy(identity_of(request))
        everyone = {a["id"]: a for a in await service.accounts.list()} if seen else {}
    except ProviderError as exc:
        raise refused(exc) from None
    shared = [b for b in seen if b["id"] in everyone]

    async def one(b: dict) -> dict:
        unknown, got = await read_blocks(service, everyone[b["id"]], start, end, zone)
        return {
            "id": b["id"],
            "name": b["name"],
            "owner_name": b["owner_name"],
            "unknown": unknown,
            "blocks": [
                {"start": _stamp(a), "end": _stamp(z), "all_day": _whole_days(a, z, zone)}
                for a, z in got
            ],
        }

    return {"accounts": list(await asyncio.gather(*(one(b) for b in shared)))}


class FindIn(BaseModel):
    accounts: list[str] = Field(min_length=1, max_length=20)
    start: datetime
    end: datetime
    minutes: int = Field(ge=15, le=480)
    from_hour: int = Field(ge=0, le=23)
    to_hour: int = Field(ge=1, le=24)
    weekends: bool = False
    zone: str = Field(min_length=1, max_length=64)


def free_slots(
    taken: list[tuple[datetime, datetime]], body: FindIn, start: datetime, end: datetime, zone
) -> list[dict]:
    """The first fit of each free stretch inside working hours, on quarter hours, never before
    `start`. shortcut: one slot per stretch, not every start in it; list more if people ask."""
    slots: list[dict] = []
    length = timedelta(minutes=body.minutes)
    day = start.astimezone(zone).date() - timedelta(days=1)
    while len(slots) < MAX_SLOTS and datetime.combine(day, time(), tzinfo=zone) < end:
        day += timedelta(days=1)
        if not body.weekends and day.weekday() >= 5:
            continue
        opens = datetime.combine(day, time(body.from_hour), tzinfo=zone).astimezone(UTC)
        closes = (
            datetime.combine(day, time(), tzinfo=zone) + timedelta(hours=body.to_hour)
        ).astimezone(UTC)
        cursor, closes = max(opens, start), min(closes, end)
        for a, z in [*taken, (closes, closes)]:
            if z <= cursor:
                continue
            gap_end = min(a, closes)
            first = cursor.replace(second=0, microsecond=0)
            first -= timedelta(minutes=first.minute % 15)
            if first < cursor:
                first += QUARTER
            if first + length <= gap_end and len(slots) < MAX_SLOTS:
                slots.append({"start": _stamp(first), "end": _stamp(first + length)})
            cursor = max(cursor, z)
    return slots


@router.post("/find-time")
async def find_time(body: FindIn, request: Request, session: Session) -> dict:
    """Times that suit all the accounts' people; accounts that could not be read are named."""
    now = request.app.state.clock()
    start, end = _range(body.start, body.end, MAX_FIND_DAYS)
    start = max(start, aware(now))
    if body.from_hour >= body.to_hour:
        raise fail(422, "bad_hours", "The day must end after it starts.")
    zone = zone_of(body.zone)
    service: EventsService = request.app.state.events
    try:
        found = await readable(service, identity_of(request))
    except ProviderError as exc:
        raise refused(exc) from None
    ids = list(dict.fromkeys(body.accounts))
    if any(i not in found for i in ids):  # one stranger makes the whole call a 404
        raise fail(404, "not_found", "Not found.")
    if start >= end:
        return {"slots": [], "unknown": []}
    own = await get_zone(session)
    got = await asyncio.gather(*(read_blocks(service, found[i][0], start, end, own) for i in ids))
    taken = sorted(b for _, bs in got for b in bs)
    unknown = [i for i, (gone, _) in zip(ids, got, strict=True) if gone]
    return {"slots": free_slots(taken, body, start, end, zone), "unknown": unknown}
