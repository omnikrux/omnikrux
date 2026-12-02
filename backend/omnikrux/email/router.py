"""Every route under /api/email. Feature routes are added to this one router."""

from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import func, select

from omnikrux.email.accounts import AccountProblem
from omnikrux.email.models import FolderRow, HeaderRow, utc
from omnikrux.email.providers import Folder, ProviderError

router = APIRouter(prefix="/api/email")
PAGE = 50
HIDDEN_STATES = ("sign_in_expired", "unreachable")
ROLE_OF_VIEW = {"inbox": "inbox", "drafts": "drafts", "snoozed": "snoozed"}


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


async def hub_accounts(request: Request) -> list[dict]:
    try:
        return await request.app.state.accounts.list()
    except AccountProblem as error:
        raise fail(502, error.code, error.message) from None


def hidden(account: dict, status) -> bool:
    problem = status.problem or {}
    return account["state"] in HIDDEN_STATES or problem.get("code") in (
        "sign_in_expired",
        "need_not_granted",
    )


def iso(moment: datetime | None) -> str | None:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if moment else None


@router.get("/accounts")
async def list_accounts(request: Request) -> dict:
    state = request.app.state
    accounts = await hub_accounts(request)
    async with state.sessionmaker() as session:
        folders = (await session.scalars(select(FolderRow).order_by(FolderRow.name))).all()
        counts = {
            (a, f): n
            for a, f, n in await session.execute(
                select(HeaderRow.account_id, HeaderRow.folder_id, func.count())
                .where(HeaderRow.unread)
                .group_by(HeaderRow.account_id, HeaderRow.folder_id)
            )
        }
    out = []
    for account in accounts:
        status = state.sync.status(account["id"])
        shown = not hidden(account, status)
        out.append(
            {
                **account,
                "folders": [
                    {
                        "folder_id": f.folder_id,
                        "name": f.name,
                        "role": f.role,
                        "parent": f.parent,
                        "unread": counts.get((f.account_id, f.folder_id), 0) if shown else 0,
                    }
                    for f in folders
                    if f.account_id == account["id"]
                ],
                "status": {
                    "phase": status.phase,
                    "updated_at": iso(status.updated_at),
                    "stale": status.stale,
                    "problem": status.problem,
                },
            }
        )
    return {"accounts": out}


@router.post("/accounts/{account_id}/refresh", status_code=202)
async def refresh(account_id: str, request: Request) -> dict:
    request.app.state.sync.refresh(account_id)
    return {"started": True}


async def visible_rows(request, view, account, folder, filter_):
    state = request.app.state
    accounts = await hub_accounts(request)
    visible = {
        a["id"]
        for a in accounts
        if not hidden(a, state.sync.status(a["id"])) and account in (None, a["id"])
    }
    query = select(HeaderRow).where(HeaderRow.account_id.in_(visible))
    if folder:
        query = query.where(HeaderRow.folder_id == folder)
    else:
        query = query.join(
            FolderRow,
            (FolderRow.account_id == HeaderRow.account_id)
            & (FolderRow.folder_id == HeaderRow.folder_id),
        ).where(FolderRow.role == ROLE_OF_VIEW[view])
    if filter_ == "unread":
        query = query.where(HeaderRow.unread)
    elif filter_ == "flagged":
        query = query.where(HeaderRow.flagged)
    async with state.sessionmaker() as session:
        return visible, (await session.scalars(query)).all()


def group(rows) -> list[dict]:
    threads: dict[tuple[str, str], list] = defaultdict(list)
    for row in rows:
        threads[(row.account_id, row.thread_id)].append(row)
    out = []
    for (account_id, thread_id), members in threads.items():
        members.sort(key=lambda r: utc(r.sent_at))
        last = members[-1]
        back = [utc(r.back_at) for r in members if r.back_at]
        out.append(
            {
                "account_id": account_id,
                "thread_id": thread_id,
                "message_ids": [r.message_id for r in members],
                "from_name": last.from_name,
                "from_addr": last.from_addr,
                "subject": last.subject,
                "sent_at": utc(last.sent_at),
                "count": len(members),
                "unread": any(r.unread for r in members),
                "flagged": any(r.flagged for r in members),
                "has_attachment": any(r.has_attachment for r in members),
                "invite": any(r.invite for r in members),
                "labels": sorted({label for r in members for label in r.labels or []}),
                "back_from_snooze": bool(back),
                "back_at": max(back) if back else None,
            }
        )
    return out


def page_of(conversations: list[dict], before: datetime | None) -> tuple[list[dict], bool]:
    back = sorted(
        (c for c in conversations if c["back_at"]), key=lambda c: c["back_at"], reverse=True
    )
    rest = sorted(
        (c for c in conversations if not c["back_at"]), key=lambda c: c["sent_at"], reverse=True
    )
    if before is not None:
        back, rest = [], [c for c in rest if c["sent_at"] < before]
    both = back + rest
    return both[:PAGE], len(both) > PAGE


@router.get("/conversations")
async def conversations(
    request: Request,
    view: Literal["inbox", "drafts", "snoozed"] = "inbox",
    account: str | None = None,
    folder: str | None = None,
    filter: Literal["all", "unread", "flagged"] = "all",
    before: datetime | None = None,
) -> dict:
    state = request.app.state
    if folder and not account:
        raise fail(422, "account_required", "Pick an account to open one of its folders.")
    if folder:
        state.sync.open_folder(account, folder)
    if before is not None and before.tzinfo is None:
        before = before.replace(tzinfo=UTC)
    visible, rows = await visible_rows(request, view, account, folder, filter)
    page, more = page_of(group(rows), before)
    if (
        before is not None
        and len(page) < PAGE
        and await older(request, visible, view, folder, before)
    ):
        visible, rows = await visible_rows(request, view, account, folder, filter)
        page, more = page_of(group(rows), before)
    return {
        "conversations": [
            {**c, "sent_at": iso(c["sent_at"]), "back_at": iso(c["back_at"])} for c in page
        ],
        "next": iso(page[-1]["sent_at"]) if more and page else None,
    }


async def older(request, visible: set[str], view: str, folder_id, before: datetime) -> bool:
    """The cache ran out: ask each account's provider for earlier headers once."""
    state = request.app.state
    async with state.sessionmaker() as session:
        query = select(FolderRow).where(FolderRow.account_id.in_(visible))
        query = (
            query.where(FolderRow.folder_id == folder_id)
            if folder_id
            else query.where(FolderRow.role == ROLE_OF_VIEW[view])
        )
        rows = (await session.scalars(query)).all()
    got = 0
    for row in rows:
        try:
            got += await state.sync.older(
                row.account_id, Folder(row.folder_id, row.name, row.role, row.parent), before
            )
        except (AccountProblem, ProviderError):
            continue  # the account's status says why; the list just ends here
    return got > 0
