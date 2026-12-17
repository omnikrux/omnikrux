"""What the hub reads from Calendar for one person's agenda (hub relay, read only, not audited):
their own meetings, who is on call and maintenance or freeze windows. Never more than the
person's own Calendar views show."""

from datetime import UTC, datetime, time, timedelta
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from omnikrux.calendar.events import MAX_DAYS
from omnikrux.calendar.models import Shift, Window, utc
from omnikrux.calendar.oncall import shift_out
from omnikrux.calendar.providers import ProviderError
from omnikrux.calendar.zones import get_zone
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal")

MOST = 50
KINDS = {"maintenance": "Maintenance", "code_freeze": "Code freeze"}


def _bad() -> HTTPException:
    return HTTPException(400, "start and end must be times with a zone, end after start")


def _read(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise _bad() from None
    if moment.tzinfo is None:
        raise _bad()
    return moment.astimezone(UTC)


@internal.get("/hub/agenda")
async def agenda(start: str, end: str, request: Request) -> dict:
    first, last = _read(start), _read(end)
    if last <= first or last - first > timedelta(days=MAX_DAYS):
        raise _bad()
    person = identity_of(request)
    if not can(person, "calendar", "viewer"):
        return {"items": [], "partial": []}
    state = request.app.state
    items: list[dict] = []
    partial: list[dict] = []
    async with state.sessionmaker() as session:
        zone = await get_zone(session)
        shifts = await session.scalars(
            select(Shift).where(
                Shift.starts_at < last.replace(tzinfo=None),
                Shift.ends_at > first.replace(tzinfo=None),
            )
        )
        windows = await session.scalars(
            select(Window).where(
                (
                    (Window.kind == "maintenance")
                    & (Window.starts_at < last.replace(tzinfo=None))
                    & (Window.ends_at > first.replace(tzinfo=None))
                )
                | (
                    (Window.kind != "maintenance")
                    & (Window.start_date <= last.astimezone(zone).date())
                    & (Window.end_date >= first.astimezone(zone).date())
                )
            )
        )
        for row in shifts:
            s = shift_out(row)
            items.append(
                {
                    "id": f"on_call:{s['id']}",
                    "kind": "on_call",
                    "title": f"{s['name']} is on call",
                    "detail": f"{s['role'].capitalize()} shift",
                    "start": s["starts_at"],
                    "end": s["ends_at"],
                    "link": "#/calendar",
                    "shared": True,
                }
            )
        for w in windows:
            if w.kind == "maintenance":
                begins, ends = utc(w.starts_at), utc(w.ends_at)
            else:  # a date-only window runs from midnight of its first day to the end of its last, in the saved zone
                begins = datetime.combine(w.start_date, time.min, zone)
                ends = datetime.combine(w.end_date + timedelta(days=1), time.min, zone)
            items.append(
                {
                    "id": f"window:{w.id}",
                    "kind": "window",
                    "title": w.title,
                    "detail": KINDS.get(w.kind, "Maintenance and code freeze"),
                    "start": begins.isoformat(),
                    "end": ends.isoformat(),
                    "link": f"#/calendar/window/{quote(w.id, safe='')}",
                    "shared": True,
                }
            )
        try:
            got = await state.events.range(first, last, person)
        except ProviderError:
            partial.append({"name": "Calendar accounts", "why": "Could not be read just now."})
            got = {"calendars": [], "events": []}
    names = {c["key"]: c for c in got["calendars"]}
    seen: set[str] = set()
    for c in got["calendars"]:
        if c["state"] != "ok" and c["account_id"] not in seen:
            seen.add(c["account_id"])
            name = (c.get("address") or c["provider"].capitalize())[:80]
            partial.append({"name": name, "why": (c.get("message") or "Could not be read.")[:120]})
    for e in got["events"]:
        if e["status"] == "cancelled":
            continue
        # an all-day event is a plain date: it starts at midnight in the saved zone
        at = [
            datetime.fromisoformat(e[k]).replace(tzinfo=zone)
            if len(e[k]) == 10
            else datetime.fromisoformat(e[k])
            for k in ("start", "end")
        ]
        items.append(
            {
                "id": f"meeting:{e['key']}:{e['start']}"[:200],
                "kind": "meeting",
                "title": e["title"] or "Untitled event",
                "detail": e["location"] or names.get(e["calendar"], {}).get("name"),
                "start": at[0].isoformat(),
                "end": at[1].isoformat(),
                "link": f"#/calendar/event/{quote(e['key'], safe='')}"
                f"?day={at[0].astimezone(zone).date()}",
                "shared": False,
            }
        )
    items.sort(key=lambda i: datetime.fromisoformat(i["start"]))
    return {"items": items[:MOST], "partial": partial[:20]}
