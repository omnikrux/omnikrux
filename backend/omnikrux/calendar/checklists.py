"""Recurring checklists: each due day makes one task with the steps copied undone and a
reminder. Only the latest missed occurrence is made, never a backlog, and a run row per
(checklist, occurrence) keeps a restart from making a second task."""

import calendar
import logging
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.audit.store import AuditUnavailable
from omnikrux.calendar.audit import begin_as, run_audited
from omnikrux.calendar.columns import first_key
from omnikrux.calendar.models import Checklist, ChecklistRun, Reminder, Task, Window
from omnikrux.calendar.reminders import fire_at
from omnikrux.calendar.tasks import Step, end_of
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.calendar.zones import get_zone, today
from omnikrux.stamp import check, guard, stamp

log = logging.getLogger(__name__)
router = APIRouter()
STEP = {"week": None, "month": 1, "quarter": 3}


class Schedule(BaseModel):
    every: Literal["day", "week", "month", "quarter", "custom"]
    day: int = Field(default=0, ge=0, le=31)
    due_after_days: int = Field(default=0, ge=0, le=90)
    # custom: every `every_n` days, weeks or months (counted from the day the checklist was made),
    # or on the chosen weekdays (0 = Monday)
    every_n: int = Field(default=1, ge=1, le=365)
    every_unit: Literal["day", "week", "month", "weekdays"] | None = None
    weekdays: list[Annotated[int, Field(ge=0, le=6)]] | None = Field(default=None, max_length=7)


class ChecklistIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    label: str | None = Field(default=None, max_length=40)
    steps: list[Step] = Field(default_factory=list, max_length=100)
    schedule: Schedule
    during_freeze: bool = False
    version: str | None = None


def _day_in(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _shift(year: int, month: int, months: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + months
    return index // 12, index % 12 + 1


def _span(schedule: dict) -> int:
    return 1 if schedule["every"] == "month" else 3


def _first_month(every: str, month: int) -> int:
    return month if every == "month" else (month - 1) // 3 * 3 + 1


def _custom_month(schedule: dict, count: int) -> date:
    start = schedule["start_on"]
    year, month = _shift(start.year, start.month, count)
    return _day_in(year, month, start.day)


def _custom_step(schedule: dict) -> tuple[int, int]:
    """(days, months) between two occurrences of an every-N cycle."""
    n, unit = schedule["every_n"], schedule["every_unit"]
    return (n * (7 if unit == "week" else 1), 0) if unit != "month" else (0, n)


def latest_due(schedule: dict, today: date) -> date:
    """The latest occurrence on or before `today`."""
    every = schedule["every"]
    if every == "day":
        return today
    if every == "week":
        return today - timedelta(days=(today.weekday() - schedule["day"]) % 7)
    if every == "custom":
        if schedule["every_unit"] == "weekdays":
            return today - timedelta(
                days=min((today.weekday() - d) % 7 for d in schedule["weekdays"])
            )
        days, months = _custom_step(schedule)
        start = schedule["start_on"]
        if days:
            return start + timedelta(days=(today - start).days // days * days)
        count = ((today.year - start.year) * 12 + today.month - start.month) // months * months
        found = _custom_month(schedule, count)
        return found if found <= today else _custom_month(schedule, count - months)
    year, month = today.year, _first_month(every, today.month)
    found = _day_in(year, month, schedule["day"])
    if found > today:
        year, month = _shift(year, month, -_span(schedule))
        found = _day_in(year, month, schedule["day"])
    return found


def next_due(schedule: dict, after: date) -> date:
    """The first occurrence after `after`."""
    every = schedule["every"]
    if every == "day":
        return after + timedelta(days=1)
    if every == "custom" and schedule["every_unit"] == "weekdays":
        return after + timedelta(
            days=min((d - after.weekday() - 1) % 7 for d in schedule["weekdays"]) + 1
        )
    last = latest_due(schedule, after)
    if every == "week":
        return last + timedelta(days=7)
    if every == "custom":
        days, months = _custom_step(schedule)
        if days:
            return last + timedelta(days=days)
        start = schedule["start_on"]
        return _custom_month(
            schedule, (last.year - start.year) * 12 + last.month - start.month + months
        )
    year, month = _shift(last.year, _first_month(every, last.month), _span(schedule))
    return _day_in(year, month, schedule["day"])


def task_title(title: str, every: str, occurrence: date) -> str:
    if every == "month":
        return f"{title}: {occurrence:%B}"
    if every == "week":
        return f"{title}: week of {occurrence:%a} {occurrence.day} {occurrence:%b}"
    if every in ("day", "custom"):
        return f"{title}: {occurrence:%a} {occurrence.day} {occurrence:%b}"
    return f"{title}: Q{(occurrence.month - 1) // 3 + 1}"


def schedule_of(row: Checklist) -> dict:
    return {
        "every": row.every,
        "day": row.day,
        "due_after_days": row.due_after_days,
        "every_n": row.every_n,
        "every_unit": row.every_unit,
        "weekdays": row.weekdays,
        "start_on": row.start_on,
    }


def _version(row: Checklist) -> str:
    schedule = {k: v for k, v in schedule_of(row).items() if k != "start_on"}
    return stamp(row.title, row.label, row.steps, schedule, row.during_freeze)


def checklist_out(row: Checklist, last: ChecklistRun | None, today_: date) -> dict:
    return {
        "version": _version(row),
        "id": row.id,
        "title": row.title,
        "label": row.label,
        "steps": row.steps,
        "schedule": {k: v for k, v in schedule_of(row).items() if k != "start_on"},
        "during_freeze": row.during_freeze,
        "next": next_due(schedule_of(row), today_).isoformat(),
        "last": (
            {
                "occurrence": last.occurrence.isoformat(),
                "state": last.state,
                "task_id": last.task_id,
            }
            if last
            else None
        ),
    }


async def _in_freeze(session: AsyncSession, day: date) -> bool:
    found = await session.scalar(
        select(func.count())
        .select_from(Window)
        .where(Window.kind != "maintenance", Window.start_date <= day, Window.end_date >= day)
    )
    return bool(found)


async def run_due(state, moment: datetime) -> int:
    """Make the due tasks. Returns how many were made."""
    made = 0
    async with state.sessionmaker() as session:
        zone = await get_zone(session)
        day = today(moment, zone)
        for cid in (await session.scalars(select(Checklist.id))).all():
            row = await session.get(Checklist, cid)  # fresh: a rollback below expires loaded rows
            if row is None:
                continue
            occurrence = latest_due(schedule_of(row), day)
            if occurrence < row.start_on:
                continue
            if await session.get(ChecklistRun, (row.id, occurrence)) is not None:
                continue
            if not row.during_freeze and await _in_freeze(session, occurrence):
                session.add(
                    ChecklistRun(checklist_id=row.id, occurrence=occurrence, state="skipped")
                )
                await session.commit()
                continue
            title = task_title(row.title, row.every, occurrence)
            try:
                record = await begin_as(
                    state.audit, "scheduler", "calendar_task_add", "task", title
                )
            except AuditUnavailable:
                log.warning("Checklist task not made: the audit record could not be written")
                continue
            try:
                first = await first_key(session)
                task = Task(
                    id=new_id("t"),
                    title=title,
                    lane=first,
                    position=await end_of(session, first),
                    due_date=occurrence + timedelta(days=row.due_after_days),
                    label=row.label,
                    steps=[{"text": s["text"], "done": False} for s in row.steps],
                    checklist_id=row.id,
                )
                session.add(task)
                session.add(
                    ChecklistRun(
                        checklist_id=row.id, occurrence=occurrence, state="created", task_id=task.id
                    )
                )
                when = fire_at("day_before", "09:00", None, task.due_date, None, zone)
                if when > moment:
                    session.add(
                        Reminder(
                            id=new_id("r"),
                            target_kind="task",
                            target_key=task.id,
                            when_kind="day_before",
                            time_of_day="09:00",
                            fire_at=when,
                            state="pending",
                        )
                    )
                await session.commit()
            except Exception:
                await session.rollback()
                await state.audit.finish(record, "failed", "The task could not be made.")
                log.exception("Checklist %s: the task could not be made", cid)
                continue  # one broken checklist must not stop the others
            await state.audit.finish(record, "succeeded", None)
            made += 1
    return made


async def find(session: AsyncSession, checklist_id: str) -> Checklist:
    row = await session.get(Checklist, checklist_id)
    if row is None:
        raise fail(404, "not_found", "That checklist no longer exists.")
    return row


def fill(row: Checklist, body: ChecklistIn) -> None:
    if not body.steps:
        raise fail(
            422, "no_steps", "Add at least one step. A checklist without steps makes empty tasks."
        )
    if any(not s.text.strip() for s in body.steps):
        raise fail(422, "blank_step", "A step needs some text.")
    row.title, row.label = body.title, body.label
    row.steps = [{"text": s.text.strip(), "done": False} for s in body.steps]
    row.every, row.day = body.schedule.every, body.schedule.day
    row.due_after_days, row.during_freeze = body.schedule.due_after_days, body.during_freeze
    every = body.schedule.every
    if every == "week" and body.schedule.day > 6:
        raise fail(422, "bad_day", "A week starts on Monday (0) and ends on Sunday (6).")
    if every in ("month", "quarter") and body.schedule.day < 1:
        raise fail(422, "bad_day", "Pick a day from 1 to 31.")
    unit, weekdays = body.schedule.every_unit, sorted(set(body.schedule.weekdays or []))
    if every == "custom":
        if unit is None:
            raise fail(422, "bad_cycle", "Choose how the checklist repeats.")
        if unit == "weekdays" and not weekdays:
            raise fail(422, "bad_cycle", "Pick at least one weekday.")
    else:
        unit = None
    row.every_n = body.schedule.every_n if every == "custom" and unit != "weekdays" else 1
    row.every_unit = unit
    row.weekdays = weekdays if unit == "weekdays" else None


async def _last(session: AsyncSession, checklist_id: str) -> ChecklistRun | None:
    return await session.scalar(
        select(ChecklistRun)
        .where(ChecklistRun.checklist_id == checklist_id)
        .order_by(ChecklistRun.occurrence.desc())
        .limit(1)
    )


@router.get("/checklists")
async def list_checklists(request: Request, session: Session) -> list[dict]:
    day = today(request.app.state.clock(), await get_zone(session))
    rows = (await session.scalars(select(Checklist).order_by(Checklist.created_at))).all()
    return [checklist_out(r, await _last(session, r.id), day) for r in rows]


@router.post("/checklists")
async def create_checklist(body: ChecklistIn, request: Request, session: Session) -> dict:
    zone = await get_zone(session)
    day = today(request.app.state.clock(), zone)
    row = Checklist(id=new_id("c"), start_on=day)
    fill(row, body)

    async def work() -> dict:
        session.add(row)
        await session.flush()
        return checklist_out(row, None, day)

    return await run_audited(
        request, session, "calendar_checklist_add", "checklist", row.title, None, work
    )


@router.put("/checklists/{checklist_id}")
async def change_checklist(
    checklist_id: str, body: ChecklistIn, request: Request, session: Session
) -> dict:
    async with guard(f"checklist:{checklist_id}"):
        row = await find(session, checklist_id)
        check(body.version, _version(row))
        day = today(request.app.state.clock(), await get_zone(session))
        before = {k: v for k, v in schedule_of(row).items() if k != "start_on"}
        fill(row, body)
        if {k: v for k, v in schedule_of(row).items() if k != "start_on"} != before:
            row.start_on = (
                day  # a new cycle counts from today, so it never makes a task for a past date
            )

        async def work() -> dict:
            await session.flush()
            return checklist_out(row, await _last(session, row.id), day)

        return await run_audited(
            request, session, "calendar_checklist_change", "checklist", row.title, None, work
        )


@router.delete("/checklists/{checklist_id}", status_code=204)
async def delete_checklist(checklist_id: str, request: Request, session: Session) -> None:
    row = await find(session, checklist_id)

    async def work() -> None:
        await session.execute(delete(ChecklistRun).where(ChecklistRun.checklist_id == row.id))
        await session.delete(row)

    await run_audited(
        request, session, "calendar_checklist_remove", "checklist", row.title, None, work
    )
