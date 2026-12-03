"""The time zone the browser last reported. Reminder and checklist times ("09:00", "day 1") are
read in it; stored times are UTC and dates without a time are never shifted."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.calendar.audit import begin_change, finish_change
from omnikrux.calendar.models import Setting
from omnikrux.calendar.web import Session, fail

router = APIRouter()
DEFAULT = "UTC"


def zone_of(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise fail(422, "bad_zone", "That time zone is not known.") from None


async def get_zone(session: AsyncSession) -> ZoneInfo:
    row = await session.get(Setting, "zone")
    try:
        return ZoneInfo(row.value if row else DEFAULT)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo(DEFAULT)


def local_to_utc(day: date, hhmm: str, zone: ZoneInfo) -> datetime:
    hour, minute = (int(part) for part in hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone).astimezone(UTC)


def today(now: datetime, zone: ZoneInfo) -> date:
    return now.astimezone(zone).date()


class ZoneIn(BaseModel):
    zone: str = Field(min_length=1, max_length=64)
    # Settings sets `explicit`; a browser only reports its zone, which is kept the first time
    explicit: bool = False


@router.get("/zone")
async def read_zone(session: Session) -> dict:
    return {"zone": (await get_zone(session)).key}


@router.put("/zone")
async def put_zone(body: ZoneIn, request: Request, session: Session) -> dict:
    zone = zone_of(body.zone)
    stored = await session.get(Setting, "zone")
    if not body.explicit and stored is not None:
        return {"zone": (await get_zone(session)).key}  # another browser must not move reminders
    if (await get_zone(session)).key == zone.key and stored is not None:
        return {"zone": zone.key}
    record = await begin_change(request, "calendar_zone_set", "zone", zone.key)
    try:
        row = await session.get(Setting, "zone")
        if row is None:
            session.add(Setting(key="zone", value=zone.key))
        else:
            row.value = zone.key
        await session.commit()
        from omnikrux.calendar.reminders import recompute_pending  # the zone moves their times

        await recompute_pending(request.app.state, session)
    except Exception:
        await finish_change(request, record, False, "The time zone could not be saved.")
        raise
    await finish_change(request, record, True)
    return {"zone": zone.key}
