"""The board's columns: named, ordered, and the last one counts as done. Removing a column
moves its tasks to another one; nothing is deleted."""

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.models import BoardColumn, Task, now
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.stamp import check as check_version
from omnikrux.stamp import guard, stamp

router = APIRouter()


async def all_columns(session: AsyncSession) -> list[BoardColumn]:
    return list((await session.scalars(select(BoardColumn).order_by(BoardColumn.position))).all())


async def first_key(session: AsyncSession) -> str:
    return (await all_columns(session))[0].key


async def done_key(session: AsyncSession) -> str:
    return (await all_columns(session))[-1].key


async def check(session: AsyncSession, key: str) -> str:
    if await session.get(BoardColumn, key) is None:
        raise fail(422, "unknown_column", "That column does not exist on the board.")
    return key


class ColumnIn(BaseModel):
    key: str | None = None  # None: a new column
    name: str = Field(min_length=1, max_length=40)


class ColumnsIn(BaseModel):
    columns: list[ColumnIn] = Field(min_length=1, max_length=12)
    move: dict[str, str] = Field(default_factory=dict)  # removed key -> key its tasks go to
    version: str | None = None


def columns_out(rows: list[BoardColumn]) -> list[dict]:
    """Each column carries the one version of the whole list: the board is saved as one."""
    version = stamp([(c.key, c.name) for c in rows])
    return [{"key": c.key, "name": c.name, "version": version} for c in rows]


@router.get("/columns")
async def list_columns(session: Session) -> list[dict]:
    return columns_out(await all_columns(session))


@router.put("/columns")
async def save_columns(body: ColumnsIn, request: Request, session: Session) -> list[dict]:
    async with guard("columns"):
        return await _save_columns(body, request, session)


async def _save_columns(body: ColumnsIn, request: Request, session: Session) -> list[dict]:
    names = [c.name.strip() for c in body.columns]
    if "" in names or len({n.lower() for n in names}) != len(names):
        raise fail(422, "bad_columns", "Every column needs its own name.")
    stored = await all_columns(session)
    check_version(body.version, columns_out(stored)[0]["version"])
    current = {c.key: c for c in stored}
    keys = [c.key for c in body.columns if c.key is not None]
    if len(set(keys)) != len(keys) or not set(keys) <= set(current):
        raise fail(422, "bad_columns", "The board changed. Reload it and try again.")
    removed = set(current) - set(keys)
    for key in removed:
        if body.move.get(key) not in keys:
            used = await session.scalar(select(Task.id).where(Task.lane == key).limit(1))
            if used is not None:
                raise fail(422, "move_needed", "Say where the tasks of a removed column go.")
            body.move[key] = ""

    async def work() -> list[dict]:
        for key in removed:
            await session.delete(current[key])
        rows = []
        for i, (c, name) in enumerate(zip(body.columns, names, strict=True)):
            row = current.get(c.key) if c.key else None
            if row is None:
                row = BoardColumn(key=new_id("c"))
                session.add(row)
            row.name, row.position = name, i
            rows.append(row)
        await session.flush()
        for key in removed:  # also tasks added since the check above
            await session.execute(
                update(Task)
                .where(Task.lane == key)
                .values(
                    lane=body.move[key] or rows[0].key,
                    position=Task.position + 1_000_000,
                    updated_at=now(),
                )
            )
        return columns_out(rows)

    return await run_audited(
        request, session, "calendar_task_change", "task", "board columns", None, work
    )
