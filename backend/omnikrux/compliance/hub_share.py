"""What Compliance tells the hub's Today view for one person (X71): read only, never audited."""

from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select

from omnikrux import team
from omnikrux.compliance.isms import late_reviews, mine_task, my_tasks
from omnikrux.compliance.library import AREAS, CONTROLS
from omnikrux.compliance.models import Task
from omnikrux.compliance.router import process
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal")
NONE: dict = {"items": [], "partial": []}
RANK = ("critical", "warning", "info")


def _who_has(i: dict) -> dict:
    """Who has an issue, for Today: its open task's owner. A switch and the hub's own gap take no
    task, so they have no owner."""
    task = i["task"]
    if task and task["owner_id"]:
        name = (task["owner"] or "Unnamed person")[:200]
        return {"can_own": True, "owner": {"id": task["owner_id"], "name": name}}
    if task:
        return {} if task["owner"] else {"can_own": True}
    return {"can_own": True} if i["fix"]["kind"] != "switch" and i["check"] != "HUB" else {}


@internal.get("/hub/attention")
async def hub_attention(request: Request) -> dict:
    """Open issues of the latest scan, for a person who may read the process (Viewer and up)."""
    if not can(identity_of(request), "compliance", "viewer"):
        return NONE
    view = await process(request)
    scan = view["scan"]
    today = request.app.state.clock().date()
    if scan is None:
        return {
            "items": [],
            "partial": [{"name": "Compliance scan", "why": "No scan has run yet."}],
        }
    items = []
    for i in view["issues"]:
        if i["risk"] is not None:  # accepted as a risk: not asking for attention
            continue
        late = i["task"] is not None and i["task"]["due"] and i["task"]["due"] < today.isoformat()
        blocker = i["severity"] == "blocker"
        items.append(
            {
                **(_who_has(i) if request.query_params.get("owners") else {}),
                "id": f"{i['check']}:{i['target'] or 'all'}"[:200],
                "severity": "critical" if blocker else "warning" if late else "info",
                "label": "Blocker" if blocker else "Issue",
                "title": i["title"][:200],
                "detail": (i["found"] or None) and i["found"][:300],
                "link": "#/compliance",
                "at": scan["finished_at"],
            }
        )
    items.sort(key=lambda i: RANK.index(i["severity"]))
    partial = (
        [{"name": "Compliance", "why": f"Only the first 50 of {len(items)} are shown."}]
        if len(items) > 50
        else []
    )
    return {"items": items[:50], "partial": partial}


def _moment(text: str, name: str) -> datetime:
    try:
        got = datetime.fromisoformat(text)
    except ValueError:
        got = None
    if got is None or got.tzinfo is None:
        raise HTTPException(400, {"code": "bad_time", "message": f"{name} needs a date and zone."})
    return got


@internal.get("/hub/agenda")
async def hub_agenda(request: Request, start: str, end: str) -> dict:
    """The person's own open tasks that fall due inside [start, end)."""
    first, last = _moment(start, "start"), _moment(end, "end")
    if not can(identity_of(request), "compliance", "member"):
        return NONE
    items = []
    for t in (await my_tasks(request))["tasks"]:
        if not t["due"]:
            continue
        # a task's due is a date: it falls in the window when its day is, in the window's own zone
        day = date.fromisoformat(t["due"])
        if first.date() <= day < last.date():
            due = datetime.combine(day, time.min, first.tzinfo)
            items.append(
                {
                    "id": f"task:{t['id']}",
                    "kind": "task",
                    "title": t["title"][:200],
                    "detail": None,
                    "start": due.isoformat(),
                    "end": None,
                    "link": "#/compliance/mine",
                    "shared": False,
                }
            )
    who = identity_of(request)
    today = request.app.state.clock().date()
    async with request.app.state.sessionmaker() as session:
        late = await late_reviews(session, today)
    for r in late:  # a review already late shows on today, when the window has today
        if first.date() <= today < last.date() and mine_task(r, who):
            items.append(
                {
                    "id": f"review:{r.key}",
                    "kind": "task",
                    "title": r.title[:200],
                    "detail": f"Review was due {r.due.isoformat()}",
                    "start": datetime.combine(today, time.min, first.tzinfo).isoformat(),
                    "end": None,
                    "link": r.link,
                    "shared": False,
                }
            )
    items.sort(key=lambda i: i["start"])
    return {"items": items[:50], "partial": []}


DONE_DAYS = 14  # a finished task stays on Calendar's board this long


@internal.get("/hub/work")
async def hub_work(request: Request) -> dict:
    """Tasks given to a person, and for an Operator or Admin every task given to someone, open or
    finished in the last 14 days. A person with a lower role gets only their own."""
    who = identity_of(request)
    if not can(who, "compliance", "member"):
        return NONE
    everyone = can(who, "compliance", "operator")
    state = request.app.state
    since = state.clock() - timedelta(days=DONE_DAYS)
    async with state.sessionmaker() as session:
        rows = list(await session.scalars(select(Task).where(
            Task.done_at.is_(None) | (Task.done_at >= since.replace(tzinfo=None)))))  # fmt: skip
        await team.backfill(state, session, rows, "tasks")
    items = []
    for t in rows:
        mine = mine_task(t, who)
        if not t.owner_id or not (mine or everyone):
            continue
        items.append({
            "id": f"task:{t.id}", "app": "compliance", "title": t.title[:200],
            "detail": (t.target or None) and str(t.target)[:300], "due": t.due and t.due.isoformat(),
            "state": "done" if t.done_at else "open",
            "owner": {"id": t.owner_id, "name": (t.owner or "Unnamed person")[:200]},
            "mine": mine, "link": f"#/compliance/task/{t.id}",
        })  # fmt: skip
    items.sort(key=lambda i: (i["state"] == "done", i["due"] or "9999"))
    # the cut drops other people's before the reader's own; the order stays (Calendar draws it)
    kept = sorted(items, key=lambda i: (i["state"] == "done", not i["mine"]))[:50]
    partial = (
        [{"name": "Compliance", "why": f"Only the first 50 of {len(items)} are shown."}]
        if len(items) > 50
        else []
    )
    return {"items": [i for i in items if i in kept], "partial": partial}


@internal.get("/hub/related")
async def hub_related(request: Request) -> dict:
    """The open compliance issues whose check is about this object: a cluster's checks are keyed
    by its id. Accepted risks stay out, as in Today."""
    if not can(identity_of(request), "compliance", "viewer"):
        return NONE
    q = request.query_params
    keys = {q.get("cluster"), q.get("account"), q.get("resource")} - {None, ""}
    if q.get("kind") not in ("cluster", "cloud_resource") or not keys:
        return NONE
    view = await process(request)
    if view["scan"] is None:
        return {
            "items": [],
            "partial": [{"name": "Compliance scan", "why": "No scan has run yet."}],
        }
    items = [
        {
            "id": f"{i['check']}:{i['target']}"[:200],
            "title": i["title"][:200],
            "detail": (i["found"] or None) and i["found"][:300],
            "link": "#/compliance",
            "severity": "critical" if i["severity"] == "blocker" else "warning",
            "group": "Controls",
        }
        for i in view["issues"]
        if i["risk"] is None and i["target"] in keys
    ]
    return {"items": items[:50], "partial": []}


@internal.get("/hub/search")
async def hub_search(request: Request, q: str = Query(max_length=100)) -> dict:
    """Palette: the built-in controls whose id or title matches, for a person who may open Compliance."""
    q = q.strip().lower()
    if not q or not can(identity_of(request), "compliance", "viewer"):
        return NONE
    items = [
        {
            "id": f"control:{c.id}",
            "title": f"{c.id} {c.title}"[:200],
            "detail": AREAS.get(c.area),
            "link": f"#/compliance/controls/{c.id}",
            "group": "Controls",
        }
        for c in CONTROLS
        if q in f"{c.id} {c.title}".lower()
    ]
    return {"items": items[:20], "partial": []}
