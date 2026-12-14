"""What Compliance reads from Calendar (hub relay, read only): who is on the rota and when nobody
is on call in the next days, days off applied. No contact details."""

from __future__ import annotations

from datetime import UTC, date, timedelta
from itertools import pairwise

from fastapi import APIRouter, Request
from sqlalchemy import select

from omnikrux.calendar.models import Person, Pto, Shift, utc
from omnikrux.calendar.zones import get_zone, local_to_utc

internal = APIRouter(prefix="/internal")

DAYS = 14
GAPS = 100  # a cut list says so and never passes a check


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
        winner = max(covering, key=lambda s: s.added_at, default=None)
        away = winner and any(p == winner.person_id and a <= lo < b for p, a, b in off)
        if winner and not away:
            continue
        if out and out[-1][1] == lo:
            out[-1] = (out[-1][0], hi)
        else:
            out.append((lo, hi))
    return out


@internal.get("/evidence")
async def evidence(request: Request) -> dict:
    now = request.app.state.clock().astimezone(UTC)
    until = now + timedelta(days=DAYS)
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
        # Days off are only kept for the person marked as me.
        days = list(
            await session.scalars(
                select(Pto)
                .join(Person, Person.id == Pto.person_id)
                .where(Pto.end_date >= now.date() - timedelta(days=1))
            )
        )
        ever = await session.scalar(select(Shift.id).limit(1))

    def midnight(day: date):
        return local_to_utc(day, "00:00", zone)

    off = [
        (d.person_id, midnight(d.start_date), midnight(d.end_date + timedelta(days=1)))
        for d in days
    ]
    holes = gaps([s for s in shifts if s.role == "primary"], off, now, until)
    return {
        "read_at": now.isoformat(),
        "zone": zone.key,
        "days": DAYS,
        "configured": ever is not None,
        "people": sorted({s.name for s in shifts})[:GAPS],
        "gaps": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in holes[:GAPS]],
        "truncated": len(holes) > GAPS,
    }
