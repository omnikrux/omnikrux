"""Website checks in the database (M22). `record` is the one place that turns an answer into a
state: two failures in a row, 30 seconds apart, make `failing`; one good answer makes `ok`."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.monitoring.models import CheckChangeRow, CheckRow, utc

RETRY = timedelta(seconds=30)  # a failed check is asked once more after this
KEEP_CHANGES = 200
KEY = "check:"


@dataclass
class Result:
    ok: bool
    status: int | None = None
    ms: int | None = None
    error: str | None = None
    cert_ends_at: datetime | None = None


def clock(moment: datetime) -> str:
    return f"{moment:%Y-%m-%d %H:%M} UTC"


def overdue(row: CheckRow, at: datetime) -> bool:
    """OmniKrux has not looked for longer than two intervals (and a grace of 30 seconds)."""
    last = utc(row.last_at)
    return (
        not row.paused
        and last is not None
        and at - last > 2 * timedelta(minutes=row.every_minutes) + timedelta(seconds=30)
    )


class CheckStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self._sessionmaker = sessionmaker

    async def list(self) -> list[CheckRow]:
        async with self._sessionmaker() as session:
            return list(
                await session.scalars(select(CheckRow).order_by(CheckRow.name, CheckRow.id))
            )

    async def get(self, id: str) -> CheckRow | None:
        async with self._sessionmaker() as session:
            return await session.get(CheckRow, id)

    async def add(self, values: dict, at: datetime) -> CheckRow:
        row = CheckRow(id=uuid.uuid4().hex, next_at=at, **values)
        async with self._sessionmaker.begin() as session:
            session.add(row)
        return row

    async def change(self, id: str, values: dict, at: datetime) -> CheckRow | None:
        async with self._sessionmaker.begin() as session:
            row = await session.get(CheckRow, id)
            if row is None:
                return None
            moved = values.get("url", row.url) != row.url
            resumed = row.paused and values.get("paused") is False
            sooner = values.get("every_minutes", row.every_minutes) != row.every_minutes
            for name, value in values.items():
                setattr(row, name, value)
            if moved or resumed or sooner:  # look again right away
                row.next_at, row.last_at = at, None  # no look yet: not "overdue", no false gap
            if moved or resumed:  # an old answer is not the new one
                row.fails, row.state, row.state_since = 0, "new", None
                if moved:
                    row.cert_ends_at = None
            return row

    async def remove(self, id: str) -> bool:
        async with self._sessionmaker.begin() as session:
            await session.execute(delete(CheckChangeRow).where(CheckChangeRow.check_id == id))
            row = await session.get(CheckRow, id)
            if row is not None:
                await session.delete(row)
            return row is not None

    async def due(self, at: datetime) -> list[CheckRow]:
        async with self._sessionmaker() as session:
            found = await session.scalars(
                select(CheckRow).where(CheckRow.paused.is_(False), CheckRow.next_at <= at)
            )
            return list(found)

    async def states(self) -> dict[str, CheckRow]:
        return {f"{KEY}{r.id}": r for r in await self.list()}

    async def changes(self, id: str) -> list[CheckChangeRow]:
        async with self._sessionmaker() as session:
            found = await session.scalars(
                select(CheckChangeRow)
                .where(CheckChangeRow.check_id == id)
                .order_by(CheckChangeRow.at.desc(), CheckChangeRow.id.desc())
            )
            return list(found)

    async def record(self, id: str, result: Result, at: datetime) -> None:
        async with self._sessionmaker.begin() as session:
            row = await session.get(CheckRow, id)
            if row is None or row.paused:  # deleted or paused while the call was out
                return
            added: list[CheckChangeRow] = []

            def note(state: str, text: str) -> None:
                added.append(CheckChangeRow(check_id=id, at=at, state=state, text=text))

            every = timedelta(minutes=row.every_minutes)
            last = utc(row.last_at)
            if not result.ok and row.fails and last is not None and at - last < RETRY:
                return  # a second look too soon (Check now) is not a second failure
            if last is not None and at - last > 2 * every:  # a stop must never read as fine
                note(
                    row.state,
                    f"Not checked from {clock(last)} to {clock(at)}: OmniKrux was not running",
                )
            ends = result.cert_ends_at
            soon = (
                result.ok
                and row.cert_days > 0
                and ends is not None
                and ends - at < timedelta(days=row.cert_days)
            )
            if result.ok:
                state, row.fails = ("cert_soon" if soon else "ok"), 0
                row.last_ok_at = at
            else:
                row.fails += 1
                state = "failing" if row.fails >= 2 else row.state
            row.next_at = at + (RETRY if not result.ok and row.fails < 2 else every)
            row.last_at, row.last_status, row.last_ms = at, result.status, result.ms
            row.last_error = None if result.ok else result.error
            if result.ok or ends is not None:  # a failure before the certificate was read keeps it
                row.cert_ends_at = ends
            if state != row.state:
                if state == "failing":
                    note(state, f"Not answering: {result.error}")
                elif state == "cert_soon":
                    note(state, f"The certificate ends on {clock(ends)}")  # type: ignore[arg-type]
                else:
                    note(state, "Answers")
                row.state, row.state_since = state, at
            session.add_all(added)
            if added:
                await session.flush()
                old = await session.scalars(
                    select(CheckChangeRow.id)
                    .where(CheckChangeRow.check_id == id)
                    .order_by(CheckChangeRow.id.desc())
                    .offset(KEEP_CHANGES)
                )
                gone = list(old)
                if gone:
                    await session.execute(delete(CheckChangeRow).where(CheckChangeRow.id.in_(gone)))
