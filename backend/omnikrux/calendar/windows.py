"""Maintenance windows, change freezes and the on-call rota. Notes and the systems' impact
text never go into audit records."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.models import Reminder, Shift, Window, utc
from omnikrux.calendar.reminders import recompute
from omnikrux.calendar.status import iso
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.calendar.zones import get_zone, local_to_utc

router = APIRouter()
BAD_RANGE = "The end must be after the start."


class System(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    impact: str = Field(default="", max_length=500)


class WindowIn(BaseModel):
    kind: Literal["maintenance", "code_freeze", "maintenance_freeze"]
    title: str = Field(min_length=1, max_length=200)
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    change_ref: str | None = Field(default=None, max_length=80)
    systems: list[System] = Field(default_factory=list, max_length=50)
    applies_to: str | None = Field(default=None, max_length=300)
    exceptions: str | None = Field(default=None, max_length=300)
    linked_task_id: str | None = Field(default=None, max_length=40)
    notes: str = Field(default="", max_length=20_000)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("a time with a zone is needed")
        return value

    @model_validator(mode="after")
    def _complete(self) -> "WindowIn":
        needed = (
            (self.starts_at, self.ends_at)
            if self.kind == "maintenance"
            else (self.start_date, self.end_date)
        )
        if None in needed:
            raise ValueError("a start and an end are needed")
        return self


def audit_kind(w: Window) -> str:
    return w.kind if w.kind == "maintenance" else "freeze"


def window_out(w: Window) -> dict:
    base = {"id": w.id, "kind": w.kind, "title": w.title, "notes": w.notes}
    if w.kind != "maintenance":
        return {
            **base,
            "start_date": w.start_date.isoformat(),
            "end_date": w.end_date.isoformat(),
            "applies_to": w.applies_to,
            "exceptions": w.exceptions,
        }
    return {
        **base,
        "starts_at": iso(utc(w.starts_at)),
        "ends_at": iso(utc(w.ends_at)),
        "change_ref": w.change_ref,
        "systems": w.systems,
        "linked_task_id": w.linked_task_id,
    }


def fill(w: Window, body: WindowIn) -> None:
    if body.kind == "maintenance":
        starts, ends = body.starts_at.astimezone(UTC), body.ends_at.astimezone(UTC)
        if ends <= starts:
            raise fail(422, "bad_range", BAD_RANGE)
        w.starts_at, w.ends_at = starts, ends
        w.change_ref, w.linked_task_id = body.change_ref, body.linked_task_id
        w.systems = [s.model_dump() for s in body.systems]
    else:
        if body.end_date < body.start_date:
            raise fail(422, "bad_range", BAD_RANGE)
        w.start_date, w.end_date = body.start_date, body.end_date
        w.applies_to, w.exceptions = body.applies_to, body.exceptions
    w.kind, w.title, w.notes = body.kind, body.title, body.notes


async def find(session: AsyncSession, window_id: str) -> Window:
    w = await session.get(Window, window_id)
    if w is None:
        raise fail(404, "not_found", "That window no longer exists.")
    return w


@router.get("/windows")
async def list_windows(
    session: Session,
    first: Annotated[date, Query(alias="from")],
    last: Annotated[date, Query(alias="to")],
) -> list[dict]:
    """Windows touching the days `from` to `to` (inclusive, UTC days for maintenance)."""
    # A day further each side: the browser's days are local, these are UTC days.
    start = datetime.combine(first - timedelta(days=1), time.min, UTC)
    end = datetime.combine(last + timedelta(days=2), time.min, UTC)
    rows = (
        await session.scalars(
            select(Window).where(
                (
                    (Window.kind == "maintenance")
                    & (Window.starts_at < end)
                    & (Window.ends_at > start)
                )
                | (
                    (Window.kind != "maintenance")
                    & (Window.start_date <= last)
                    & (Window.end_date >= first)
                )
            )
        )
    ).all()
    rows = sorted(
        rows, key=lambda w: utc(w.starts_at) or datetime.combine(w.start_date, time.min, UTC)
    )
    return [window_out(w) for w in rows]


@router.post("/windows")
async def create_window(body: WindowIn, request: Request, session: Session) -> dict:
    w = Window(id=new_id("w"))
    fill(w, body)

    async def work() -> dict:
        session.add(w)
        await session.flush()
        return window_out(w)

    return await run_audited(
        request, session, "calendar_window_add", audit_kind(w), w.title, None, work
    )


@router.put("/windows/{window_id}")
async def change_window(window_id: str, body: WindowIn, request: Request, session: Session) -> dict:
    w = await find(session, window_id)
    if body.kind != w.kind:
        raise fail(422, "kind_fixed", "A window's kind can't change; make a new one.")
    fill(w, body)

    async def work() -> dict:
        await session.flush()
        await recompute(request.app.state, session)
        return window_out(w)

    return await run_audited(
        request, session, "calendar_window_change", audit_kind(w), w.title, None, work
    )


@router.delete("/windows/{window_id}", status_code=204)
async def delete_window(window_id: str, request: Request, session: Session) -> None:
    w = await find(session, window_id)

    async def work() -> None:
        await session.execute(
            delete(Reminder).where(Reminder.target_kind == "window", Reminder.target_key == w.id)
        )
        await session.delete(w)

    await run_audited(
        request, session, "calendar_window_remove", audit_kind(w), w.title, None, work
    )


MAX_SHIFT_DAYS = 366


class RepeatIn(BaseModel):
    cycle_days: int = Field(ge=1, le=366)  # 1 daily, 7 weekly, anything else a custom cycle
    count: int = Field(ge=2, le=104)


class ShiftIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    starts_at: datetime
    ends_at: datetime

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("a time with a zone is needed")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _ordered(self) -> "ShiftIn":
        if self.ends_at <= self.starts_at:
            raise ValueError(BAD_RANGE)
        if self.ends_at - self.starts_at > timedelta(days=MAX_SHIFT_DAYS):
            raise ValueError("A shift can last at most a year.")
        return self


class RotationIn(ShiftIn):
    """One shift, or a rotation: the shift repeated every `cycle_days`, taking the names in turn."""

    name: str = Field(default="", max_length=80)
    names: list[Annotated[str, Field(min_length=1, max_length=80)]] = Field(
        min_length=1, max_length=20
    )
    repeat: RepeatIn | None = None

    @model_validator(mode="after")
    def _fits(self) -> "RotationIn":
        if self.repeat and (self.ends_at - self.starts_at) > timedelta(days=self.repeat.cycle_days):
            raise ValueError("A shift can't be longer than the cycle it repeats in.")
        return self


def shift_out(row: Shift) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "starts_at": iso(utc(row.starts_at)),
        "ends_at": iso(utc(row.ends_at)),
        "added_at": iso(utc(row.added_at)),
    }


def _on_day(moment: datetime, days: int, zone: ZoneInfo) -> datetime:
    """The same wall-clock time `days` later in the zone (daylight saving moves the UTC time)."""
    local = moment.astimezone(zone).replace(tzinfo=None) + timedelta(days=days)
    return local.replace(tzinfo=zone).astimezone(UTC)


async def find_shift(session: AsyncSession, shift_id: str) -> Shift:
    row = await session.get(Shift, shift_id)
    if row is None:
        raise fail(404, "not_found", "That shift no longer exists.")
    return row


@router.get("/oncall")
async def list_oncall(
    request: Request,
    session: Session,
    start: Annotated[date | None, Query(alias="from")] = None,
    end: Annotated[date | None, Query(alias="to")] = None,
) -> list[dict]:
    """Shifts overlapping the days from..to (dates, read in the saved zone), by default 60 days back to 190 days ahead of
    now; ask with another range for more. At most 2000 rows."""
    moment = request.app.state.clock()
    zone = await get_zone(session)
    start = local_to_utc(start, "00:00", zone) if start else moment - timedelta(days=60)
    end = (
        local_to_utc(end + timedelta(days=1), "00:00", zone)
        if end
        else moment + timedelta(days=190)
    )
    rows = (
        await session.scalars(
            select(Shift)
            .where(
                Shift.starts_at <= end.replace(tzinfo=None),
                Shift.ends_at >= start.replace(tzinfo=None),
            )
            .order_by(Shift.starts_at, Shift.added_at)
            .limit(2000)
        )
    ).all()
    return [shift_out(r) for r in rows]


@router.post("/oncall")
async def add_shifts(body: RotationIn, request: Request, session: Session) -> list[dict]:
    zone = await get_zone(session)
    count = body.repeat.count if body.repeat else 1
    cycle = body.repeat.cycle_days if body.repeat else 0
    stamp = datetime.now(UTC)
    rows = [
        Shift(
            id=new_id("o"),
            name=body.names[i % len(body.names)],
            starts_at=_on_day(body.starts_at, i * cycle, zone),
            ends_at=_on_day(body.ends_at, i * cycle, zone),
            added_at=stamp,
        )
        for i in range(count)
    ]

    async def work() -> list[dict]:
        session.add_all(rows)
        await session.flush()
        return [shift_out(r) for r in rows]

    return await run_audited(
        request, session, "calendar_oncall_set", "oncall", f"{count} shift(s)", None, work
    )


@router.put("/oncall/{shift_id}")
async def change_shift(shift_id: str, body: ShiftIn, request: Request, session: Session) -> dict:
    row = await find_shift(session, shift_id)
    row.name, row.starts_at, row.ends_at = body.name, body.starts_at, body.ends_at

    async def work() -> dict:
        await session.flush()
        return shift_out(row)

    return await run_audited(
        request, session, "calendar_oncall_set", "oncall", shift_id, None, work
    )


@router.delete("/oncall/{shift_id}", status_code=204)
async def remove_shift(shift_id: str, request: Request, session: Session) -> None:
    row = await find_shift(session, shift_id)

    async def work() -> None:
        await session.delete(row)

    await run_audited(request, session, "calendar_oncall_remove", "oncall", shift_id, None, work)
