"""What the hub reads from Calendar for one person's agenda (hub relay, read only, not audited):
their own meetings, who is on call, maintenance or freeze windows, and requests for days off.
Never more than the person's own Calendar views show."""

import asyncio
from datetime import UTC, datetime, time, timedelta
from itertools import pairwise
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select

from omnikrux.calendar import time_off
from omnikrux.calendar.columns import done_key
from omnikrux.calendar.events import MAX_DAYS
from omnikrux.calendar.evidence import approved_off, rank
from omnikrux.calendar.models import Shift, Task, Window, utc
from omnikrux.calendar.providers import ProviderError
from omnikrux.calendar.providers.team import TEAM_ID
from omnikrux.calendar.tasks import DONE_STAYS
from omnikrux.calendar.zones import get_zone
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal")

MOST = 50
MOST_FOUND = 20  # the hub refuses a longer search answer
WAIT = 2.5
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
        rows = list(shifts)
        off = await approved_off(session, first, zone)
        for role in {r.role for r in rows}:
            mine = [r for r in rows if r.role == role]
            for win, lo, hi in on_call_pieces(mine, first, last, off):
                items.append(
                    {
                        "id": f"on_call:{win.id}:{lo.isoformat()}"[:200],
                        "kind": "on_call",
                        "title": f"{win.name} is on call"[:200],
                        "detail": f"{role.capitalize()} shift",
                        "start": lo.isoformat(),
                        "end": hi.isoformat(),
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
                    "title": w.title[:200],
                    "detail": KINDS.get(w.kind, "Maintenance and code freeze"),
                    "start": begins.isoformat(),
                    "end": ends.isoformat(),
                    "link": f"#/calendar/window/{quote(w.id, safe='')}",
                    "shared": True,
                }
            )
        try:
            # a cold cache can wait for a full provider sync, longer than the hub waits
            got = await asyncio.wait_for(
                asyncio.shield(state.events.range(first, last, person)), WAIT
            )
        except TimeoutError:
            partial.append(
                {"name": "Calendar accounts", "why": "Still reading, try again shortly."}
            )
            got = {"calendars": [], "events": []}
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
        detail = e["location"] or names.get(e["calendar"], {}).get("name")
        link = f"#/calendar/event/{quote(e['key'], safe='')}?day={at[0].astimezone(zone).date()}"
        items.append(
            {
                "id": f"meeting:{e['key']}:{e['start']}"[:200],
                "kind": "meeting",
                "title": (e["title"] or "Untitled event")[:200],
                "detail": detail and detail[:300],
                "start": at[0].isoformat(),
                "end": at[1].isoformat(),
                "link": link if len(link) <= 500 else "#/calendar",
                "shared": e["calendar"].startswith(f"{TEAM_ID}/"),
            }
        )
    items.sort(key=lambda i: datetime.fromisoformat(i["start"]))
    if len(items) > MOST:
        partial.append({"name": "Calendar", "why": f"Shown up to {items[MOST - 1]['start'][:10]}."})
    return {"items": items[:MOST], "partial": partial[:20]}


def on_call_pieces(
    mine: list[Shift], first: datetime, last: datetime, off: list[tuple] = ()
) -> list[tuple[Shift, datetime, datetime]]:
    """One role's shifts cut to [first, last): who is really on call when. The shift added last
    wins, as the rota draws it; the time its person is off is left out, as for Monitoring."""
    edges = {first, last}
    for r in mine:
        edges |= {e for e in (utc(r.starts_at), utc(r.ends_at)) if first < e < last}
    edges |= {e for _, a, b in off for e in (a, b) if first < e < last}
    pieces: list[list] = []  # [winner, from, to]
    for lo, hi in pairwise(sorted(edges)):
        covering = [r for r in mine if utc(r.starts_at) <= lo < utc(r.ends_at)]
        if not covering:
            continue
        win = max(covering, key=rank)
        if any(p == win.person_id and a <= lo < b for p, a, b in off):
            continue
        if pieces and pieces[-1][0] is win and pieces[-1][2] == lo:
            pieces[-1][2] = hi
        else:
            pieces.append([win, lo, hi])
    return [(w, lo, hi) for w, lo, hi in pieces]


def _names(w: Window) -> list[str]:
    return [
        x for x in [*(str(s.get("name", "")) for s in w.systems or []), w.applies_to or ""] if x
    ]


@internal.get("/hub/attention")
async def attention(request: Request) -> dict:
    """Today: requests for days off that wait for this person, and the answers to their own."""
    if not can(identity_of(request), "calendar", "viewer"):
        return {"items": [], "partial": []}
    items = await time_off.attention(request)
    partial = [{"name": "Time off", "why": f"Only the first {MOST} of {len(items)} are shown."}]
    return {"items": items[:MOST], "partial": partial if len(items) > MOST else []}


@internal.get("/hub/related")
async def related(request: Request) -> dict:
    """Maintenance and freeze windows that name the object, from today on. A window names
    systems in free text, so a window matches when a system or its "applies to" says the
    object's name; shortcut: names only, upgrade when windows pick objects from a list."""
    if not can(identity_of(request), "calendar", "viewer"):
        return {"items": [], "partial": []}
    q = request.query_params
    word = {
        "cluster": q.get("cluster"),
        "namespace": q.get("namespace"),
        "workload": q.get("name"),
        "cloud_resource": q.get("resource"),
    }.get(q.get("kind", ""))
    if not word:
        return {"items": [], "partial": []}
    state = request.app.state
    async with state.sessionmaker() as session:
        zone = await get_zone(session)
        today = datetime.now(zone).date()
        rows = list(await session.scalars(select(Window)))
    items = []
    for w in rows:
        if not any(word.casefold() in n.casefold() for n in _names(w)):
            continue
        if w.kind == "maintenance":
            begins = utc(w.starts_at).astimezone(zone).date()
            ends = utc(w.ends_at).astimezone(zone).date()
        else:
            begins, ends = w.start_date, w.end_date
        if ends < today:
            continue
        shown = f"{begins:%d %b %Y}" + (f" to {ends:%d %b %Y}" if ends != begins else "")
        items.append(
            (
                begins,
                {
                    "id": f"window:{w.id}",
                    "title": w.title[:200],
                    "detail": f"{KINDS.get(w.kind, 'Maintenance and code freeze')}, {shown}"[:300],
                    "link": f"#/calendar/window/{quote(w.id, safe='')}",
                    "severity": None,
                    "group": "Maintenance",
                },
            )
        )
    items.sort(key=lambda p: p[0])
    return {"items": [i for _, i in items[:50]], "partial": []}


@internal.get("/hub/search")
async def search(request: Request, q: str = Query(max_length=100)) -> dict:
    """Palette: the person's own events, 7 days back to 60 ahead, whose title or place matches,
    and the tasks on the board (open or lately done) whose title does: an older one would not open."""
    q = q.strip().lower()
    person = identity_of(request)
    if not q or not can(person, "calendar", "viewer"):
        return {"items": [], "partial": []}
    state = request.app.state
    now = state.clock()
    async with state.sessionmaker() as session:
        zone = await get_zone(session)
        last = await done_key(session)
        # matched here, not in SQL: SQLite lowers ASCII only
        rows = await session.scalars(select(Task).order_by(Task.updated_at.desc(), Task.id))
        cutoff = (now - DONE_STAYS).replace(tzinfo=None)
        tasks = sorted(
            (
                t
                for t in rows
                if q in t.title.lower() and (t.lane != last or t.updated_at >= cutoff)
            ),
            key=lambda t: t.lane == last,
        )
    found = [_task_item(t, last) for t in tasks[:MOST_FOUND]]
    try:
        got = await asyncio.wait_for(
            asyncio.shield(
                state.events.range(now - timedelta(days=7), now + timedelta(days=60), person)
            ),
            WAIT,
        )
    except (TimeoutError, ProviderError):
        return {"items": found, "partial": [{"name": "Calendar accounts", "why": "Could not be read just now."}]}  # fmt: skip
    names = {c["key"]: c for c in got["calendars"]}
    partial = [
        {"name": (c.get("address") or c["provider"].capitalize())[:80],
         "why": (c.get("message") or "Could not be read.")[:120]}
        for c in {c["account_id"]: c for c in got["calendars"] if c["state"] != "ok"}.values()
    ]  # fmt: skip
    items = []
    for e in got["events"]:
        title = e["title"] or "Untitled event"
        if e["status"] == "cancelled" or q not in f"{title}\n{e['location'] or ''}".lower():
            continue
        start = datetime.fromisoformat(e["start"])
        day = e["start"] if len(e["start"]) == 10 else start.astimezone(zone).date()
        detail = e["location"] or names.get(e["calendar"], {}).get("name")
        link = f"#/calendar/event/{quote(e['key'], safe='')}?day={day}"
        items.append(
            {
                "id": f"event:{e['key']}:{e['start']}"[:200],
                "title": title[:200],
                "detail": detail and detail[:300],
                "link": link if len(link) <= 500 else "#/calendar",
                "group": "Events",
            }
        )
    # tasks keep at least half the room, and the room events leave
    found = found[: max(MOST_FOUND - len(items), MOST_FOUND // 2)]
    return {"items": items[: MOST_FOUND - len(found)] + found, "partial": partial[:20]}


def _task_item(task: Task, last: str) -> dict:
    due = f"due {task.due_date:%d %b %Y}" if task.due_date else "no due date"
    return {
        "id": f"task:{task.id}"[:200],
        "title": task.title[:200] or "Untitled task",
        "detail": f"{'Done' if task.lane == last else 'Open'}, {due}",
        "link": f"#/calendar/task/{quote(task.id, safe='')}",
        "group": "Tasks",
    }
