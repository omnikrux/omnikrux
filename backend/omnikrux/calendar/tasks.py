"""Tasks and the board: four columns, a position inside each, an optional due date, a label,
notes and steps. Notes and steps never go into audit records."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.models import Reminder, Task, now
from omnikrux.calendar.reminders import on_task_changed, reminder_of, reminder_out
from omnikrux.calendar.web import Session, fail, new_id

router = APIRouter()
Column = Literal["todo", "doing", "waiting", "done"]


class Step(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    done: bool = False


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    column: Column = "todo"
    due_date: date | None = None
    label: str | None = Field(default=None, max_length=40)
    notes: str = Field(default="", max_length=20_000)
    steps: list[Step] = Field(default_factory=list, max_length=100)


class MoveIn(BaseModel):
    column: Column


def task_out(task: Task, reminder: dict | None = None) -> dict:
    return {
        "id": task.id,
        "title": task.title,
        "column": task.lane,
        "position": task.position,
        "due_date": task.due_date.isoformat() if task.due_date else None,
        "label": task.label,
        "notes": task.notes,
        "steps": task.steps,
        "checklist": {"id": task.checklist_id} if task.checklist_id else None,
        "reminder": reminder,
    }


async def find(session: AsyncSession, task_id: str) -> Task:
    task = await session.get(Task, task_id)
    if task is None:
        raise fail(404, "not_found", "That task no longer exists.")
    return task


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


async def out(session: AsyncSession, task: Task) -> dict:
    return task_out(task, reminder_out(await reminder_of(session, "task", task.id)))


@router.get("/tasks")
async def list_tasks(
    session: Session, due_from: date | None = None, due_to: date | None = None
) -> dict:
    query = select(Task).order_by(Task.lane, Task.position)
    if due_from is not None:
        query = query.where(Task.due_date >= due_from)
    if due_to is not None:
        query = query.where(Task.due_date <= due_to)
    tasks = (await session.scalars(query)).all()
    labels = (await session.scalars(select(Task.label).where(Task.label.is_not(None)))).all()
    reminders = {
        r.target_key: r
        for r in (await session.scalars(select(Reminder).where(Reminder.target_kind == "task")))
    }
    return {
        "tasks": [task_out(t, reminder_out(reminders.get(t.id))) for t in tasks],
        "labels": sorted(set(labels)),
    }


@router.post("/tasks")
async def create_task(body: TaskIn, request: Request, session: Session) -> dict:
    task = Task(id=new_id("t"), lane=body.column, position=await end_of(session, body.column))
    fill(task, body)

    async def work() -> dict:
        session.add(task)
        await session.flush()
        return task_out(task)

    return await run_audited(request, session, "calendar_task_add", "task", task.title, None, work)


@router.put("/tasks/{task_id}")
async def change_task(task_id: str, body: TaskIn, request: Request, session: Session) -> dict:
    task = await find(session, task_id)

    async def work() -> dict:
        if body.column != task.lane:
            task.position = await end_of(session, body.column)
            task.lane = body.column
        fill(task, body)
        await session.flush()
        await on_task_changed(request.app.state, session, task)
        return await out(session, task)

    return await run_audited(
        request, session, "calendar_task_change", "task", task.title, None, work
    )


@router.post("/tasks/{task_id}/move")
async def move_task(task_id: str, body: MoveIn, request: Request, session: Session) -> dict:
    task = await find(session, task_id)

    async def work() -> dict:
        task.position = await end_of(session, body.column)
        task.lane = body.column
        task.updated_at = now()
        await session.flush()
        await on_task_changed(request.app.state, session, task)
        return await out(session, task)

    return await run_audited(
        request, session, "calendar_task_move", "task", task.title, {"column": body.column}, work
    )


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: str, request: Request, session: Session) -> None:
    task = await find(session, task_id)

    async def work() -> None:
        await session.execute(
            delete(Reminder).where(Reminder.target_kind == "task", Reminder.target_key == task.id)
        )
        await session.delete(task)

    await run_audited(request, session, "calendar_task_remove", "task", task.title, None, work)
