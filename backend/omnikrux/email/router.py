"""Every route under /api/email. Feature routes are added to this one router."""

import asyncio
from collections import defaultdict
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import func, select

from omnikrux.email import audit, mail
from omnikrux.email.accounts import AccountProblem
from omnikrux.email.models import FolderRow, HeaderRow, utc
from omnikrux.email.providers import Folder, ProviderError, Query
from omnikrux.email.search import parse_query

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


def present(c: dict) -> dict:
    return {**c, "sent_at": iso(c["sent_at"]), "back_at": iso(c["back_at"])}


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
        "conversations": [present(c) for c in page],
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


SEARCH_LIMIT = 20.0


async def search_accounts(request: Request, query: Query, account: str | None) -> dict:
    state = request.app.state
    targets = [
        a
        for a in await hub_accounts(request)
        if not hidden(a, state.sync.status(a["id"])) and account in (None, a["id"])
    ]

    async def one(a):
        return await state.sync.use(a["id"], lambda p: p.search(query, 100))

    answers = await mail.gather_limited([one(a) for a in targets], SEARCH_LIMIT)
    rows, problems = [], []
    for a, answer in zip(targets, answers, strict=True):
        if isinstance(answer, (ProviderError, AccountProblem)):
            code = getattr(answer, "code", "")
            problems.append(
                {
                    "account_id": a["id"],
                    "code": "provider_unreachable" if code == "unreachable" else code,
                    "message": answer.message,
                }
            )
        elif isinstance(answer, BaseException):
            problems.append(
                {
                    "account_id": a["id"],
                    "code": "provider_unreachable",
                    "message": "The mail server could not be reached.",
                }
            )
        else:
            rows += [mail.as_row(a["id"], h) for h in answer]
    found = sorted(group(rows), key=lambda c: c["sent_at"], reverse=True)
    return {"conversations": [present(c) for c in found], "problems": problems}


@router.get("/search")
async def search(request: Request, q: str = "", account: str | None = None) -> dict:
    query = parse_query(q)
    if not (query.text or query.from_ or query.to or query.subject or query.has_attachment):
        return {"conversations": [], "problems": []}
    return await search_accounts(request, query, account)


@router.get("/flagged")
async def flagged(request: Request, account: str | None = None) -> dict:
    return await search_accounts(request, Query(flagged=True), account)


@router.get("/threads/{account_id}/{thread_id:path}")
async def thread(
    account_id: str,
    thread_id: str,
    request: Request,
    images: str | None = None,
    ids: str | None = None,
) -> dict:
    """`ids` lists the thread's message ids for a thread that is not in the cache (a search hit)."""
    state = request.app.state
    async with state.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(HeaderRow)
                .where(HeaderRow.account_id == account_id, HeaderRow.thread_id == thread_id)
                .order_by(HeaderRow.sent_at)
            )
        ).all()
    cached = list(dict.fromkeys(r.message_id for r in rows))
    message_ids = cached or [i for i in (ids or "").split(",") if i]
    if not message_ids:
        raise fail(404, "not_found", "That conversation is no longer here.")
    subject = rows[-1].subject if rows else ""

    async def read(provider):
        raws = await asyncio.gather(*[provider.raw(m) for m in message_ids])
        unread = [r.message_id for r in rows if r.unread]
        if unread:
            try:
                await provider.set_flags(list(dict.fromkeys(unread)), unread=False)
            except ProviderError:
                unread = []  # still unread on the server; the list keeps saying so
        return raws, unread

    raws, marked = await state.sync.use(account_id, read)
    if marked:
        await mail.update_cache(state.sessionmaker, account_id, marked, unread=False)
    return {
        "subject": subject,
        "messages": [
            mail.read_message(raw, account_id=account_id, message_id=m, allow_images=images == m)
            for m, raw in zip(message_ids, raws, strict=True)
        ],
    }


@router.get("/messages/{account_id}/{message_id:path}/parts/{part}")
async def message_part(account_id: str, message_id: str, part: int, request: Request) -> Response:
    raw = await request.app.state.sync.use(account_id, lambda p: p.raw(message_id))
    found = mail.part_of(raw, part)
    if found is None:
        raise fail(404, "not_found", "That attachment is not in the message.")
    inline = bool(found.get("Content-ID")) and found.get_content_maintype() == "image"
    name = found.get_filename() or "attachment"
    return Response(
        found.get_payload(decode=True) or b"",
        media_type=found.get_content_type(),
        headers={
            "Content-Disposition": f"{'inline' if inline else 'attachment'}; "
            f"filename*=UTF-8''{quote(name)}",
            "Content-Security-Policy": "sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


class ActionIn(BaseModel):
    account_id: str
    message_ids: list[str]
    action: Literal["read", "unread", "flag", "unflag", "archive", "move", "trash", "delete"]
    folder_id: str | None = None


FLAGS = {
    "read": {"unread": False},
    "unread": {"unread": True},
    "flag": {"flagged": True},
    "unflag": {"flagged": False},
}


@router.post("/messages/actions")
async def actions(body: ActionIn, request: Request) -> dict:
    state = request.app.state
    ids = list(dict.fromkeys(body.message_ids))
    if not ids:
        return {"done": 0}
    address = next(
        (a["address"] for a in await hub_accounts(request) if a["id"] == body.account_id), None
    )
    if address is None:
        raise fail(404, "account_not_found", "This account is no longer in OmniKrux.")
    target = None
    if body.action in ("archive", "trash", "move"):
        async with state.sessionmaker() as session:
            query = select(FolderRow).where(FolderRow.account_id == body.account_id)
            if body.action == "move":
                query = query.where(FolderRow.folder_id == body.folder_id)
            else:
                query = query.where(FolderRow.role == body.action)
            target = (await session.scalars(query)).first()
        if target is None:
            raise fail(
                409,
                "no_archive_folder" if body.action == "archive" else "no_target_folder",
                "This account has no Archive folder."
                if body.action == "archive"
                else "That folder is not in this account.",
            )
    record: int | None = None

    async def work(provider) -> None:
        nonlocal record
        if body.action == "delete" and not provider.supports_delete_forever:
            raise fail(409, "delete_not_supported", "This account can only move mail to Trash.")
        if body.action in ("trash", "delete") and record is None:
            record = await audit.begin(
                request,
                "mail_trash" if body.action == "trash" else "mail_delete",
                "mail",
                None,
                {"account": address, "messages": len(ids)},
            )
        if body.action in FLAGS:
            await provider.set_flags(ids, **FLAGS[body.action])
        elif body.action == "delete":
            await provider.delete_forever(ids)
        else:
            await provider.move(ids, Folder(target.folder_id, target.name, target.role, None))

    try:
        await state.sync.use(body.account_id, work)
    except BaseException as error:
        if record is not None:
            await audit.finish(request, record, False, getattr(error, "message", None))
        raise
    if record is not None:
        await audit.finish(request, record, True)
    await mail.update_cache(state.sessionmaker, body.account_id, ids, **FLAGS.get(body.action, {}))
    return {"done": len(ids)}
