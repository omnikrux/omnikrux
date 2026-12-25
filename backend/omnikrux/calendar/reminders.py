"""Reminders through the hub's channels, and the scheduler that sends them.

A reminder is anchored on a task's due date, an event's start or a window's start. Times are
UTC in the database; "09:00" and "day before" are read in the zone the browser reported. Only
the title, the time and a link leave the app (never notes, descriptions or steps)."""

import asyncio
import logging
import re
from datetime import date, datetime, timedelta
from typing import Annotated
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.columns import done_key
from omnikrux.calendar.models import Reminder, Task, Window, utc
from omnikrux.calendar.providers import ProviderError, as_utc
from omnikrux.calendar.status import add_dropped, iso
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.calendar.zones import get_zone, local_to_utc
from omnikrux.security.identity import identity_of

log = logging.getLogger(__name__)
TICK_SECONDS = 30
LATE_AFTER = timedelta(minutes=2)
RESOLVE_SECONDS = 10  # a dead calendar server must not hold back the other reminders
HUB_TRIES = 5  # hub 5xx answers before a reminder is marked failed
DEFAULT_TIME = "09:00"
WHENS = ("day_before", "hour_before", "15_min_before", "at_due", "at")
STOPPED = "OmniKrux stopped while sending this reminder, so it may not have gone out."
GONE = "The event was removed or moved in the calendar."
HUB_FAILED = "The hub kept failing, so this reminder was not sent."
SENDING = "This reminder is being sent right now. Try again in a moment."
HUB_DOWN = "OmniKrux's hub can't be reached, so the channels can't be listed."


def fire_at(
    when: str,
    time: str | None,
    at: datetime | None,
    anchor_day: date | None,
    anchor: datetime | None,
    zone: ZoneInfo,
) -> datetime:
    """When a reminder goes out. `anchor` is a moment (an event or window start), `anchor_day`
    a date (a due date, an all-day event, a freeze) read at `time` in `zone`."""
    if when == "at":
        if at is None:
            raise ValueError("a date and time is needed")
        return as_utc(at)
    clock = time or DEFAULT_TIME
    if when == "day_before":
        day = anchor.astimezone(zone).date() if anchor is not None else anchor_day
        if day is None:
            raise ValueError("an anchor is needed")
        return local_to_utc(day - timedelta(days=1), clock, zone)
    moment = anchor if anchor is not None else None
    if moment is None:
        if anchor_day is None:
            raise ValueError("an anchor is needed")
        moment = local_to_utc(anchor_day, clock, zone)
    moment = as_utc(moment)
    return moment - {"hour_before": timedelta(hours=1), "15_min_before": timedelta(minutes=15)}.get(
        when, timedelta()
    )


class ReminderIn(BaseModel):
    when: str
    time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    at: datetime | None = None
    channels: list[str] | None = Field(default=None, max_length=10)

    @field_validator("when")
    @classmethod
    def _known(cls, value: str) -> str:
        if value not in WHENS:
            raise ValueError("unknown reminder time")
        return value

    @field_validator("at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("a time with a zone is needed")
        return value


class PutIn(BaseModel):
    target_kind: str = Field(pattern="^(task|event|window)$")
    target_key: str = Field(min_length=1, max_length=600)
    reminder: ReminderIn | None = None


def reminder_out(r: Reminder | None) -> dict | None:
    if r is None:
        return None
    return {
        "id": r.id,
        "when": r.when_kind,
        "time": r.time_of_day,
        "at": iso(r.at),
        "channels": r.channels,
        "fire_at": iso(r.fire_at),
        "state": r.state,
        "late": r.late,
        "message": r.message,
        "sent_at": iso(r.sent_at),
    }


async def reminder_of(session: AsyncSession, kind: str, key: str) -> Reminder | None:
    return await session.scalar(
        select(Reminder).where(Reminder.target_kind == kind, Reminder.target_key == key)
    )


class Target:
    def __init__(self, title, link, name, anchor_day=None, anchor=None, when=None):
        self.title, self.link, self.name = title, link, name
        self.anchor_day, self.anchor = anchor_day, anchor
        self.when = when  # shown in the notice; None for a date without a time


async def split_event_key(service, key: str) -> tuple[dict, str, str]:
    """ "<account>/<calendar>/<event>"; a CalDAV calendar id is a URL with slashes, so the
    calendar is the one of that account the rest starts with."""
    account_id, _, rest = key.partition("/")
    account = await service.account_named(account_id)
    provider = service.provider(account)
    for info in service._known.get(account_id) or await provider.calendars():
        if rest.startswith(info.id + "/"):
            return account, info.id, rest[len(info.id) + 1 :]
    raise ProviderError("not_found", "This event is no longer in the calendar.")


async def resolve(state, session: AsyncSession, kind: str, key: str) -> Target:
    if kind == "task":
        task = await session.get(Task, key)
        if task is None:
            raise fail(404, "not_found", "That task no longer exists.")
        return Target(
            task.title, f"/#/calendar/task/{task.id}", task.title, anchor_day=task.due_date
        )
    if kind == "window":
        window = await session.get(Window, key)
        if window is None:
            raise fail(404, "not_found", "That window no longer exists.")
        link = f"/#/calendar/window/{window.id}"
        if window.kind != "maintenance":
            return Target(window.title, link, window.title, anchor_day=window.start_date)
        starts = utc(window.starts_at)
        return Target(window.title, link, window.title, anchor=starts, when=iso(starts))
    service = state.events
    try:
        account, calendar_id, event_id = await split_event_key(service, key)
        provider = service.provider(account)
        name = await service.calendar_name(provider, account["id"], calendar_id)
        event = await provider.get_event(calendar_id, event_id)
    except ProviderError as exc:
        raise fail(404 if exc.code == "not_found" else 502, exc.code, exc.message) from None
    if event is None:
        raise fail(404, "not_found", "This event is no longer in the calendar.")
    day = event.start
    if not event.all_day:
        day = event.start.astimezone(await get_zone(session)).date()
    link = f"/#/calendar/event/{quote(key, safe='')}?day={day.isoformat()}"
    if event.all_day:
        return Target(event.title, link, name, anchor_day=event.start)
    return Target(event.title, link, name, anchor=event.start, when=iso(event.start))


def clean(text: str) -> str:
    """A title fit for a notification channel: no control characters or line breaks, at most 200."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", text).strip()[:200]


def notice_title(target: Target, now: datetime, zone: ZoneInfo) -> str:
    """The notice's title: for a start with a time, how long to go ("starts in 15 min") or the
    start in 24-hour time in the person's zone."""
    if target.anchor is None:
        return target.title
    minutes = round((target.anchor - now).total_seconds() / 60)
    if minutes < -3:  # a notice that came late must not say "now"
        return f"{target.title} started {-minutes} min ago"
    if minutes < 1:
        return f"{target.title} starts now"
    if minutes < 90:
        return f"{target.title} starts in {minutes} min"
    local = target.anchor.astimezone(zone)
    day = (
        "" if local.date() == now.astimezone(zone).date() else f"{local:%a} {local.day} {local:%b} "
    )
    return f"{target.title} starts {day}at {local:%H:%M}"


def when_of(r: Reminder, target: Target, zone: ZoneInfo) -> datetime:
    return fire_at(r.when_kind, r.time_of_day, utc(r.at), target.anchor_day, target.anchor, zone)


router = APIRouter()


async def in_reach(request: Request, kind: str, key: str) -> None:
    """An event's reminder only for a person who may use the event's account."""
    if kind == "event":
        try:
            await request.app.state.events.account_named(
                key.partition("/")[0], identity_of(request)
            )
        except ProviderError as exc:
            raise fail(404 if exc.code == "not_found" else 502, exc.code, exc.message) from None


@router.get("/reminders")
async def read_reminder(
    request: Request,
    session: Session,
    target_kind: Annotated[str, Query(pattern="^(task|event|window)$")],
    target_key: Annotated[str, Query(min_length=1, max_length=600)],
) -> dict | None:
    await in_reach(request, target_kind, target_key)
    return reminder_out(await reminder_of(session, target_kind, target_key))


async def check_when(state, session: AsyncSession, new: ReminderIn, anchor_day, anchor) -> datetime:
    """When `new` would go out, or the 422 that says why it can't."""
    if new.when != "at" and anchor is None and anchor_day is None:
        raise fail(422, "needs_due_date", "Set a due date first, or pick a date and time.")
    if new.when == "at" and new.at is None:
        raise fail(422, "needs_time", "Pick a date and time.")
    when = fire_at(new.when, new.time, new.at, anchor_day, anchor, await get_zone(session))
    if when <= state.clock():
        raise fail(422, "in_the_past", "That time has already passed.")
    return when


class CheckIn(BaseModel):
    reminder: ReminderIn
    due_date: date | None = None


@router.post("/reminders/check", status_code=204)
async def check_task_reminder(body: CheckIn, request: Request, session: Session) -> None:
    """Lets a task form learn before anything is saved that its reminder would be refused."""
    await check_when(request.app.state, session, body.reminder, body.due_date, None)


@router.put("/reminders")
async def put_reminder(body: PutIn, request: Request, session: Session) -> dict | None:
    state = request.app.state
    await in_reach(request, body.target_kind, body.target_key)
    target = await resolve(state, session, body.target_kind, body.target_key)
    existing = await reminder_of(session, body.target_kind, body.target_key)
    if existing is not None and existing.state == "sending":
        raise fail(409, "sending", SENDING)
    new = body.reminder
    if new is not None:
        when = await check_when(state, session, new, target.anchor_day, target.anchor)

    async def work() -> dict | None:
        if new is None:
            if existing is not None:
                await session.delete(existing)
            return None
        values = {
            "when_kind": new.when,
            "time_of_day": new.time,
            "at": as_utc(new.at) if new.at else None,
            "channels": new.channels,
            "fire_at": when,
            "state": "pending",
            "late": False,
            "message": None,
            "sent_at": None,
            "seen": False,
        }
        if existing is None:
            row = Reminder(
                id=new_id("r"), target_kind=body.target_kind, target_key=body.target_key, **values
            )
            session.add(row)
        else:
            # the scheduler may have claimed it since it was read: never overwrite "sending"
            done = await session.execute(
                update(Reminder)
                .where(Reminder.id == existing.id, Reminder.state != "sending")
                .values(**values)
            )
            if done.rowcount == 0:
                raise fail(409, "sending", SENDING)
            row = existing
        await session.flush()
        await session.refresh(row)
        return reminder_out(row)

    async def audited() -> dict | None:
        return await run_audited(
            request,
            session,
            "calendar_reminder_set",
            "reminder",
            target.name,
            None if new else {"cleared": True},
            work,
        )

    try:
        return await audited()
    except IntegrityError:
        # a twin request inserted the reminder first: change that one instead
        existing = await reminder_of(session, body.target_kind, body.target_key)
        return await audited()


@router.post("/reminders/{reminder_id}/seen", status_code=204)
async def seen(reminder_id: str, request: Request, session: Session) -> None:
    r = await session.get(Reminder, reminder_id)
    if r is not None:
        await in_reach(request, r.target_kind, r.target_key)
    await session.execute(update(Reminder).where(Reminder.id == reminder_id).values(seen=True))
    await session.commit()


@router.get("/channels")
async def channels(request: Request) -> dict:
    try:
        return await request.app.state.hub.call("GET", "/internal/channels")
    except (HubUnreachable, HubAnswered):
        raise fail(502, "hub_unreachable", HUB_DOWN) from None


async def on_task_changed(state, session: AsyncSession, task: Task) -> None:
    """A task's reminder follows its due date, and ends when the task is done. A finished key date
    task also decides its date."""
    from omnikrux.calendar import key_dates  # imports this module for fire_at

    await key_dates.settle(session, task)
    r = await reminder_of(session, "task", task.id)
    if r is None or r.state != "pending":
        return
    if task.lane == await done_key(session):
        r.state, r.message = "cancelled", "The task is done."
    elif r.when_kind != "at":
        if task.due_date is None:
            r.state, r.message = "cancelled", "The due date was removed."
        else:
            moved = fire_at(
                r.when_kind, r.time_of_day, None, task.due_date, None, await get_zone(session)
            )
            if moved != r.fire_at and moved <= state.clock():
                r.state, r.message = "cancelled", "The new date has already passed."
            else:
                r.fire_at = moved


async def recompute(state, session: AsyncSession) -> None:
    """Pending task and window reminders from their targets' dates (no commit)."""
    zone = await get_zone(session)
    rows = (
        await session.scalars(
            select(Reminder).where(
                Reminder.state == "pending",
                Reminder.when_kind != "at",
                Reminder.target_kind.in_(("task", "window")),
            )
        )
    ).all()
    for r in rows:
        try:
            moved = when_of(r, await resolve(state, session, r.target_kind, r.target_key), zone)
            if moved <= state.clock():  # as on_task_changed: a time already gone is not fired late
                r.state, r.message = "cancelled", "The new date has already passed."
            else:
                r.fire_at = moved
        except Exception:  # noqa: BLE001 - the target is gone; leave the reminder as it was
            log.info("Could not recompute reminder %s", r.id)


async def recompute_pending(state, session: AsyncSession) -> None:
    """A zone change moves what "09:00" means."""
    await recompute(state, session)
    await session.commit()


async def forget(session: AsyncSession, account_id: str) -> int:
    where = (Reminder.target_kind == "event", Reminder.target_key.startswith(f"{account_id}/"))
    count = await session.scalar(select(func.count()).select_from(Reminder).where(*where)) or 0
    if count:
        await session.execute(delete(Reminder).where(*where))
        word = "reminder" if count == 1 else "reminders"
        await add_dropped(session, f"Removed with the account: {count} {word}")
    return count


class Scheduler:
    def __init__(self, state) -> None:
        self._state = state
        self._hub_failures: dict[str, int] = {}
        self._slow: set[str] = set()  # accounts that did not answer in this tick

    async def recover(self) -> None:
        """A reminder left "sending" by a stop may or may not have gone out: say so, never resend."""
        async with self._state.sessionmaker() as session:
            await session.execute(
                update(Reminder)
                .where(Reminder.state == "sending")
                .values(state="failed", message=STOPPED)
            )
            await session.commit()

    async def run(self) -> None:
        await self.recover()
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("Calendar scheduler tick failed")
            await asyncio.sleep(TICK_SECONDS)

    async def tick(self) -> None:
        state = self._state
        moment = state.clock()
        from omnikrux.calendar import checklists, key_dates  # both import this module for fire_at

        try:
            await checklists.run_due(state, moment)
        except Exception:
            log.exception("Recurring checklists failed")
        try:
            await key_dates.run_due(state, moment)
        except Exception:
            log.exception("Key dates failed")
        async with state.sessionmaker() as session:
            due = (
                await session.scalars(
                    select(Reminder)
                    .where(Reminder.state == "pending", Reminder.fire_at <= moment)
                    .order_by(Reminder.fire_at)
                )
            ).all()
            # ones that need no calendar server first: a hanging server cannot hold them back
            due = sorted(due, key=lambda r: r.target_kind == "event")
            names: dict[str, str] | None = None
            self._slow.clear()
            for r in due:
                names = await self._send(session, r, moment, names)

    async def _target(self, session: AsyncSession, r: Reminder, zone: ZoneInfo):
        """The reminder's target now, a reason it should not go out, and a new time when the
        event moved."""
        state = self._state
        if r.target_kind == "event":
            account = r.target_key.split("/")[0]
            try:
                if account in self._slow:  # one wait per slow account, not one per reminder
                    raise TimeoutError
                target = await asyncio.wait_for(
                    resolve(state, session, "event", r.target_key), RESOLVE_SECONDS
                )
            except Exception as exc:  # noqa: BLE001 - a provider problem: fire on the stored time
                if not isinstance(exc, HTTPException):
                    self._slow.add(account)
                gone = getattr(exc, "status_code", None) == 404
                if gone:
                    return None, GONE, None
                return (
                    Target(
                        "Event reminder", f"/#/calendar/event/{quote(r.target_key, safe='')}", ""
                    ),
                    None,
                    None,
                )
            if r.when_kind != "at":
                moved = when_of(r, target, zone)
                if moved != utc(r.fire_at) and moved > state.clock():
                    return None, "", moved
            return target, None, None
        if r.target_kind == "task":
            task = await session.get(Task, r.target_key)
            if task is not None and task.lane == await done_key(session):
                return None, "The task is done.", None
        try:
            return await resolve(state, session, r.target_kind, r.target_key), None, None
        except Exception:  # noqa: BLE001 - deleted since
            return None, "This item was removed.", None

    async def _claim(self, session: AsyncSession, r: Reminder, seen, **values) -> bool:
        """Change the row only if it is still pending for the time that was read: a person's
        edit in the meantime wins."""
        done = await session.execute(
            update(Reminder)
            .where(Reminder.id == r.id, Reminder.state == "pending", Reminder.fire_at == seen)
            .values(**values)
        )
        await session.commit()
        if done.rowcount == 0:
            return False
        await session.refresh(r)
        return True

    async def _finish(self, session: AsyncSession, r: Reminder) -> None:
        """Save how the send ended; if that fails say so in a fresh session, never stay "sending"."""
        rid = r.id
        for _ in range(3):
            try:
                await session.commit()
                return
            except Exception:
                log.exception("Could not save the outcome of reminder %s", r.id)
                await session.rollback()
        async with self._state.sessionmaker() as fresh:
            await fresh.execute(
                update(Reminder)
                .where(Reminder.id == rid, Reminder.state == "sending")
                .values(state="failed", message=STOPPED)
            )
            await fresh.commit()
        raise RuntimeError("reminder outcome not saved")  # rows of this tick are stale: next tick

    async def _send(self, session, r: Reminder, moment: datetime, names) -> dict | None:
        state = self._state
        seen = r.fire_at
        zone = await get_zone(session)
        target, reason, moved = await self._target(session, r, zone)
        if target is None:
            if moved is not None:
                await self._claim(session, r, seen, fire_at=moved)
            elif reason:
                await self._claim(session, r, seen, state="cancelled", message=reason)
            return names
        late = moment - utc(seen) > LATE_AFTER
        if not await self._claim(session, r, seen, state="sending", late=late):
            return names
        body = {
            "app": "calendar",
            "title": clean(notice_title(target, moment, zone)),
            "when": target.when,  # kept for the stored notice: "in 15 min" is stale in the bell
            "link": target.link,
            "level": "info",
            "channels": r.channels,
            "bell_only": r.channels == [],  # every channel unticked: not even the default one
            "late": late,
        }
        if r.target_kind == "event":  # in the bell only for people who may use the account
            body["account"] = r.target_key.partition("/")[0]
        try:
            answer = await state.hub.call("POST", "/internal/notify", body)
        except HubUnreachable as exc:
            # Only a refused connection is certain not to have reached the hub; anything else may have been sent.
            if str(exc) == "ClientConnectorError":
                r.state = "pending"
            else:
                r.state, r.message = "failed", STOPPED
        except HubAnswered as exc:
            if exc.status >= 500:
                # the hub may add a notice before it fails, so the retries are limited
                tries = self._hub_failures[r.id] = self._hub_failures.get(r.id, 0) + 1
                if tries >= HUB_TRIES:
                    r.state, r.message = "failed", HUB_FAILED
                else:
                    r.state = "pending"
            else:
                detail = exc.detail if isinstance(exc.detail, dict) else {}
                r.state, r.message = "failed", str(detail.get("message") or "The hub refused it.")
        except Exception:
            log.exception("Reminder %s: the hub's answer could not be read", r.id)
            r.state, r.message = "failed", STOPPED
        else:
            bad = [x for x in answer.get("results", []) if not x.get("ok")]
            if bad:
                names = names if names is not None else await self._channel_names()
                r.state = "failed"
                r.message = "; ".join(_describe(x, names) for x in bad)
            else:
                r.state = "sent"
            if r.state == "sent" or bad:
                r.sent_at = moment
        if r.state != "pending":
            self._hub_failures.pop(r.id, None)
        await self._finish(session, r)
        return names

    async def _channel_names(self) -> dict[str, str]:
        try:
            answer = await self._state.hub.call("GET", "/internal/channels")
        except (HubUnreachable, HubAnswered):
            return {}
        return {c["id"]: c["name"] for c in answer.get("channels", [])}


def _describe(result: dict, names: dict[str, str]) -> str:
    name = names.get(result.get("channel_id", ""), "")
    label = f"{result.get('kind', 'channel')} {name}".strip()
    return f"{label}: {result.get('message') or 'not delivered'}"
