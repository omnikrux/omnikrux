"""Tasks and the board: columns the user sets (the last one is done), a position inside each, an optional due date, a label,
notes and steps. Notes and steps never go into audit records."""

from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from omnikrux import team
from omnikrux.calendar import key_dates
from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.columns import check, done_key, first_key
from omnikrux.calendar.models import Reminder, Task, now
from omnikrux.calendar.reminders import on_task_changed, reminder_of, reminder_out
from omnikrux.calendar.web import Session, fail, new_id

router = APIRouter()
DONE_STAYS = timedelta(days=30)  # done tasks older than this sit behind `?done=older`
OLDER_PAGE = 200


class Step(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    done: bool = False


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    column: str | None = None  # None: the first column
    due_date: date | None = None
    label: str | None = Field(default=None, max_length=40)
    notes: str = Field(default="", max_length=20_000)
    steps: list[Step] = Field(default_factory=list, max_length=100)
    version: int | None = None  # the version the form was opened on; only a change checks it
    # Left out: keep. Never in an assistant plan's `apply`, which does not show it.
    owner_id: str | None = Field(default=None, max_length=64, exclude=True)
    # Left out: keep. Only a link back into Email, set when the task is made from a mail.
    link: str | None = Field(default=None, pattern=r"^#/email/\S{1,500}$", exclude=True)


class MoveIn(BaseModel):
    column: str


def task_out(
    task: Task, last: str, reminder: dict | None = None, key_date: dict | None = None
) -> dict:
    return {
        "id": task.id,
        "title": task.title,
        "column": task.lane,
        "done": task.lane == last,
        "position": task.position,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "label": task.label,
        "notes": task.notes,
        "steps": task.steps,
        "checklist": {"id": task.checklist_id} if task.checklist_id else None,
        "reminder": reminder,
        "link": task.link,
        "owner": {"id": task.owner_id, "name": task.owner} if task.owner_id else None,
        "key_date": key_date,  # set while this task waits for Kept or Cancelled
        "version": task.version,
    }


async def find(session: AsyncSession, task_id: str) -> Task:
    task = await session.get(Task, task_id)
    if task is None:
        raise fail(404, "not_found", "That task no longer exists.")
    return task


def changed():
    return fail(
        409,
        "task_changed",
        "This task was changed somewhere else since you opened it. Close it and open it again.",
    )


async def end_of(session: AsyncSession, column: str) -> int:
    top = await session.scalar(select(func.max(Task.position)).where(Task.lane == column))
    return (top or 0) + 1


def fill(task: Task, body: TaskIn) -> None:
    task.title = body.title.strip()
    task.due_date = body.due_date
    task.label = (body.label or "").strip() or None
    task.notes = body.notes
    task.steps = [s.model_dump() for s in body.steps]
    task.updated_at = now()
    if "link" in body.model_fields_set:
        task.link = body.link


async def out(session: AsyncSession, task: Task) -> dict:
    return task_out(
        task,
        await done_key(session),
        reminder_out(await reminder_of(session, "task", task.id)),
        (await key_dates.open_for_tasks(session, [task.id])).get(task.id),
    )


async def assign(request: Request, task: Task, body: TaskIn) -> None:
    if "owner_id" in body.model_fields_set and body.owner_id != task.owner_id:
        task.owner_id, task.owner = await team.resolve(request.app.state.hub, body.owner_id)


@router.get("/tasks")
async def list_tasks(
    request: Request,
    session: Session,
    due_from: date | None = None,
    due_to: date | None = None,
    done: Literal["older"] | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    """Open tasks and done ones from the last 30 days; `?done=older` pages (200 at a time,
    newest first, `more` says if there are further ones) through the older done tasks."""
    cutoff = (request.app.state.clock() - DONE_STAYS).replace(tzinfo=None)
    last = await done_key(session)
    query = select(Task).order_by(Task.lane, Task.position, Task.id)
    if done == "older":
        query = (
            select(Task)
            .where(Task.lane == last, Task.updated_at < cutoff)
            .order_by(Task.updated_at.desc(), Task.id)
            .offset(offset)
            .limit(OLDER_PAGE + 1)
        )
    else:
        query = query.where(or_(Task.lane != last, Task.updated_at >= cutoff))
    if due_from is not None:
        query = query.where(Task.due_date >= due_from)
    if due_to is not None:
        query = query.where(Task.due_date <= due_to)
    tasks = list((await session.scalars(query)).all())
    more = done == "older" and len(tasks) > OLDER_PAGE
    tasks = tasks[:OLDER_PAGE] if done == "older" else tasks
    labels = (
        await session.scalars(select(Task.label).where(Task.label.is_not(None)).distinct())
    ).all()
    reminders = {
        r.target_key: r
        for r in (
            await session.scalars(
                select(Reminder).where(
                    Reminder.target_kind == "task", Reminder.target_key.in_([t.id for t in tasks])
                )
            )
        )
    }
    waiting = await key_dates.open_for_tasks(session, [t.id for t in tasks])
    return {
        "tasks": [
            task_out(t, last, reminder_out(reminders.get(t.id)), waiting.get(t.id)) for t in tasks
        ],
        "labels": sorted(labels),
        "more": more,
    }


@router.post("/tasks")
async def create_task(body: TaskIn, request: Request, session: Session) -> dict:
    column = await check(session, body.column) if body.column else await first_key(session)
    task = Task(id=new_id("t"), lane=column, position=await end_of(session, column))
    fill(task, body)
    await assign(request, task, body)

    async def work() -> dict:
        session.add(task)
        await session.flush()
        return task_out(task, await done_key(session))

    return await run_audited(request, session, "calendar_task_add", "task", task.title, None, work)


@router.put("/tasks/{task_id}")
async def change_task(task_id: str, body: TaskIn, request: Request, session: Session) -> dict:
    task = await find(session, task_id)
    if body.version is not None and body.version != task.version:
        raise changed()

    column = await check(session, body.column) if body.column else task.lane
    await assign(request, task, body)

    async def work() -> dict:
        if column != task.lane:
            task.position = await end_of(session, column)
            task.lane = column
        fill(task, body)
        await session.flush()
        await on_task_changed(request.app.state, session, task)
        return await out(session, task)

    try:
        return await run_audited(
            request, session, "calendar_task_change", "task", task.title, None, work
        )
    except StaleDataError:  # two saves at once: the second finds the row already changed
        raise changed() from None


@router.post("/tasks/{task_id}/move")
async def move_task(task_id: str, body: MoveIn, request: Request, session: Session) -> dict:
    task = await find(session, task_id)
    await check(session, body.column)

    async def work() -> dict:
        task.position = await end_of(session, body.column)
        task.lane = body.column
        task.updated_at = now()
        await session.flush()
        await on_task_changed(request.app.state, session, task)
        return await out(session, task)

    try:
        return await run_audited(
            request,
            session,
            "calendar_task_move",
            "task",
            task.title,
            {"column": body.column},
            work,
        )
    except StaleDataError:
        raise changed() from None


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: str, request: Request, session: Session) -> None:
    task = await find(session, task_id)
    if waiting := (await key_dates.open_for_tasks(session, [task.id])).get(task.id):
        # deleting it would leave the date with no task and nothing to move it on
        raise fail(
            409,
            "key_date_task",
            f'This task waits for a decision on "{waiting["name"]}". Choose Kept or Cancelled, '
            "or delete the key date.",
        )

    async def work() -> None:
        await session.execute(
            delete(Reminder).where(Reminder.target_kind == "task", Reminder.target_key == task.id)
        )
        await session.delete(task)

    try:
        await run_audited(request, session, "calendar_task_remove", "task", task.title, None, work)
    except StaleDataError:
        raise changed() from None
