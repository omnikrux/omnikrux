"""What needs a person in Cloud, for the hub's Today (the X71 `attention` topic): the overview's
needs-a-look rows, over only what the person sees. Read only, answered from the local copy."""

from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Request
from sqlalchemy import select

from omnikrux.infra.models import Resource
from omnikrux.infra.roles import _limit
from omnikrux.infra.routes import Session, _attention, view
from omnikrux.security.identity import identity_of, scopes

internal = APIRouter(prefix="/internal/hub")
# As the Cloud overview colours them (Landing.tsx): red, amber, grey.
_CRITICAL = {"open_admin_ports", "public_buckets", "accounts_failing"}
_WARNING = {"certs_expiring", "waste"}


def _severity(row: dict, now: datetime) -> str:
    expires = row.get("expires")
    soon = expires and datetime.fromisoformat(expires).astimezone(UTC) < now + timedelta(days=7)
    if row["tone"] == "bad" or row["code"] in _CRITICAL or soon:
        return "critical"
    return "warning" if row["code"] in _WARNING else "info"


@internal.get("/attention")
async def attention(request: Request, session: Session) -> dict:
    seen = scopes(identity_of(request), "infra")
    if not seen.all and not seen.environments:  # no Cloud grant: nothing to show
        return {"items": [], "partial": []}
    if not seen.all:
        _limit(session, seen.environments)
    v = await view(request, session)
    mine = Resource.account_id.in_(v.ids)
    now = request.app.state.clock()
    items = [
        {
            "id": row["code"],
            "severity": _severity(row, now),
            "label": "Cloud",
            "title": row["text"][:200],
            "detail": row["worst"][:300] if row["worst"] else None,
            "link": f"#/infra/resource/{quote(row['resource_id'], safe='')}"
            if row["resource_id"]
            else "#/infra",
            "at": None,
        }
        for row in await _attention(session, v, mine)
    ]
    items.sort(key=lambda i: ("critical", "warning", "info").index(i["severity"]))
    # a failing account already has its own row; one never synced or stale has neither
    partial = [
        {"name": v.names[i][:80], "why": "Not synced recently."}
        for i in sorted(v.ids - v.current - v.failing)
    ]
    if len(items) > 50:
        partial.append({"name": "Cloud", "why": f"Only the first 50 of {len(items)} are shown."})
    return {"items": items[:50], "partial": partial[:20]}


@internal.get("/related")
async def related(request: Request, session: Session) -> dict:
    """Where a cloud resource lives in Cloud: one link, for a resource the person may see."""
    seen = scopes(identity_of(request), "infra")
    q = request.query_params
    if q.get("kind") != "cloud_resource" or (not seen.all and not seen.environments):
        return {"items": [], "partial": []}
    if not seen.all:
        _limit(session, seen.environments)
    found = await session.scalar(
        select(Resource).where(
            Resource.account_id == q.get("account"), Resource.native_id == q.get("resource")
        )
    )
    if found is None:
        return {"items": [], "partial": []}
    item = {
        "id": f"resource:{found.id}"[:200],
        "title": f"{found.name} in Cloud"[:200],
        "detail": " ".join(x for x in (found.type, found.region) if x)[:300] or None,
        "link": f"#/infra/resource/{quote(found.id, safe='')}",
        "severity": None,
        "group": "Cloud",
    }
    return {"items": [item], "partial": []}
