"""What Email tells the hub's palette (X73): the person's own mail whose subject or sender matches.
Read only, never audited, from the headers Email already holds; the mail server is never asked."""

from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from sqlalchemy import or_, select

from omnikrux.email.cache import UNFLAGGED
from omnikrux.email.models import FolderRow, HeaderRow
from omnikrux.email.router import gaps, hidden, hub_accounts
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal")


@internal.get("/hub/search")
async def search(request: Request, q: str = Query(max_length=100)) -> dict:
    q = q.strip()
    if not q or not can(identity_of(request), "email", "viewer"):
        return {"items": [], "partial": []}
    state = request.app.state
    # the accounts the person may use, as Email's own lists decide; any other account's mail never enters the query
    mine = [
        a["id"] for a in await hub_accounts(request) if not hidden(a, state.sync.status(a["id"]))
    ]
    async with state.sessionmaker() as session:
        rows = await session.scalars(
            select(HeaderRow)
            .outerjoin(
                FolderRow,
                (FolderRow.account_id == HeaderRow.account_id)
                & (FolderRow.folder_id == HeaderRow.folder_id),
            )
            .where(
                HeaderRow.account_id.in_(mine),
                or_(FolderRow.role.is_(None), FolderRow.role.not_in(UNFLAGGED)),
                or_(
                    HeaderRow.subject.icontains(q, autoescape=True),
                    HeaderRow.from_name.icontains(q, autoescape=True),
                    HeaderRow.from_addr.icontains(q, autoescape=True),
                ),
            )
            .order_by(HeaderRow.sent_at.desc())
            .limit(60)
        )
        items, seen = [], set()
        for h in rows:
            if (h.account_id, h.thread_id) in seen:
                continue
            seen.add((h.account_id, h.thread_id))
            key = quote(f"{h.account_id}|{h.thread_id}", safe="")
            items.append(
                {
                    "id": f"mail:{h.account_id}:{h.thread_id}"[:200],
                    "title": (h.subject or "No subject")[:200],
                    "detail": (h.from_name or h.from_addr)[:300] or None,
                    # shortcut: opens through All inboxes, a mail only in another folder is found there by hand
                    "link": f"#/email/inbox?open={key}",
                    "group": "Mail",
                }
            )
    return {"items": items[:20], "partial": list((await gaps(request, None)).values())[:20]}
