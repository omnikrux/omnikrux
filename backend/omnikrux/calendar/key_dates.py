"""Renewals and key dates (C19): a date, how it repeats, how many days of notice it needs and who
owns it. 14 days before the last day to act a task for that owner is made, once per occurrence
(`calendar_key_date_runs` has the occurrence in its key, so a restart or a second worker cannot
make another). Finishing the task keeps the contract and moves a repeating date on; "Cancelled"
stops it. Amounts and notes never go into audit records."""

import logging
from datetime import date, datetime, timedelta
from datetime import date as Day
from typing import Literal
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.exc import StaleDataError

from omnikrux import team
from omnikrux.audit.store import AuditUnavailable, no_audit_message
from omnikrux.calendar.audit import begin_as, run_audited
from omnikrux.calendar.columns import done_key, first_key
from omnikrux.calendar.models import KeyDate, KeyDateRun, Reminder, Task, now
from omnikrux.calendar.reminders import fire_at, on_task_changed
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.calendar.zones import get_zone, today
from omnikrux.security.identity import can, identity_of

log = logging.getLogger(__name__)
router = APIRouter()
internal = APIRouter(prefix="/internal")
AHEAD = timedelta(days=14)  # the task is made this long before the last day to act
DONE_DAYS = 14  # a finished task stays in the owner's work this long
MOST = 50
SOURCE = "monitoring"  # the one app the hub lets call /managed-dates (RELAY_ALLOWED), so never from the body
MOST_MANAGED = 200


class KeyDateIn(BaseModel):
    name: str = Field(min_length=1, max_length=140)
    date: date
    repeats: Literal["never", "monthly", "yearly"] = "never"
    notice_days: int = Field(default=0, ge=0, le=730)
    owner_id: str | None = Field(default=None, max_length=64)  # None on a change: keep
    amount: str = Field(default="", max_length=100)
    link: str = Field(default="", max_length=2000)
    note: str = Field(default="", max_length=2000)
    version: int | None = None


class DecideIn(BaseModel):
    task_id: str
    answer: Literal["kept", "cancelled"]


def last_day(row: KeyDate) -> date:
    return row.date - timedelta(days=row.notice_days)


def task_title(row: KeyDate) -> str:
    last = last_day(row)
    return f"Decide: keep or cancel {row.name}, last day {last.day} {last:%B %Y}"


def out(row: KeyDate, task_id: str | None) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "date": row.date.isoformat(),
        "repeats": row.repeats,
        "notice_days": row.notice_days,
        "last_day": last_day(row).isoformat(),
        "owner": {"id": row.owner_id, "name": row.owner},
        "amount": row.amount,
        "link": row.link,
        "note": row.note,
        "state": row.state,
        "managed": row.source is not None,  # its name, date and link are kept by another app
        "task": {"id": task_id} if task_id else None,
        "version": row.version,
    }


def changed():
    return fail(
        409,
        "changed",
        "This key date was changed somewhere else since you opened it. Close it and open it again.",
    )


async def find(session: AsyncSession, key_date_id: str) -> KeyDate:
    row = await session.get(KeyDate, key_date_id)
    if row is None:
        raise fail(404, "not_found", "That key date no longer exists.")
    return row


async def open_runs(session: AsyncSession, **where) -> list[KeyDateRun]:
    query = select(KeyDateRun).filter_by(settled=False, **where)
    return list((await session.scalars(query)).all())


async def open_for_tasks(session: AsyncSession, task_ids: list[str]) -> dict[str, dict]:
    """By task id: the key date a task still waits to decide."""
    query = (
        select(KeyDateRun.task_id, KeyDate.id, KeyDate.name)
        .join(KeyDate, KeyDate.id == KeyDateRun.key_date_id)
        .where(KeyDateRun.settled.is_(False), KeyDateRun.task_id.in_(task_ids))
    )
    return {t: {"id": i, "name": n} for t, i, n in (await session.execute(query)).all()}


async def settle(session: AsyncSession, task: Task, cancelled: bool = False) -> None:
    """A finished key date task decides its occurrence, once: reopening it changes nothing."""
    from omnikrux.calendar.checklists import _day_in, _shift  # imports tasks, which imports this

    runs = await open_runs(session, task_id=task.id)
    if not runs or task.lane != await done_key(session):
        return
    for run in runs:
        run.settled = True
        row = await session.get(KeyDate, run.key_date_id)
        if row is None or row.date != run.occurrence:
            continue
        if cancelled:
            row.state = "cancelled"
        elif row.repeats == "never":
            row.state = "done"
        else:
            step = 1 if row.repeats == "monthly" else 12
            year, month = _shift(row.date.year, row.date.month, step)
            row.date = _day_in(year, month, row.day)  # 31 January, 28 February, 31 March


async def _remind(session: AsyncSession, task: Task, moment: datetime) -> None:
    when = fire_at("day_before", "09:00", None, task.due_date, None, await get_zone(session))
    late = when <= moment  # its usual time has gone: remind now instead of never
    session.add(
        Reminder(
            id=new_id("r"),
            target_kind="task",
            target_key=task.id,
            when_kind="at" if late else "day_before",
            time_of_day=None if late else "09:00",
            at=moment if late else None,
            fire_at=moment if late else when,
            state="pending",
        )
    )


async def run_due(state, moment: datetime) -> int:
    """Make the tasks that are due, and settle any finished some other way (a board column was
    removed). Returns how many tasks were made."""
    from omnikrux.calendar.tasks import end_of  # tasks imports this module

    made = 0
    async with state.sessionmaker() as session:
        for run in await open_runs(session):
            if task := await session.get(Task, run.task_id):
                await settle(session, task)
        await session.commit()
        day = today(moment, await get_zone(session))
        query = select(KeyDate.id).where(KeyDate.state == "active")
        for key_date_id in (await session.scalars(query)).all():
            row = await session.get(KeyDate, key_date_id)  # fresh: a rollback expires rows
            if row is None or day < last_day(row) - AHEAD:
                continue
            if await session.get(KeyDateRun, (row.id, row.date)) is not None:
                continue
            title = task_title(row)
            try:
                record = await begin_as(
                    state.audit, "scheduler", "calendar_task_add", "task", title
                )
            except AuditUnavailable:
                log.warning("Key date task not made: the audit record could not be written")
                continue
            try:
                first = await first_key(session)
                task = Task(
                    id=new_id("t"),
                    title=title,
                    lane=first,
                    position=await end_of(session, first),
                    due_date=last_day(row),
                    owner_id=row.owner_id,
                    owner=row.owner,
                )
                session.add(KeyDateRun(key_date_id=row.id, occurrence=row.date, task_id=task.id))
                session.add(task)
                row.updated_at = now()  # refused if the date was changed or deleted meanwhile
                await _remind(session, task, moment)
                await session.commit()
            except (IntegrityError, StaleDataError):  # another worker made it first
                await session.rollback()
                await state.audit.finish(record, "failed", "The task was already made.")
                continue
            except Exception:
                await session.rollback()
                await state.audit.finish(record, "failed", "The task could not be made.")
                log.exception("Key date %s: the task could not be made", key_date_id)
                continue  # one broken date must not stop the others
            await state.audit.finish(record, "succeeded", None)
            made += 1
    return made


async def _fill(state, row: KeyDate, body: KeyDateIn) -> None:
    name, link = body.name.strip(), body.link.strip()
    if not name:
        raise fail(422, "blank_name", "Give the key date a name.")
    if not date(2000, 1, 1) <= body.date <= date(2100, 12, 31):
        raise fail(422, "bad_date", "Pick a date between 2000 and 2100.")
    try:
        parts = urlsplit(link)
        ok = (
            not link
            or link == row.link
            or (parts.scheme in ("http", "https") and bool(parts.netloc))
        )
    except ValueError:  # http://[abc
        ok = False
    if not ok:
        raise fail(422, "bad_link", "A link starts with http:// or https://.")
    if body.owner_id and body.owner_id != row.owner_id:
        row.owner_id, row.owner = await team.resolve(state.hub, body.owner_id)
    if not row.owner_id:
        raise fail(422, "no_owner", "Pick who owns this date.")
    if row.date != body.date:
        row.day = body.date.day
    row.name, row.date, row.repeats = name, body.date, body.repeats
    row.notice_days, row.amount = body.notice_days, body.amount.strip()
    row.link, row.note = link, body.note.strip()


async def _answer(session: AsyncSession, row: KeyDate) -> dict:
    runs = await open_runs(session, key_date_id=row.id)
    return out(row, runs[0].task_id if runs else None)


@router.get("/key-dates")
async def list_key_dates(session: Session) -> list[dict]:
    """By the last day to act; the ones that are done or cancelled come after."""
    rows = list((await session.scalars(select(KeyDate))).all())
    rows.sort(key=lambda r: (r.state != "active", last_day(r), r.name.lower(), r.id))
    tasks = {r.key_date_id: r.task_id for r in await open_runs(session)}
    return [out(r, tasks.get(r.id)) for r in rows]


@router.post("/key-dates")
async def create_key_date(body: KeyDateIn, request: Request, session: Session) -> dict:
    state = request.app.state
    row = KeyDate(id=new_id("k"), state="active")
    await _fill(state, row, body)
    if row.repeats != "never":  # a start far back would need one "Kept" for every missed time
        from omnikrux.calendar.checklists import _day_in, _shift

        step, day = (
            (1 if row.repeats == "monthly" else 12),
            today(state.clock(), await get_zone(session)),
        )
        while row.date < day:
            year, month = _shift(row.date.year, row.date.month, step)
            row.date = _day_in(year, month, row.day)

    async def work() -> None:
        session.add(row)

    await run_audited(request, session, "calendar_key_date_add", "key_date", row.name, None, work)
    await run_due(state, state.clock())
    await session.refresh(row)  # making the task gave it a new version
    return await _answer(session, row)


@router.put("/key-dates/{key_date_id}")
async def change_key_date(
    key_date_id: str, body: KeyDateIn, request: Request, session: Session
) -> dict:
    state = request.app.state
    row = await find(session, key_date_id)
    if body.version is not None and body.version != row.version:
        raise changed()
    if row.source:  # owner, notice, amount and note are theirs; the rest stays as the app set it
        kept = {k: getattr(row, k) for k in ("name", "date", "repeats", "link")}
        body = body.model_copy(update=kept)
    before, was_due = (row.date, row.repeats), last_day(row)
    await _fill(state, row, body)

    async def work() -> None:
        row.updated_at = now()  # always a new version, so the next stale save is refused
        if (row.date, row.repeats) != before:
            row.state = "active"
            # an earlier decision about the new date no longer stands
            await session.execute(
                delete(KeyDateRun).where(
                    KeyDateRun.key_date_id == row.id,
                    KeyDateRun.occurrence == row.date,
                    KeyDateRun.settled.is_(True),
                )
            )
        for run in await open_runs(session, key_date_id=row.id):
            run.occurrence = row.date  # the open task stays this date's task
            if task := await session.get(Task, run.task_id):
                task.title, task.due_date = task_title(row), last_day(row)
                task.owner_id, task.owner, task.updated_at = row.owner_id, row.owner, now()
                await session.flush()
                if last_day(row) == was_due:
                    await on_task_changed(state, session, task)
                    continue
                # a new last day: its reminder starts again, also when the old one was sent
                await session.execute(
                    delete(Reminder).where(
                        Reminder.target_kind == "task", Reminder.target_key == task.id
                    )
                )
                await _remind(session, task, state.clock())

    try:
        await run_audited(
            request, session, "calendar_key_date_change", "key_date", row.name, None, work
        )
    except StaleDataError:
        raise changed() from None
    await run_due(state, state.clock())
    await session.refresh(row)
    return await _answer(session, row)


@router.post("/key-dates/{key_date_id}/decide")
async def decide(key_date_id: str, body: DecideIn, request: Request, session: Session) -> dict:
    """Kept or Cancelled: finishes the task and moves the date on, or stops it."""
    from omnikrux.calendar.tasks import end_of

    state = request.app.state
    row = await find(session, key_date_id)
    runs = await open_runs(session, key_date_id=row.id, task_id=body.task_id)
    task = await session.get(Task, body.task_id)
    if not runs or task is None:
        raise fail(409, "decided", "This was already decided. Close it and open it again.")

    async def work() -> None:
        done = await done_key(session)
        task.position, task.lane = await end_of(session, done), done
        task.updated_at = now()
        await session.flush()
        await settle(session, task, cancelled=body.answer == "cancelled")
        await on_task_changed(state, session, task)

    try:
        await run_audited(
            request,
            session,
            "calendar_key_date_change",
            "key_date",
            row.name,
            {"answer": body.answer},
            work,
        )
    except StaleDataError:
        raise changed() from None
    return await _answer(session, row)


async def drop(session: AsyncSession, row: KeyDate) -> None:
    for run in await open_runs(session, key_date_id=row.id):
        await session.execute(
            delete(Reminder).where(
                Reminder.target_kind == "task", Reminder.target_key == run.task_id
            )
        )
        if task := await session.get(Task, run.task_id):
            await session.delete(task)
    await session.execute(delete(KeyDateRun).where(KeyDateRun.key_date_id == row.id))
    await session.delete(row)


@router.delete("/key-dates/{key_date_id}", status_code=204)
async def delete_key_date(key_date_id: str, request: Request, session: Session) -> None:
    """With its open task and that task's reminder; finished tasks stay on the board."""
    row = await find(session, key_date_id)

    async def work() -> None:
        await drop(session, row)

    try:
        await run_audited(
            request, session, "calendar_key_date_remove", "key_date", row.name, None, work
        )
    except StaleDataError:
        raise changed() from None


class ManagedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=140)
    date: Day | None = None  # none: remove it
    owner_id: str | None = Field(default=None, max_length=64)  # none: keep the owner it has
    link: str = Field(default="", max_length=200)


class ManagedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[ManagedItem] = Field(max_length=MOST_MANAGED)


async def _renew(state, session: AsyncSession, row: KeyDate, item: ManagedItem) -> None:
    """The date moved: the open task for the old date is closed as renewed, the date moves on."""
    from omnikrux.calendar.tasks import end_of  # tasks imports this module

    done = await done_key(session)
    for run in await open_runs(session, key_date_id=row.id):
        run.settled = True
        if task := await session.get(Task, run.task_id):
            task.lane, task.position = done, await end_of(session, done)
            task.notes = f"Renewed\n{task.notes}".strip()
            task.updated_at = now()
            await session.flush()
            await on_task_changed(state, session, task)
    # an earlier decision about the new date no longer stands
    await session.execute(
        delete(KeyDateRun).where(
            KeyDateRun.key_date_id == row.id,
            KeyDateRun.occurrence == item.date,
            KeyDateRun.settled.is_(True),
        )
    )
    row.date, row.day, row.state = item.date, item.date.day, "active"


@internal.post("/managed-dates")
async def managed_dates(body: ManagedIn, request: Request) -> dict:
    """X231: Monitoring keeps a certificate's end date here (hub relay, only Monitoring). It
    makes, moves or removes only the key dates it made itself. A person who calls (Monitoring
    checks the right on a save) needs Operator in Calendar; Monitoring alone has no person.
    Answers the `source_id`s that were saved, so a missing one is tried again."""
    state, who = request.app.state, identity_of(request)
    if who is not None and (who.kind == "assistant" or not can(who, "calendar", "operator")):
        raise fail(
            403,
            "operator_needed",
            "Putting a date in Calendar needs the Operator role in Calendar. Ask someone who has it.",
        )
    ids = [i.source_id for i in body.items]
    async with state.sessionmaker() as session:
        query = select(KeyDate).where(KeyDate.source == SOURCE, KeyDate.source_id.in_(ids))
        have = {r.source_id: r for r in (await session.scalars(query)).all()}
        todo, saved, owners = [], [], {}
        for item in body.items:
            row = have.get(item.source_id)
            if item.date is None:
                todo.append((item, row))  # nothing there is also done
            elif not date(2000, 1, 1) <= item.date <= date(2100, 12, 31):
                continue
            elif row is None and not item.owner_id:  # a person deleted it here: it stays gone
                saved.append(item.source_id)
            else:
                # asked before the audit record, so a gone owner saves nothing and records nothing
                if item.owner_id and (row is None or item.owner_id != row.owner_id):
                    try:
                        owners[item.source_id] = await team.resolve(state.hub, item.owner_id)
                    except HTTPException as exc:
                        if exc.status_code != 422:
                            raise
                        continue  # one gone owner must not hold back the others
                todo.append((item, row))
        if not todo:
            return {"saved": saved}
        try:
            record = await begin_as(
                state.audit,
                SOURCE,
                "calendar_key_date_sync",
                "key_date",
                "Certificate dates",
                {"count": len(todo)},
            )
        except AuditUnavailable as exc:
            raise fail(503, "audit_unavailable", no_audit_message(exc)) from None
        try:
            for item, row in todo:
                if item.date is None:
                    if row is not None:
                        await drop(session, row)
                elif row is None:
                    owner_id, owner = owners[item.source_id]
                    session.add(
                        KeyDate(
                            id=new_id("k"), name=item.name, date=item.date, day=item.date.day,
                            repeats="never", notice_days=14, owner_id=owner_id, owner=owner,
                            amount="", link=item.link, note="", state="active",
                            source=SOURCE, source_id=item.source_id,
                        )
                    )  # fmt: skip
                else:
                    if item.source_id in owners:
                        row.owner_id, row.owner = owners[item.source_id]
                    if item.date != row.date:
                        await _renew(state, session, row, item)
                    row.name, row.link = item.name, item.link
                    row.updated_at = now()
                saved.append(item.source_id)
            await session.commit()
        except StaleDataError:
            await session.rollback()
            await state.audit.finish(record, "failed", "A key date was changed meanwhile.")
            raise changed() from None
        except Exception:
            await session.rollback()
            await state.audit.finish(record, "failed", "The dates could not be saved.")
            raise
    await state.audit.finish(record, "succeeded", None)
    await run_due(state, state.clock())
    return {"saved": saved}


@internal.get("/hub/work")
async def hub_work(request: Request) -> dict:
    """The signed-in person's own tasks, open or finished in the last 14 days, for Today."""
    who = identity_of(request)
    if not can(who, "calendar", "viewer"):
        return {"items": [], "partial": []}
    state = request.app.state
    since = (state.clock() - timedelta(days=DONE_DAYS)).replace(tzinfo=None)
    async with state.sessionmaker() as session:
        done = await done_key(session)
        query = select(Task).where(
            Task.owner_id == who.person, (Task.lane != done) | (Task.updated_at >= since)
        )
        rows = list((await session.scalars(query)).all())
    rows.sort(key=lambda t: (t.lane == done, t.due_date or date.max, t.id))
    items = [
        {
            "id": f"task:{t.id}",
            "app": "calendar",
            "title": t.title[:200] or "Untitled task",
            "detail": t.label and t.label[:300],
            "due": t.due_date and t.due_date.isoformat(),
            "state": "done" if t.lane == done else "open",
            "owner": {"id": t.owner_id, "name": (t.owner or "Unnamed person")[:200]},
            "mine": True,
            "link": f"#/calendar/task/{quote(t.id, safe='')}",
        }
        for t in rows[:MOST]
    ]
    why = f"Only the first {MOST} of {len(rows)} are shown."
    return {
        "items": items,
        "partial": [{"name": "Calendar", "why": why}] if len(rows) > MOST else [],
    }
