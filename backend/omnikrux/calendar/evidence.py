"""What Compliance reads from Calendar (hub relay, read only): who is on the rota and when nobody
is on call in the next days, days off applied. No contact details."""

from __future__ import annotations

from datetime import UTC, date, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from sqlalchemy import select

from omnikrux.calendar.models import Person, Pto, Shift, utc
from omnikrux.calendar.zones import get_zone, local_to_utc

internal = APIRouter(prefix="/internal")

DAYS = 14
GAPS = 100  # a cut list says so and never passes a check


def rank(s: Shift) -> tuple:
    """Which of two overlapping shifts counts: the one added last, then the one that starts later,
    the same way everywhere (the rota page, Monitoring, the feed and the agenda)."""
    return (s.added_at, utc(s.starts_at))


def gaps(shifts: list[Shift], off: list[tuple], start, end) -> list[tuple]:
    """Times from `start` to `end` with nobody on Primary: no shift, or the one that counts (the
    one added last, as the rota draws it) belongs to someone off that day. `off` holds
    (person_id, from, to) in UTC."""
    edges = [start, end]
    for s in shifts:
        edges += [utc(s.starts_at), utc(s.ends_at)]
    for _, lo, hi in off:
        edges += [lo, hi]
    cuts = sorted({e for e in edges if start <= e <= end})
    out: list[tuple] = []
    for lo, hi in pairwise(cuts):
        covering = [s for s in shifts if utc(s.starts_at) <= lo < utc(s.ends_at)]
        winner = max(covering, key=rank, default=None)
        away = winner and any(p == winner.person_id and a <= lo < b for p, a, b in off)
        if winner and not away:
            continue
        if out and out[-1][1] == lo:
            out[-1] = (out[-1][0], hi)
        else:
            out.append((lo, hi))
    return out


async def _rota(request: Request, now, until) -> tuple[list[Shift], list[tuple], bool, ZoneInfo]:
    """The shifts between `now` and `until`, days off as (person_id, from, to) in UTC, whether
    any shift was ever added, and the rota's zone."""
    async with request.app.state.sessionmaker() as session:
        zone = await get_zone(session)
        shifts = list(
            await session.scalars(
                select(Shift).where(
                    Shift.ends_at > now.replace(tzinfo=None),
                    Shift.starts_at < until.replace(tzinfo=None),
                )
            )
        )
        off = await approved_off(session, now, zone)
        ever = await session.scalar(select(Shift.id).limit(1))
    return shifts, off, ever is not None, zone


async def approved_off(session, since, zone: ZoneInfo) -> list[tuple]:
    """Approved days off that end after `since`, as (person_id, from, to) in UTC. A request that
    waits or was rejected is not a day off."""
    days = await session.scalars(
        select(Pto)
        .join(Person, Person.id == Pto.person_id)
        .where(Pto.state == "approved", Pto.end_date >= since.date() - timedelta(days=1))
    )

    def midnight(day: date):
        return local_to_utc(day, "00:00", zone)

    return [
        (d.person_id, midnight(d.start_date), midnight(d.end_date + timedelta(days=1)))
        for d in days
    ]


def on_now(shifts: list[Shift], off: list[tuple], now) -> dict | None:
    """Who holds the role at `now`, as the rota draws it (the shift added last wins, an override
    is always added after the shift it covers), and until when; None when nobody does or that
    person is off. A removed person keeps their name and has no id."""
    covering = [s for s in shifts if utc(s.starts_at) <= now < utc(s.ends_at)]
    winner = max(covering, key=rank, default=None)
    if winner is None or any(p == winner.person_id and a <= now < b for p, a, b in off):
        return None
    end = utc(winner.ends_at)
    edges = [utc(s.starts_at) for s in shifts if rank(s) > rank(winner)]
    edges += [a for p, a, _ in off if p == winner.person_id]
    until = min([end, *(e for e in edges if now < e < end)])
    return {"id": winner.person_id, "name": winner.name, "until": until.isoformat()}


@internal.get("/oncall")
async def oncall(request: Request) -> dict:
    """Who is Primary and Secondary now, for Monitoring's incidents (hub relay, read only). Names
    only: the hub alone reads an address, through `oncall_address`."""
    now = request.app.state.clock().astimezone(UTC)
    shifts, off, configured, _ = await _rota(request, now, now + timedelta(seconds=1))
    return {
        "primary": on_now([s for s in shifts if s.role == "primary"], off, now),
        "secondary": on_now([s for s in shifts if s.role == "secondary"], off, now),
        "configured": configured,
    }


@internal.get("/hub/oncall-address/{person_id}")
async def oncall_address(person_id: str, request: Request) -> dict:
    """A person's mail address, for the hub alone (it is not in the relay table): the hub mails
    the person on call through a channel's account."""
    async with request.app.state.sessionmaker() as session:
        found = await session.get(Person, person_id)
    return {"email": (found.email or None) if found else None}


@internal.get("/evidence")
async def evidence(request: Request) -> dict:
    now = request.app.state.clock().astimezone(UTC)
    until = now + timedelta(days=DAYS)
    shifts, off, configured, zone = await _rota(request, now, until)
    holes = gaps([s for s in shifts if s.role == "primary"], off, now, until)
    return {
        "read_at": now.isoformat(),
        "zone": zone.key,
        "days": DAYS,
        "configured": configured,
        "people": sorted({s.name for s in shifts})[:GAPS],
        "gaps": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in holes[:GAPS]],
        "truncated": len(holes) > GAPS,
    }
