"""Incidents in the database: the rows, their timeline and the settings (X196).

Every write the watch makes is one conditional UPDATE of the columns it changes, so it never
undoes a person's take or close, and two loops never both write the same step or line."""

import json
import uuid
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select, tuple_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.monitoring.models import (
    IncidentEventRow,
    IncidentRow,
    IncidentSettingsRow,
    now,
    utc,
)

Severity = Literal["critical", "warning", "info"]
EventKind = Literal[
    "fired",
    "opened",
    "told",
    "also_down",
    "not_told",
    "took",
    "note",
    "silenced",
    "silence_ended",
    "ok",
    "firing_again",
    "cant_check",
    "severity",
    "rule_deleted",
    "closed",
]
PAGE = 50
KEEP = timedelta(days=365)
KEEP_MOST = 5_000


class IncidentSettings(BaseModel):
    open_for: Literal["critical", "warning", "none"] = "critical"
    channel_id: str | None = Field(default=None, min_length=1, max_length=40)
    wait_minutes: int = Field(default=5, ge=1, le=60)
    everybody: bool = True


class Proof(BaseModel):
    """What failed, frozen when the incident opened (null on older ones and alert rules)."""

    error: str | None
    status: int | None
    last_ok_at: datetime | None
    failing_since: datetime | None
    tries: int | None
    ended_at: datetime | None


class Incident(BaseModel):
    id: str
    title: str
    state: Literal["nobody", "taken", "fixed"]
    severity: Severity
    opened_at: datetime
    taken_by: str | None
    taken_at: datetime | None
    ok_since: datetime | None
    closed_at: datetime | None
    closed_by: str | None
    what: str | None
    rule_id: str | None
    target_id: str | None
    project_name: str | None
    by_hand: bool
    firing: bool | None
    link: str | None = None
    recovered: bool = False  # closed, and by no person: a check saw it work again
    proof: Proof | None = None
    down_seconds: int | None = None


class Event(BaseModel):
    id: int
    at: datetime
    kind: EventKind
    who: str | None
    text: str


def state_of(row: IncidentRow) -> Literal["nobody", "taken", "fixed"]:
    if row.closed_at is not None:
        return "fixed"
    return "taken" if row.taken_by else "nobody"


def proof_out(row: IncidentRow) -> Proof | None:
    return Proof.model_validate(json.loads(row.proof)) if row.proof else None


def down_seconds(proof: Proof, until: datetime) -> int:
    """From when it began failing to when it stopped (or `until`, or now)."""
    start = utc(proof.failing_since)
    return max(0, int(((utc(proof.ended_at) or until) - start).total_seconds()))  # type: ignore[operator]


def incident_out(row: IncidentRow) -> Incident:
    seen = row.seen
    proof = proof_out(row)
    return Incident(
        id=row.id,
        title=row.title,
        state=state_of(row),
        severity=row.severity,  # type: ignore[arg-type]
        opened_at=utc(row.opened_at),  # type: ignore[arg-type]
        taken_by=row.taken_by,
        taken_at=utc(row.taken_at),
        ok_since=utc(row.seen_since) if seen == "ok" else None,
        closed_at=utc(row.closed_at),
        closed_by=row.closed_by,
        what=row.what,
        rule_id=row.rule_id,
        target_id=row.target_id,
        project_name=row.project_name,
        by_hand=row.by_hand,
        link=row.link,
        recovered=row.closed_at is not None and row.closed_by is None and seen == "ok",
        # still firing while silenced; unknown when it can't be checked, is gone or by hand
        firing=True if seen in ("firing", "silenced") else False if seen == "ok" else None,
        proof=proof,
        down_seconds=down_seconds(proof, utc(row.closed_at) or now())
        if proof and proof.failing_since and (proof.ended_at or row.closed_at is None)
        else None,  # closed while not watched (paused, deleted): how long it was down is unknown
    )


def event_out(row: IncidentEventRow) -> Event:
    return Event(
        id=row.id,
        at=utc(row.at),
        kind=row.kind,
        who=row.who,
        text=row.text,  # type: ignore[arg-type]
    )


def line(incident_id: str, at: datetime, kind: EventKind, text: str, who: str | None = None):
    return IncidentEventRow(incident_id=incident_id, at=at, kind=kind, who=who, text=text[:2000])


class IncidentStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self._sessionmaker = sessionmaker

    async def settings(self) -> IncidentSettings:
        async with self._sessionmaker() as session:
            row = await session.get(IncidentSettingsRow, 1)
        if row is None:
            return IncidentSettings()
        return IncidentSettings(
            open_for=row.open_for,  # type: ignore[arg-type]
            channel_id=row.channel_id,
            wait_minutes=row.wait_minutes,
            everybody=row.everybody,
        )

    async def put_settings(self, body: IncidentSettings) -> None:
        async with self._sessionmaker.begin() as session:
            await session.merge(IncidentSettingsRow(id=1, **body.model_dump()))

    async def open(self, row: IncidentRow, lines: list[IncidentEventRow]) -> bool:
        """Store a new incident with its first lines; False when its target is already held
        (another loop, or a close while it still fired)."""
        row.id = row.id or uuid.uuid4().hex
        try:
            async with self._sessionmaker.begin() as session:
                session.add(row)
                await session.flush()
                for each in lines:
                    each.incident_id = row.id
                    session.add(each)
        except IntegrityError:
            return False
        return True

    async def get(self, id: str) -> IncidentRow | None:
        async with self._sessionmaker() as session:
            return await session.get(IncidentRow, id)

    async def events(self, id: str) -> list[IncidentEventRow]:
        async with self._sessionmaker() as session:
            found = await session.scalars(
                select(IncidentEventRow)
                .where(IncidentEventRow.incident_id == id)
                .order_by(IncidentEventRow.at, IncidentEventRow.id)
            )
            return list(found)

    async def page(
        self, closed: bool, before: IncidentRow | None, limit: int = PAGE
    ) -> tuple[list[IncidentRow], str | None]:
        """Open ones by when they opened, or closed ones by when they closed, newest first;
        `before` is the last row of the page before."""
        when = IncidentRow.closed_at if closed else IncidentRow.opened_at
        query = select(IncidentRow).where(
            IncidentRow.closed_at.is_not(None) if closed else IncidentRow.closed_at.is_(None)
        )
        if before is not None:
            mark = before.closed_at if closed else before.opened_at
            query = query.where(tuple_(when, IncidentRow.id) < tuple_(mark, before.id))
        async with self._sessionmaker() as session:
            rows = list(
                await session.scalars(
                    query.order_by(when.desc(), IncidentRow.id.desc()).limit(limit + 1)
                )
            )
        return rows[:limit], rows[limit - 1].id if len(rows) > limit else None

    async def holding(self, holds: str) -> IncidentRow | None:
        """The open incident that holds this target, if any."""
        async with self._sessionmaker() as session:
            return await session.scalar(
                select(IncidentRow).where(
                    IncidentRow.holds == holds, IncidentRow.closed_at.is_(None)
                )
            )

    async def watched(self) -> list[IncidentRow]:
        """The open ones, and the closed ones still holding their target."""
        async with self._sessionmaker() as session:
            found = await session.scalars(
                select(IncidentRow).where(
                    or_(IncidentRow.closed_at.is_(None), IncidentRow.holds.is_not(None))
                )
            )
            return list(found)

    async def lately(self, since: datetime, most: int) -> list[IncidentRow]:
        """Open ones and those closed since `since`, newest first."""
        async with self._sessionmaker() as session:
            found = await session.scalars(
                select(IncidentRow)
                .where(or_(IncidentRow.closed_at.is_(None), IncidentRow.closed_at >= since))
                .order_by(IncidentRow.opened_at.desc())
                .limit(most)
            )
            return list(found)

    async def public(self, since: datetime) -> list[IncidentRow]:
        """Those switched on for the status page: the open ones and those closed since `since`."""
        async with self._sessionmaker() as session:
            found = await session.scalars(
                select(IncidentRow).where(
                    IncidentRow.on_status_page.is_(True),
                    or_(IncidentRow.closed_at.is_(None), IncidentRow.closed_at >= since),
                )
            )
            return list(found)

    async def change(self, id: str, values: dict, *lines: IncidentEventRow, **where) -> bool:
        """Set `values` on the incident when every `where` column still holds its value (None
        means NULL); add `lines` only then. False when it changed in between or is gone."""
        query = update(IncidentRow).where(IncidentRow.id == id)
        for name, value in where.items():
            column = getattr(IncidentRow, name)
            query = query.where(column.is_(None) if value is None else column == value)
        async with self._sessionmaker.begin() as session:
            done = (await session.execute(query.values(**values))).rowcount == 1
            if done:
                session.add_all(lines)
        return done

    async def add(self, *lines: IncidentEventRow) -> bool:
        async with self._sessionmaker.begin() as session:
            session.add_all(lines)
        return True

    async def prune(self, now: datetime) -> None:
        """Closed ones older than a year go, and the oldest beyond 5,000; open ones never."""
        async with self._sessionmaker.begin() as session:
            # a closed one still holding a firing target stays, or a new one would open for it
            closed = (IncidentRow.closed_at.is_not(None), IncidentRow.holds.is_(None))
            count = await session.scalar(
                select(func.count()).select_from(IncidentRow).where(*closed)
            )
            gone = IncidentRow.closed_at < now - KEEP
            if count and count > KEEP_MOST:
                oldest = (
                    select(IncidentRow.id)
                    .where(*closed)
                    .order_by(IncidentRow.closed_at)
                    .limit(count - KEEP_MOST)
                )
                gone = or_(gone, IncidentRow.id.in_(oldest))
            old = select(IncidentRow.id).where(*closed, gone)
            ids = list(await session.scalars(old))
            for start in range(0, len(ids), 500):
                chunk = ids[start : start + 500]
                await session.execute(
                    delete(IncidentEventRow).where(IncidentEventRow.incident_id.in_(chunk))
                )
                await session.execute(delete(IncidentRow).where(IncidentRow.id.in_(chunk)))
