"""What Email tells the hub's palette (X73): the person's own mail whose subject or sender matches.
Read only, never audited, from the headers Email already holds; the mail server is never asked."""

from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Query, Request
from sqlalchemy import or_, select

from omnikrux.email.cache import UNFLAGGED
from omnikrux.email.invites import _utc_naive
from omnikrux.email.models import FolderRow, HeaderRow, InviteAnswerRow, InviteFactRow, JobRow
from omnikrux.email.router import gaps, hidden, hub_accounts
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal")


MOST = 20
STUCK = ("failed", "missed", "unsure")


async def usable(request: Request) -> list[dict]:
    """The accounts the person may use and that are not hidden, as Email's own lists decide."""
    state = request.app.state
    return [a for a in await hub_accounts(request) if not hidden(a, state.sync.status(a["id"]))]


@internal.get("/hub/attention")
async def attention(request: Request) -> dict:
    """Today: scheduled mails that did not go out, then invitations without an answer that are
    not over. Database only, never the mail server; only mailboxes this person may open."""
    if not can(identity_of(request), "email", "viewer"):
        return {"items": [], "partial": []}
    state = request.app.state
    mine = {a["id"]: a for a in await usable(request)}
    items: list[dict] = []
    async with state.sessionmaker() as session:
        jobs = await session.scalars(
            select(JobRow)
            .where(
                JobRow.kind == "send_later", JobRow.account_id.in_(mine), JobRow.state.in_(STUCK)
            )
            .order_by(JobRow.due_at)
            .limit(MOST)
        )
        for job in jobs:
            items.append(
                {
                    "id": f"mailjob:{job.id}",
                    "severity": "warning",
                    "label": "Mail not sent",
                    "title": "A scheduled mail did not go out",
                    "detail": f"From {mine[job.account_id]['address']}"[:300],
                    "link": "#/email/scheduled",
                    "at": job.due_at.replace(tzinfo=UTC).isoformat(),
                }
            )
        rows = (
            await session.execute(
                select(InviteFactRow, HeaderRow, FolderRow.role)
                .outerjoin(
                    HeaderRow,
                    (HeaderRow.account_id == InviteFactRow.account_id)
                    & (HeaderRow.message_id == InviteFactRow.message_id),
                )
                .outerjoin(
                    FolderRow,
                    (FolderRow.account_id == HeaderRow.account_id)
                    & (FolderRow.folder_id == HeaderRow.folder_id),
                )
                .where(InviteFactRow.account_id.in_(mine), InviteFactRow.uid != "")
            )
        ).all()
        answers = (
            await session.execute(
                select(InviteAnswerRow.account_id, InviteAnswerRow.uid, InviteAnswerRow.start)
            )
        ).all()
    answered = set()
    for account_id, uid, start in answers:
        try:  # an answer without a time covers every occurrence of its invitation
            answered.add((account_id, uid, _utc_naive(start) if start else None))
        except (ValueError, OverflowError):
            answered.add((account_id, uid, None))
    # the newest version of each invitation decides: an update replaces the older mail, a
    # cancellation ends it, and a mail that is gone or in Trash ends it too (the older mail
    # never comes back). shortcut: the occurrences of one series count as one invitation.
    newest: dict[tuple[str, str], tuple] = {}
    for fact, header, role in rows:
        key = (fact.account_id, fact.uid)
        rank = (fact.sequence, header.sent_at if header else datetime.min)
        if key not in newest or rank > newest[key][0]:
            newest[key] = (rank, fact, header, role)
    now = state.now().replace(tzinfo=None)
    open_ones = sorted(
        (
            (fact, header)
            for key, (_, fact, header, role) in newest.items()
            if header is not None
            and role not in UNFLAGGED
            and not fact.cancelled
            and not fact.answered
            and (key[0], key[1], None) not in answered
            and (key[0], key[1], fact.start) not in answered
            and fact.end > now
        ),
        key=lambda pair: pair[0].start,
    )
    for fact, header in open_ones[: MOST - len(items)]:
        key = quote(f"{header.account_id}|{header.thread_id}", safe="")
        items.append(
            {
                "id": f"invite:{fact.account_id}:{fact.uid}"[:200],
                "severity": "info",
                "label": "Invitation",
                "title": (header.subject.strip() or "(no subject)")[:200],
                "detail": (header.from_name or header.from_addr)[:300] or None,
                "link": f"#/email/inbox?open={key}",
                "at": fact.start.replace(tzinfo=UTC).isoformat(),
            }
        )
    return {"items": items[:MOST], "partial": list((await gaps(request, None)).values())[:20]}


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
