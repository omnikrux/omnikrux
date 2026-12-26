"""A person's own calendar file for their phone (C21): their open tasks with a due date, their
on-call shifts, their days off and the Team calendar. Titles and times only: never notes, steps,
places, guests, other people's names, or an id that opens something else. Outside calendars are
left out: the phone has them already."""

import hashlib
from datetime import UTC, datetime, timedelta

from icalendar import Calendar, Event
from sqlalchemy import select

from omnikrux.calendar.columns import done_key
from omnikrux.calendar.evidence import approved_off
from omnikrux.calendar.hub_share import on_call_pieces
from omnikrux.calendar.models import Pto, Shift, Task
from omnikrux.calendar.providers.team import TEAM, TEAM_ID
from omnikrux.calendar.time_off import record_of
from omnikrux.calendar.zones import get_zone

PARTS = ("tasks", "oncall", "daysoff", "team")
BEFORE, AHEAD = timedelta(days=30), timedelta(days=365)
DAYS_OFF = {"vacation": "Vacation", "national": "Public holiday", "sick": "Sick day"}


def _uid(kind: str, key: str) -> str:
    """Stable per item, so a change moves the event on the phone; the id itself is not shown."""
    return hashlib.sha256(f"{kind}:{key}".encode()).hexdigest()[:32] + "@omnikrux"


def _event(cal: Calendar, uid: str, title: str, start, end, stamp: datetime) -> None:
    e = Event()
    e.add("uid", uid)
    e.add("dtstamp", stamp)
    e.add("summary", title)  # the library folds and escapes commas, line breaks and the rest
    e.add("dtstart", start)
    e.add("dtend", end)
    cal.add_component(e)


async def build(state, person: str, parts: list[str]) -> str:
    now = state.clock().astimezone(UTC)
    first, last = now - BEFORE, now + AHEAD
    cal = Calendar()
    cal.add("prodid", "-//OmniKrux//Calendar//EN")
    cal.add("version", "2.0")
    cal.add("x-wr-calname", "OmniKrux")
    cal.add("refresh-interval", timedelta(hours=1), parameters={"VALUE": "DURATION"})
    cal.add("x-published-ttl", "PT1H")
    async with state.sessionmaker() as session:
        zone = await get_zone(session)
        today = now.astimezone(zone).date()
        if "tasks" in parts:
            done = await done_key(session)
            for t in await session.scalars(
                select(Task).where(
                    Task.owner_id == person,
                    Task.lane != done,
                    Task.due_date >= (first.astimezone(zone).date()),
                    Task.due_date <= today + AHEAD,
                )
            ):
                day = t.due_date
                _event(cal, _uid("task", t.id), t.title, day, day + timedelta(days=1), now)
        me = await record_of(session, person)
        if me is not None and "oncall" in parts:
            naive = (first.replace(tzinfo=None), last.replace(tzinfo=None))
            rows = list(
                await session.scalars(
                    select(Shift).where(Shift.starts_at < naive[1], Shift.ends_at > naive[0])
                )
            )
            off = await approved_off(session, first, zone)
            for role in {r.role for r in rows}:
                mine = [r for r in rows if r.role == role]
                for win, lo, hi in on_call_pieces(mine, first, last, off):
                    if win.person_id == me.id:  # a newer shift by someone else covers the rest
                        title = f"On call ({role})"
                        _event(
                            cal, _uid("oncall", f"{win.id}:{lo.isoformat()}"), title, lo, hi, now
                        )
        if me is not None and "daysoff" in parts:
            for d in await session.scalars(
                select(Pto).where(
                    Pto.person_id == me.id,
                    Pto.state == "approved",
                    Pto.end_date >= first.astimezone(zone).date(),
                    Pto.start_date <= today + AHEAD,
                )
            ):
                title = DAYS_OFF.get(d.kind, "Day off")
                _event(cal, _uid("pto", d.id), title, d.start_date, d.end_date + timedelta(1), now)
    if "team" in parts:
        for e in await state.events.provider(TEAM).events(TEAM_ID, first, last):
            if e.status != "cancelled":
                title = e.title or "Untitled event"
                _event(cal, _uid("team", f"{e.id}:{e.start}"), title, e.start, e.end, now)
    return cal.to_ical().decode()
