"""What Security tells the hub's palette (X73): findings whose title or place matches. Read only,
never audited, from the findings Security already holds."""

from fastapi import APIRouter, Query, Request
from sqlalchemy import or_, select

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
