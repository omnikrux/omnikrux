"""Maintenance windows, change freezes and the on-call rota. Notes and the systems' impact
text never go into audit records."""

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.models import OnCall, Reminder, Window, utc
from omnikrux.calendar.reminders import recompute
from omnikrux.calendar.status import iso
from omnikrux.calendar.web import Session, fail, new_id

router = APIRouter()
BAD_RANGE = "The end must be after the start."


class System(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    impact: str = Field(default="", max_length=500)


class WindowIn(BaseModel):
    kind: Literal["maintenance", "freeze"]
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


def window_out(w: Window) -> dict:
    base = {"id": w.id, "kind": w.kind, "title": w.title, "notes": w.notes}
    if w.kind == "freeze":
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
                    (Window.kind == "freeze")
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

    return await run_audited(request, session, "calendar_window_add", w.kind, w.title, None, work)


@router.put("/windows/{window_id}")
async def change_window(window_id: str, body: WindowIn, request: Request, session: Session) -> dict:
    w = await find(session, window_id)
    if body.kind != w.kind:
        raise fail(422, "kind_fixed", "A window can't become a freeze; make a new one.")
    fill(w, body)

    async def work() -> dict:
        await session.flush()
        await recompute(request.app.state, session)
        return window_out(w)

    return await run_audited(
        request, session, "calendar_window_change", w.kind, w.title, None, work
    )


@router.delete("/windows/{window_id}", status_code=204)
async def delete_window(window_id: str, request: Request, session: Session) -> None:
    w = await find(session, window_id)

    async def work() -> None:
        await session.execute(
            delete(Reminder).where(Reminder.target_kind == "window", Reminder.target_key == w.id)
        )
        await session.delete(w)

    await run_audited(request, session, "calendar_window_remove", w.kind, w.title, None, work)


class OnCallIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)


@router.get("/oncall")
async def list_oncall(session: Session) -> list[dict]:
    rows = (await session.scalars(select(OnCall).order_by(OnCall.week_start))).all()
    return [{"week_start": r.week_start.isoformat(), "name": r.name} for r in rows]


def monday(week_start: date) -> None:
    if week_start.weekday() != 0:
        raise fail(422, "not_monday", "A rota week starts on a Monday.")


@router.put("/oncall/{week_start}")
async def set_oncall(week_start: date, body: OnCallIn, request: Request, session: Session) -> dict:
    monday(week_start)

    async def work() -> dict:
        row = await session.get(OnCall, week_start)
        if row is None:
            session.add(OnCall(week_start=week_start, name=body.name))
        else:
            row.name = body.name
        return {"week_start": week_start.isoformat(), "name": body.name}

    return await run_audited(
        request, session, "calendar_oncall_set", "oncall", week_start.isoformat(), None, work
    )


@router.delete("/oncall/{week_start}", status_code=204)
async def remove_oncall(week_start: date, request: Request, session: Session) -> None:
    monday(week_start)
    row = await session.get(OnCall, week_start)
    if row is None:
        return

    async def work() -> None:
        await session.delete(row)

    await run_audited(
        request, session, "calendar_oncall_remove", "oncall", week_start.isoformat(), None, work
    )
