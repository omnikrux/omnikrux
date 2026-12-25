"""What Security tells the hub's palette (X73): findings whose title or place matches. Read only,
never audited, from the findings Security already holds."""

from datetime import timedelta

from fastapi import APIRouter, Query, Request
from sqlalchemy import func, or_, select

from omnikrux import team
from omnikrux.secops.models import ClusterSummary, Finding
from omnikrux.secops.router import names_hidden
from omnikrux.secops.rules import identity
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal")


@internal.get("/hub/search")
async def search(request: Request, q: str = Query(max_length=100)) -> dict:
    q = q.strip()
    if not q or not can(identity_of(request), "secops", "viewer"):
        return {"items": [], "partial": []}
    hide = names_hidden(
        request
    )  # identity findings name people: operators and up only, as the findings list does
    async with request.app.state.sessionmaker() as session:
        names = dict(
            (await session.execute(select(ClusterSummary.cluster_id, ClusterSummary.name))).all()
        )
        found = await session.scalars(
            select(Finding)
            .where(
                Finding.status.in_(("open", "accepted")),
                or_(
                    Finding.title.icontains(q, autoescape=True),
                    Finding.place.icontains(q, autoescape=True),
                    Finding.path.icontains(q, autoescape=True),
                ),
                *(
                    [Finding.area != "identity", Finding.check_id.notin_(identity.NAMING)]
                    if hide
                    else []
                ),
            )
            .order_by(Finding.first_seen.desc())
            .limit(20)
        )
        items = []
        for f in found:
            head, sep, rest = f.place.partition(
                "/"
            )  # a live finding's place starts with its cluster id
            where = f"{names.get(head, head)}{sep}{rest}" if f.place else f.path
            items.append(
                {
                    "id": f"finding:{f.id}"[:200],
                    "title": f.title[:200],
                    "detail": where[:300] or None,
                    "link": "#/secops/exposure"
                    if f.target_kind == "cloud"
                    else f"#/secops/finding/{f.id}",
                    "group": "Findings",
                }
            )
    return {"items": items, "partial": []}


DONE_DAYS = 14  # a closed finding stays on Calendar's board this long


@internal.get("/hub/work")
async def work(request: Request) -> dict:
    """Findings given to a person, and for an Operator or Admin every finding given to someone,
    until it is fixed, accepted or gone and 14 days after. A Viewer gets only their own."""
    who = identity_of(request)
    if not can(who, "secops", "viewer"):
        return {"items": [], "partial": []}
    everyone = can(who, "secops", "operator")
    state = request.app.state
    hide = names_hidden(request)
    since = (state.clock() - timedelta(days=DONE_DAYS)).replace(tzinfo=None)
    async with state.sessionmaker() as session:
        names = dict(
            (await session.execute(select(ClusterSummary.cluster_id, ClusterSummary.name))).all()
        )
        loose = await session.scalars(
            select(Finding).where(Finding.owner_id.is_(None), Finding.owner.is_not(None))
        )
        await team.backfill(state, session, list(loose), "findings")
        found = await session.scalars(
            select(Finding)
            .where(Finding.owner_id.is_not(None))
            .where(
                (Finding.status == "open")
                | (func.coalesce(Finding.closed_at, Finding.last_seen) >= since)
            )
            .order_by(Finding.due.is_(None), Finding.due, Finding.first_seen)
        )
        items = []
        for f in found:
            mine = f.owner_id == who.person
            if not (mine or everyone):
                continue
            head, sep, rest = f.place.partition(
                "/"
            )  # a live finding's place starts with its cluster id
            where = f"{names.get(head, head)}{sep}{rest}" if f.place else f.path
            title = f.title
            if hide and (f.area == "identity" or f.check_id in identity.NAMING):
                title, where = identity.scrub(title), where and identity.scrub(where)
            items.append({
                "id": f"finding:{f.id}", "app": "secops", "title": title[:200],
                "detail": where[:300] if where else None,
                "due": f.due and f.due.isoformat(), "state": "open" if f.status == "open" else "done",
                "owner": {"id": f.owner_id, "name": (f.owner or "Unnamed person")[:200]},
                "mine": mine, "link": f"#/secops/finding/{f.id}",
            })  # fmt: skip
    items.sort(key=lambda i: i["state"] == "done")
    # the cut drops other people's before the reader's own; the order stays (Calendar draws it)
    kept = sorted(items, key=lambda i: (i["state"] == "done", not i["mine"]))[:50]
    partial = (
        [{"name": "Security", "why": f"Only the first 50 of {len(items)} are shown."}]
        if len(items) > 50
        else []
    )
    return {"items": [i for i in items if i in kept], "partial": partial}
