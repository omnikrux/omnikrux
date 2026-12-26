"""Every route under /api/email. Feature routes are added to this one router."""

import asyncio
import json
import logging
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from email.utils import getaddresses
from html import unescape
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi import Query as QueryParam
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, case, delete, func, or_, select, tuple_, update

from omnikrux.audit.store import AuditUnavailable, actor_of
from omnikrux.email import (
    assistant_pack,
    audit,
    cache,
    claims,
    compose,
    invites,
    mail,
    senders,
    templates,
)
from omnikrux.email.accounts import AccountProblem
from omnikrux.email.jobs import TimeInPast
from omnikrux.email.models import (
    ClaimRow,
    FolderRow,
    HeaderRow,
    InviteAnswerRow,
    JobRow,
    SignatureRow,
    SyncRow,
    TemplateRow,
    utc,
)
from omnikrux.email.providers import Folder, ProviderError, Query
from omnikrux.email.search import parse_query
from omnikrux.email.send import NoRecipient, SendBusy, send_draft
from omnikrux.email.sync import PENDING
from omnikrux.mailsend import MailSendError
from omnikrux.security.identity import can, identity_of, role_check
from omnikrux.stamp import check, guard, stamp

PAGE = 50
HIDDEN_STATES = ("sign_in_expired", "unreachable")
GRANTS = {"caldav": ()}  # a provider that cannot carry mail is not listed to Email
ROLE_OF_VIEW = {"inbox": "inbox", "drafts": "drafts", "snoozed": "snoozed"}
FIRST_WAIT = 2.5  # a folder never synced: the click waits this long for its first rows


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


async def hub_accounts(request: Request) -> list[dict]:
    """The mail accounts the signed-in person may use: theirs and those shared with them.
    Asked once per request."""
    if (kept := getattr(request.state, "accounts", None)) is not None:
        return kept
    try:
        found = await request.app.state.accounts.list(identity_of(request))
    except AccountProblem as error:
        raise fail(502, error.code, error.message) from None
    request.state.accounts = [
        a for a in found if "mail.read" in GRANTS.get(a["provider"], ("mail.read",))
    ]
    return request.state.accounts


async def address_of(request: Request, account_id: str) -> str:
    for account in await hub_accounts(request):
        if account["id"] == account_id:
            return account["address"]
    raise fail(404, "account_not_found", "This account is no longer in OmniKrux.")


async def account_of(request: Request, account_id: str) -> dict:
    await address_of(request, account_id)
    return next(a for a in await hub_accounts(request) if a["id"] == account_id)


async def account_in_reach(request: Request) -> None:
    """Every route with an account in its path answers only for an account the person may use."""
    if "account_id" in request.path_params:
        await address_of(request, request.path_params["account_id"])


async def job_in_reach(request: Request, job_id: int) -> tuple[JobRow | None, str]:
    """The job and its mailbox address; a job already gone answers as before."""
    async with request.app.state.sessionmaker() as session:
        job = await session.get(JobRow, job_id)
    return job, (await address_of(request, job.account_id) if job is not None else "")


def mail_facts(address: str, *recipients: str) -> dict:
    """What the audit log keeps of a mail: the mailbox and how many people, never the subject,
    the text or the addresses."""
    count = sum(1 for _, a in getaddresses(list(recipients)) if a)
    return {"account": address, "recipients": count}


# Viewer reads mail, Operator changes it, Admin changes the app's settings (shared templates)
log = logging.getLogger(__name__)
router = APIRouter(
    prefix="/api/email",
    dependencies=[
        Depends(
            role_check(
                "email",
                reads=frozenset(
                    {
                        "/api/email/threads-read",
                        "/api/email/accounts/{account_id}/refresh",
                        "/api/email/threads/{account_id}/{thread_id:path}/claim",
                    }
                ),
                admin=frozenset(
                    {
                        "/api/email/templates",
                        "/api/email/templates/plan",
                        "/api/email/templates/{template_id}",
                    }
                ),
            )
        ),
        Depends(account_in_reach),
    ],
)


def hidden(account: dict, status) -> bool:
    problem = status.problem or {}
    return account["state"] in HIDDEN_STATES or problem.get("code") in (
        "sign_in_expired",
        "need_not_granted",
    )


TEXT_MAX = 6000  # characters of one mail the assistant gets
THREAD_LAST = 20  # the newest messages of a long conversation
THREAD_AT_ONCE = 4  # raw messages held in memory together while a conversation is read
BACK_FOR = timedelta(days=1)  # how long a mail brought back from snooze stays on top


def cursor_of(moment: datetime, account_id: str, thread_id: str) -> str:
    """Where the next page starts: after this conversation in (time, account, thread) order, so
    conversations with equal times are never skipped at a page edge."""
    return f"{moment.astimezone(UTC).strftime('%Y-%m-%dT%H:%M:%S.%fZ')}|{account_id}|{thread_id}"


Cursor = tuple[datetime, str, str] | None


def parse_cursor(before: str | None) -> Cursor:
    if before is None:
        return None
    moment, _, rest = before.partition("|")
    account_id, _, thread_id = rest.partition("|")
    if not rest:  # a bare time: strictly older only
        account_id = thread_id = "􏿿"
    try:
        at = datetime.fromisoformat(moment)
    except ValueError:
        raise fail(422, "bad_cursor", "That page position is not valid.") from None
    return (at if at.tzinfo else at.replace(tzinfo=UTC)), account_id, thread_id


def after_cursor(c: dict, before: Cursor) -> bool:
    return c["sent_at"] < before[0] or (
        c["sent_at"] == before[0] and (c["account_id"], c["thread_id"]) > (before[1], before[2])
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
        totals = {
            (a, f): n
            for a, f, n in await session.execute(
                select(HeaderRow.account_id, HeaderRow.folder_id, func.count()).group_by(
                    HeaderRow.account_id, HeaderRow.folder_id
                )
            )
        }
    out = []
    for account in accounts:
        status = state.sync.status(account["id"])
        shown = not hidden(account, status)
        out.append(
            {
                **{k: v for k, v in account.items() if k != "people"},
                "shared": bool(claims.sharing(account)),
                "folders": [
                    {
                        "folder_id": f.folder_id,
                        "name": f.name,
                        "role": f.role,
                        "parent": f.parent,
                        "unread": counts.get((f.account_id, f.folder_id), 0) if shown else 0,
                        # shortcut: the cached count, a folder not fully synced holds more
                        "total": totals.get((f.account_id, f.folder_id), 0),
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
    return {"accounts": out, "attachment_limit": compose.LIMIT}


@router.post("/accounts/{account_id}/refresh", status_code=202)
async def refresh(account_id: str, request: Request) -> dict:
    request.app.state.sync.refresh(account_id)
    return {"started": True}


async def visible_rows(request, view, account, folder, filter_, before: Cursor = None):
    """The visible account ids, the rows of one page of conversations (PAGE + 1 threads, so
    there is more when the first pick found that many): the threads are picked and ordered in SQL, so a big cache
    costs one grouped scan of the index and PAGE + 1 threads of rows, never every row."""
    state = request.app.state
    accounts = await hub_accounts(request)
    visible = {
        a["id"]
        for a in accounts
        if not hidden(a, state.sync.status(a["id"])) and account in (None, a["id"])
    }

    def scoped(query):
        query = query.select_from(HeaderRow).where(HeaderRow.account_id.in_(visible))
        if folder:
            query = query.where(HeaderRow.folder_id == folder)
        else:
            query = query.join(
                FolderRow,
                (FolderRow.account_id == HeaderRow.account_id)
                & (FolderRow.folder_id == HeaderRow.folder_id),
                isouter=view == "flagged",  # Outlook subfolders are cached but not listed
            )
            listed = or_(FolderRow.role.is_(None), FolderRow.role.not_in(cache.UNFLAGGED))
            query = (
                query.where(HeaderRow.flagged, listed)
                if view == "flagged"
                else query.where(FolderRow.role == ROLE_OF_VIEW[view])
            )
        if filter_ == "unread":
            query = query.where(HeaderRow.unread)
        elif filter_ == "flagged":
            query = query.where(HeaderRow.flagged)
        return query

    recent = (state.now() - BACK_FOR).astimezone(UTC).replace(tzinfo=None)
    newest = func.max(HeaderRow.sent_at)
    back = func.max(case((HeaderRow.back_at >= recent, HeaderRow.back_at)))
    threads = (
        scoped(select(HeaderRow.account_id, HeaderRow.thread_id))
        .group_by(HeaderRow.account_id, HeaderRow.thread_id)
        .order_by(  # back from snooze first; a tie keeps one order, so no page skips a thread
            back.is_(None),
            back.desc(),
            newest.desc(),
            HeaderRow.account_id,
            HeaderRow.thread_id,
        )
        .limit(PAGE + 1)
    )
    if before is not None:  # a later page: no snoozed returns, only older conversations
        moment = before[0].astimezone(UTC).replace(tzinfo=None)
        threads = threads.having(
            back.is_(None),
            or_(
                newest < moment,
                and_(
                    newest == moment,
                    or_(
                        HeaderRow.account_id > before[1],
                        and_(HeaderRow.account_id == before[1], HeaderRow.thread_id > before[2]),
                    ),
                ),
            ),
        )
    async with state.sessionmaker() as session:
        keys = [tuple(k) for k in (await session.execute(threads)).all()]
        if not keys:
            return visible, [], False
        pick = tuple_(HeaderRow.account_id, HeaderRow.thread_id).in_(keys)
        rows = (await session.scalars(scoped(select(HeaderRow)).where(pick))).all()
        return visible, rows, len(keys) > PAGE


def group(rows, recent: datetime | None = None) -> list[dict]:
    threads: dict[tuple[str, str], list] = defaultdict(list)
    seen = set()
    for row in rows:  # a Gmail mail is cached in each folder its labels name: count it once
        if (row.account_id, row.message_id) not in seen:
            seen.add((row.account_id, row.message_id))
            threads[(row.account_id, row.thread_id)].append(row)
    out = []
    for (account_id, thread_id), members in threads.items():
        members.sort(key=lambda r: utc(r.sent_at))
        last = members[-1]
        back = [
            utc(r.back_at)
            for r in members
            if r.back_at and (recent is None or utc(r.back_at) >= recent)
        ]
        out.append(
            {
                "account_id": account_id,
                "thread_id": thread_id,
                "message_ids": [r.message_id for r in members],
                "from_name": last.from_name,
                "from_addr": last.from_addr,
                "to_name": last.to_name,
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


def page_of(conversations: list[dict], before: Cursor) -> list[dict]:
    conversations = sorted(conversations, key=lambda c: (c["account_id"], c["thread_id"]))
    back = sorted(
        (c for c in conversations if c["back_at"]), key=lambda c: c["back_at"], reverse=True
    )
    rest = sorted(
        (c for c in conversations if not c["back_at"]), key=lambda c: c["sent_at"], reverse=True
    )
    if before is not None:
        back, rest = [], [c for c in rest if after_cursor(c, before)]
    return (back + rest)[:PAGE]


async def gaps(request: Request, account: str | None) -> dict[str, dict]:
    """The accounts a list or search leaves out or could not read, by id (the X71 gap list)."""
    state = request.app.state
    out = {}
    for a in await hub_accounts(request):
        status = state.sync.status(a["id"])
        if account in (None, a["id"]) and (hidden(a, status) or status.problem):
            why = (status.problem or {}).get("message") or "Not available just now."
            out[a["id"]] = {"name": (a.get("address") or a["id"])[:80], "why": why[:120]}
    return out


@router.get("/conversations")
async def conversations(
    request: Request,
    view: Literal["inbox", "drafts", "snoozed", "flagged"] = "inbox",
    account: str | None = None,
    folder: str | None = None,
    filter: Literal["all", "unread", "flagged"] = "all",
    before: str | None = None,
) -> dict:
    state = request.app.state
    if folder and not account:
        raise fail(422, "account_required", "Pick an account to open one of its folders.")
    if account:
        await address_of(request, account)  # an unknown account answers 404
    syncing = False
    if folder:
        state.sync.open_folder(account, folder)

        async def synced() -> bool:
            async with state.sessionmaker() as session:
                return await session.get(SyncRow, (account, folder)) is not None

        task = state.sync.opening(account, folder)
        if task is not None and before is None and not await synced():
            await asyncio.wait({task}, timeout=FIRST_WAIT)  # its newest rows, not an empty list
        syncing = state.sync.opening(account, folder) is not None or (
            not await synced() and not state.sync.status(account).problem
        )
    cursor = parse_cursor(before)
    visible, rows, more = await visible_rows(request, view, account, folder, filter, cursor)
    recent = state.now() - BACK_FOR
    if not folder:
        for account_id in visible:  # new mail in the inbox shows within seconds
            state.sync.open_folder(account_id, None)
            if view == "flagged":
                state.sync.watch_flagged(account_id)
                syncing = syncing or state.sync.searching_flagged(account_id)
    page = page_of(group(rows, recent), cursor)
    if (
        view != "flagged"  # every flagged mail the server has is in the cache already
        and cursor is not None
        and len(page) < PAGE
        and await older(request, visible, view, folder, cursor[0])
    ):
        visible, rows, more = await visible_rows(request, view, account, folder, filter, cursor)
        page = page_of(group(rows, recent), cursor)
    shown = [present(c) for c in page]
    await add_claims(request, shown)
    if view == "snoozed":
        await add_wake_times(state, shown)
    # a page of brought back threads only: the next one starts from the newest, so none is lost
    last = next((c for c in reversed(page) if not c["back_at"]), None)
    after = (
        cursor_of(last["sent_at"], last["account_id"], last["thread_id"])
        if last
        else cursor_of(datetime.max.replace(tzinfo=UTC), "", "")
    )
    return {
        "conversations": shown,
        "next": after if more and page else None,
        "syncing": syncing,
        "partial": list((await gaps(request, account)).values()),
    }


async def add_claims(request: Request, shown: list[dict]) -> None:
    """The name on each conversation: one query for the page, none for an unshared mailbox."""
    mine = {a["id"]: a for a in await hub_accounts(request) if claims.sharing(a)}
    me = identity_of(request).person
    async with request.app.state.sessionmaker() as session:
        held = await claims.of_threads(
            session, {(c["account_id"], c["thread_id"]) for c in shown if c["account_id"] in mine}
        )
    for c in shown:
        a = mine.get(c["account_id"])
        c["claim"] = claims.shown(held.get((c["account_id"], c["thread_id"])), a, me) if a else None


async def add_wake_times(state, shown: list[dict]) -> None:
    """A snoozed conversation says when it comes back."""
    async with state.sessionmaker() as session:
        jobs = (
            await session.scalars(
                select(JobRow).where(JobRow.kind == "snooze", JobRow.state == "pending")
            )
        ).all()
    wake = {(j.account_id, j.message_id): (iso(j.due_at.replace(tzinfo=UTC)), j.id) for j in jobs}
    for c in shown:
        found = [
            wake[(c["account_id"], m)] for m in c["message_ids"] if (c["account_id"], m) in wake
        ]
        c["wake_at"] = min(f[0] for f in found) if found else None
        c["wake_jobs"] = [f[1] for f in found]  # what Unsnooze cancels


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
    rows, problems, slow = [], [], []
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
            if not getattr(answer, "complete", True):
                slow.append(a["id"])
    found = sorted(group(rows), key=lambda c: c["sent_at"], reverse=True)
    return {"conversations": [present(c) for c in found], "problems": problems, "slow": slow}


@router.get("/search")
async def search(request: Request, q: str = "", account: str | None = None) -> dict:
    query = parse_query(q)
    if not (query.text or query.from_ or query.to or query.subject or query.has_attachment):
        return {"conversations": [], "problems": [], "partial": []}
    found = await search_accounts(request, query, account)
    named = await gaps(request, account)
    address = {a["id"]: a.get("address") or a["id"] for a in await hub_accounts(request)}
    for p in found["problems"]:  # an account the search asked and could not read
        named.setdefault(
            p["account_id"],
            {"name": address.get(p["account_id"], p["account_id"])[:80], "why": p["message"][:120]},
        )
    for account_id in found.pop("slow"):  # the time ran out before every folder was searched
        named.setdefault(
            account_id,
            {
                "name": address.get(account_id, account_id)[:80],
                "why": "Not every folder was searched in time. Narrow the search.",
            },
        )
    return found | {"partial": list(named.values())}


@router.get("/threads/{account_id}/{thread_id:path}")
async def thread(
    account_id: str,
    thread_id: str,
    request: Request,
    images: Annotated[list[str] | None, QueryParam()] = None,
    ids: Annotated[list[str] | None, QueryParam()] = None,
    last: Annotated[int | None, QueryParam(ge=1, le=200)] = None,
) -> dict:
    """`ids` lists the thread's message ids for a thread that is not in the cache (a search hit).
    Opening changes nothing: the reader marks it read with `POST /threads-read`."""
    state = request.app.state
    async with state.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(HeaderRow)
                .where(HeaderRow.account_id == account_id, HeaderRow.thread_id == thread_id)
                .order_by(HeaderRow.sent_at)
            )
        ).all()
    # a sent mail's stand-in has its body only in memory, until a restart
    cached = list(
        dict.fromkeys(
            r.message_id
            for r in rows
            if not r.message_id.startswith(PENDING)
            or state.sync.bodies.get((account_id, r.message_id))
        )
    )
    # a search hit older than the cached mails of its conversation is read too
    wanted = [i for i in dict.fromkeys(ids or []) if i and i not in cached][:20]
    wanted = [i for i in wanted if not i.startswith(PENDING)]
    total = len(wanted) + len(cached)
    if not total:
        raise fail(404, "not_found", "That conversation is no longer here.")
    omitted = max(0, total - last) if last else 0  # only the newest `last` are read
    if last:  # the search hit asked for is kept, the cached mails give way
        cached = cached[len(cached) - max(last - len(wanted), 0) :]
    message_ids = wanted + cached
    subject = rows[-1].subject if rows else ""

    own = await address_of(request, account_id)

    shown = set(images or [])  # `images` may be repeated: every listed message shows its images

    def read_one(raw: bytes, m: str) -> dict:
        return mail.read_message(
            raw, account_id=account_id, message_id=m, allow_images=m in shown, own_addr=own
        )

    messages = []
    lost = []  # mails deleted elsewhere whose row is still in the local list
    # a few raw mails at a time, never the whole thread; a large mail never stalls others
    for at in range(0, len(message_ids), THREAD_AT_ONCE):
        chunk = message_ids[at : at + THREAD_AT_ONCE]
        raws = await asyncio.gather(
            *[state.sync.raw(account_id, m) for m in chunk], return_exceptions=True
        )
        pairs = []
        for m, raw in zip(chunk, raws, strict=True):
            if isinstance(raw, ProviderError) and raw.code == "not_found":
                lost.append(m)
            elif isinstance(raw, BaseException):
                raise raw
            else:
                pairs.append((m, raw))
        del raws
        messages += await asyncio.to_thread(lambda p=pairs: [read_one(r, m) for m, r in p])
    if lost:
        await mail.update_cache(state.sessionmaker, account_id, lost)
        if not messages:
            raise fail(404, "not_found", "That conversation is no longer here.")
    if wanted:
        messages.sort(key=lambda m: m["sent_at"] or "")  # the older search hit goes first
    async with state.sessionmaker() as session:
        saved = {
            r.message_id: r
            for r in await session.scalars(
                select(InviteAnswerRow).where(
                    InviteAnswerRow.account_id == account_id,
                    InviteAnswerRow.message_id.in_(message_ids)
                    | InviteAnswerRow.uid.in_(
                        [m["invite"]["uid"] for m in messages if m["invite"]]
                    ),
                )
            )
        }
        added = set(
            await session.scalars(
                select(InviteAnswerRow.uid).where(
                    InviteAnswerRow.account_id == account_id, InviteAnswerRow.in_calendar
                )
            )
        )
    try:
        await invites.save_facts(
            state.sessionmaker,
            account_id,
            [(m["message_id"], m["invite"]) for m in messages if m["invite"]],
        )
    except Exception as error:  # noqa: BLE001 the facts only help Today, a failed write never stops a mail opening
        log.warning("Invitation facts not stored: %s", type(error).__name__)
    unread = {r.message_id: r.unread for r in rows}
    for message in messages:
        message["unread"] = unread.get(
            message["message_id"], True
        )  # the reader folds older mail that was read; one the cache lacks stays open
        invite = message["invite"]
        if not invite:
            continue
        # the answer follows the invitation, not the mail: a move gives the mail a new id
        row = saved.get(message["message_id"]) or next(
            (v for v in saved.values() if v.uid == invite["uid"] and v.start == invite["start"]),
            None,
        )
        if row is not None and not invite["cancelled"]:
            invite["answer"] = row.answer  # what the user answered here beats the mail's own
        # "Remove from Calendar" only for an event Email itself put there
        by_organizer = invite.pop("sent_by_organizer", False)
        invite["calendar"] = invite["cancelled"] and invite["uid"] in added and by_organizer
    answer = {"subject": subject, "messages": messages} | ({"omitted": omitted} if last else {})
    return answer | {"claim": (await claim_of(request, account_id, thread_id))[0]}


async def claim_of(request: Request, account_id: str, thread_id: str) -> tuple[dict | None, dict]:
    """What the conversation shows now, and its mailbox."""
    account = await account_of(request, account_id)
    shown = [{"account_id": account_id, "thread_id": thread_id}]
    await add_claims(request, shown)
    return shown[0]["claim"], account


class ClaimIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    instead_of: str | None = Field(default=None, max_length=200)  # who the person saw having it


async def claim_ground(request: Request, account_id: str, thread_id: str) -> tuple[dict, str]:
    """The shared mailbox and the person, or the plain refusal."""
    account = await account_of(request, account_id)
    me = identity_of(request).person
    async with request.app.state.sessionmaker() as session:
        known = await session.scalar(
            select(HeaderRow.thread_id).where(
                HeaderRow.account_id == account_id, HeaderRow.thread_id == thread_id
            )
        )
    if known is None:
        raise fail(404, "not_found", "That conversation is no longer here.")
    if me not in claims.sharing(account):
        raise fail(409, "not_shared", "Only a mailbox that other people use can be claimed.")
    return account, me


def claim_taken(held: dict | None) -> HTTPException:
    return HTTPException(
        409,
        {
            "code": "claim_taken",
            "message": f"{held['name']} has this now." if held else "Nobody has this now.",
            "claim": held,
        },
    )


@router.put("/threads/{account_id}/{thread_id:path}/claim")
async def claim(account_id: str, thread_id: str, body: ClaimIn, request: Request) -> dict:
    """I have this: a free conversation, or the one `instead_of` names, becomes the person's."""
    state = request.app.state
    account, me = await claim_ground(request, account_id, thread_id)
    # shortcut: a token call shows the token's name, the identity has no maker name, when tokens claim mail
    who = identity_of(request).name[:100]
    async with state.sessionmaker() as session:
        row = await session.get(ClaimRow, (account_id, thread_id))
    if row is not None and row.person_id == me:
        return {"claim": claims.shown(row, account, me)}
    # a name that lost the mailbox is free to take without asking
    stale = row is not None and row.person_id not in claims.sharing(account)
    instead = row.person_id if stale else body.instead_of
    record = await audit.begin(
        request,
        "mail_claim_takeover" if instead else "mail_claim",
        "mail",
        None,
        {"account": account["address"]},
    )
    async with state.sessionmaker() as session, session.begin():
        won = await claims.take(
            session,
            account_id,
            thread_id,
            me,
            who,
            state.now().astimezone(UTC).replace(tzinfo=None),
            instead,
        )
    await audit.finish(request, record, won, None if won else "Somebody else had it first.")
    held = (await claim_of(request, account_id, thread_id))[0]
    if not won:
        raise claim_taken(held)
    return {"claim": held}


@router.delete("/threads/{account_id}/{thread_id:path}/claim")
async def give_back(account_id: str, thread_id: str, request: Request) -> dict:
    """Gives back one's own; somebody else's stays."""
    state = request.app.state
    account, me = await claim_ground(request, account_id, thread_id)
    async with state.sessionmaker() as session:
        row = await session.get(ClaimRow, (account_id, thread_id))
    if row is not None and row.person_id == me:
        record = await audit.begin(
            request, "mail_claim_release", "mail", None, {"account": account["address"]}
        )
        async with state.sessionmaker() as session, session.begin():
            await claims.give_back(session, account_id, thread_id, me)
        await audit.finish(request, record, True)
    return {"claim": (await claim_of(request, account_id, thread_id))[0]}


@router.get("/assistant/pack")
async def assistant_pack_route() -> dict:
    return assistant_pack.PACK


def plain_text(m: dict) -> str:
    """The mail's text; a mail with only HTML gives its tags stripped (the HTML is already safe)."""
    if m["text"] or not m["html"]:
        return m["text"] or ""
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", m["html"])).split())


@router.get("/assistant/thread")
async def assistant_thread(account: str, thread_id: str, request: Request) -> dict:
    """One conversation as text, for the assistant: the person's question asked for it. No HTML,
    no remote images, no attachment contents; each text cut at TEXT_MAX characters."""
    await address_of(request, account)
    got = await thread(account, thread_id, request, last=THREAD_LAST)
    return {
        "subject": got["subject"],
        "messages": [
            {
                "from": f"{m['from_name']} <{m['from_addr']}>".strip(),
                "to": m["to"],
                "cc": m["cc"],
                "sent_at": m["sent_at"],
                "text": (text := plain_text(m))[:TEXT_MAX],
                "cut": len(text) > TEXT_MAX,
                "attachments": [
                    {k: a.get(k) for k in ("filename", "size", "content_type")}
                    for a in m["attachments"]
                ],
                "error": m.get("error"),
            }
            for m in got["messages"]
        ],
        "partial": [
            {"name": "Older messages", "why": f"{got['omitted']} older messages were left out."}
        ]
        if got["omitted"]
        else [],
    }


class ThreadIn(BaseModel):
    account_id: str
    thread_id: str


@router.post("/threads-read")
async def thread_read(body: ThreadIn, request: Request) -> dict:
    """Marks an opened conversation read; a POST, so a mail's image can never do it.
    A Viewer on someone else's mailbox only reads: opening it changes nothing for the others."""
    await address_of(request, body.account_id)
    me = identity_of(request)
    mine = next(
        (a.get("mine") for a in await hub_accounts(request) if a["id"] == body.account_id), False
    )
    if me is not None and not mine and not can(me, "email", "operator"):
        return {"done": 0}
    state = request.app.state
    async with state.sessionmaker() as session:
        marked = list(
            dict.fromkeys(
                await session.scalars(
                    select(HeaderRow.message_id).where(
                        HeaderRow.account_id == body.account_id,
                        HeaderRow.thread_id == body.thread_id,
                        HeaderRow.unread,
                    )
                )
            )
        )
    if marked:  # the server is told in the background; the reader never waits for it
        await mail.update_cache(state.sessionmaker, body.account_id, marked, unread=False)
        state.sync.mark_read(body.account_id, marked)
    return {"done": len(marked)}


@router.get("/messages/{account_id}/{message_id:path}/parts/{part}")
async def message_part(account_id: str, message_id: str, part: int, request: Request) -> Response:
    raw = await request.app.state.sync.raw(account_id, message_id)
    found = await asyncio.to_thread(mail.part_of, raw, part)
    if found is None:
        raise fail(404, "not_found", "That attachment is not in the message.")
    inline = bool(found.get("Content-ID")) and found.get_content_maintype() == "image"
    name = mail.attachment_name(found) or "attachment"
    return Response(
        mail.data_of(found),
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
    message_ids: list[str] = Field(max_length=5000)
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
    ids = [i for i in dict.fromkeys(body.message_ids) if not i.startswith(PENDING)]
    if not ids:
        return {"done": 0}
    address = await address_of(request, body.account_id)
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
                {"archive": "no_archive_folder", "trash": "no_trash_folder"}.get(
                    body.action, "no_target_folder"
                ),
                {
                    "archive": "This account has no Archive folder.",
                    "trash": "This account has no Trash folder.",
                }.get(body.action, "That folder is not in this account."),
            )
    record: int | None = None
    partial: list[str] = []
    kind = "trash" if target is not None and target.role == "trash" else body.action

    async def work(provider) -> None:
        nonlocal record
        if body.action == "delete" and not provider.supports_delete_forever:
            raise fail(409, "delete_not_supported", "This account can only move mail to Trash.")
        if kind in ("trash", "delete") and record is None:
            record = await audit.begin(
                request,
                "mail_trash" if kind == "trash" else "mail_delete",
                "mail",
                None,
                {"account": address, "messages": len(ids)},
            )
        if body.action in FLAGS:
            await provider.set_flags(ids, **FLAGS[body.action])
        elif body.action == "delete":
            await provider.delete_forever(ids)
        else:
            try:
                moved = await provider.move(
                    ids, Folder(target.folder_id, target.name, target.role, None)
                )
                if getattr(moved, "left", 0):
                    partial.extend(moved.old)
                    raise ProviderError(
                        "partly_moved",
                        f"{moved.left} of {len(ids)} mails could not be moved. Try again.",
                    )
            except Exception as error:
                partial.extend(getattr(error, "moved", []))  # moved before it failed
                raise

    try:
        with state.sync.local(body.account_id, ids):
            await state.sync.use(body.account_id, work)
    except BaseException as error:
        if partial:
            await mail.update_cache(state.sessionmaker, body.account_id, partial)
            await drop_wake_ups(state, body.account_id, partial)
            state.sync.refresh(body.account_id)
        if record is not None:
            await audit.finish(request, record, False, getattr(error, "message", None))
        raise
    if record is not None:
        await audit.finish(request, record, True)
    if body.action not in FLAGS:  # a snoozed mail that was removed or moved must not wake up
        await drop_wake_ups(state, body.account_id, ids)
    await mail.update_cache(state.sessionmaker, body.account_id, ids, **FLAGS.get(body.action, {}))
    if body.action not in FLAGS:
        state.sync.refresh(
            body.account_id
        )  # the mail is listed in its new folder and the counts follow
    return {"done": len(ids)}


async def drop_wake_ups(state, account_id: str, ids: list[str]) -> None:
    async with state.sessionmaker() as session, session.begin():
        await session.execute(
            delete(JobRow).where(
                JobRow.account_id == account_id,
                JobRow.kind == "snooze",
                JobRow.state == "pending",
                JobRow.message_id.in_(ids),
            )
        )


class FolderIn(BaseModel):
    account_id: str
    name: str = ""


USER_ROLES = ("other", "label")  # Inbox, Sent, Trash and the other system folders stay as they are


def clean_name(name: str) -> str:
    name = name.strip()
    if not name or len(name) > 100 or "/" in name or "\\" in name or not name.isprintable():
        raise fail(
            422, "bad_folder_name", "Give the folder a name without slashes, up to 100 characters."
        )
    return name


async def change_folders(request: Request, account_id: str, action, work):
    """Audits, runs `work(provider, rows)` on the account, then brings the cached folder list in
    line with what the server says."""
    state = request.app.state
    address = await address_of(request, account_id)
    async with state.sessionmaker() as session:
        rows = (
            await session.scalars(select(FolderRow).where(FolderRow.account_id == account_id))
        ).all()
    record = await audit.begin(request, action, "mail", None, {"account": address})

    async def run(provider):
        result = await work(provider, rows)
        folders = await provider.folders()
        async with state.sessionmaker() as session, session.begin():
            await cache.write_folders(session, account_id, folders)
        return result

    try:
        result = await state.sync.use(account_id, run)
    except BaseException as error:
        await audit.finish(request, record, False, getattr(error, "message", None))
        raise
    await audit.finish(request, record, True)
    return result


def own_folder(rows, folder_id: str):
    row = next((r for r in rows if r.folder_id == folder_id), None)
    if row is None:
        raise fail(404, "folder_not_found", "That folder is not in this account.")
    if row.role not in USER_ROLES:
        raise fail(409, "system_folder", "Inbox, Sent, Trash and the other built in folders stay.")
    if row.parent or any(r.parent == folder_id for r in rows):
        raise fail(409, "nested_folder", "Only top level folders can be renamed or deleted here.")
    return row


def free_name(rows, name: str, ignore: str | None = None) -> None:
    if any(r.name.lower() == name.lower() and r.folder_id != ignore for r in rows):
        raise fail(409, "folder_exists", "This account already has a folder with that name.")


@router.post("/folders", status_code=201)
async def create_folder(body: FolderIn, request: Request) -> dict:
    name = clean_name(body.name)

    async def work(provider, rows):
        free_name(rows, name)
        made = await provider.create_folder(name)
        cache.folder_made(body.account_id, made)
        return {"folder_id": made.folder_id, "name": made.name}

    return await change_folders(request, body.account_id, "mail_folder_add", work)


@router.patch("/folders/{account_id}/{folder_id:path}")
async def rename_folder(account_id: str, folder_id: str, body: FolderIn, request: Request) -> dict:
    name = clean_name(body.name)

    async def work(provider, rows):
        row = own_folder(rows, folder_id)
        free_name(rows, name, folder_id)
        made = await provider.rename_folder(Folder(row.folder_id, row.name, row.role, None), name)
        if made.folder_id != folder_id:  # IMAP: the id is the name, the old one may still be listed
            cache.folder_deleted(account_id, folder_id)
        cache.folder_made(account_id, made)
        return {"folder_id": made.folder_id, "name": made.name}

    return await change_folders(request, account_id, "mail_folder_change", work)


@router.delete("/folders/{account_id}/{folder_id:path}")
async def delete_folder(account_id: str, folder_id: str, request: Request) -> dict:
    async def work(provider, rows):
        row = own_folder(rows, folder_id)
        trash = next((r for r in rows if r.role == "trash"), None)
        cache.folder_deleted(
            account_id, folder_id
        )  # before the call: a sync in flight must not re-add it
        try:
            await provider.delete_folder(
                Folder(row.folder_id, row.name, row.role, None),
                trash and Folder(trash.folder_id, trash.name, trash.role, None),
            )
        except BaseException:
            cache.folder_restored(account_id, folder_id)
            raise
        return {"done": True}

    result = await change_folders(request, account_id, "mail_folder_remove", work)
    request.app.state.sync.refresh(account_id)  # Trash now holds the mail
    return result


_draft_locks: dict[tuple[str, str], asyncio.Lock] = {}  # saves of one draft run one at a time


async def read_upload(upload, left: int) -> bytes:
    """The file in chunks; refused as soon as the attachments together pass the limit."""
    chunks: list[bytes] = []
    while chunk := await upload.read(1024 * 1024):
        left -= len(chunk)
        if left < 0:
            raise fail(413, "too_large", "Attachments are larger than 25 MB.")
        chunks.append(chunk)
    return b"".join(chunks)


class DraftFields(BaseModel):
    """The fields of a saved draft: from a form (the editor, with files) or JSON (a change prepared
    in the assistant window, which carries no files)."""

    account_id: str
    mode: compose.Mode = "new"
    reply_to: str | None = None
    to: str = ""
    cc: str = ""
    bcc: str = ""
    subject: str = ""
    body: str = ""
    draft_id: str | None = None
    tz: str | None = None
    keep: list[str] | None = None
    from_address: str | None = Field(
        None, max_length=320
    )  # one of the account's send-from addresses


async def draft_form(request: Request) -> tuple[DraftFields, list[UploadFile]]:
    try:
        if "json" in request.headers.get("content-type", ""):
            return DraftFields.model_validate(await request.json()), []
        form = await request.form()
        data = {k: form.get(k) for k in DraftFields.model_fields if k != "keep" and k in form}
        data["keep"] = form.getlist("keep") or None
        return DraftFields.model_validate(data), [
            f for f in form.getlist("files") if hasattr(f, "read")
        ]
    except ValueError as error:  # bad JSON or a field of the wrong kind
        raise fail(422, "invalid_draft", "The draft's fields are not valid.") from error


@router.post("/drafts")
async def save_draft(
    request: Request, sent: Annotated[tuple[DraftFields, list[UploadFile]], Depends(draft_form)]
) -> dict:
    """Saves the draft on the provider, replacing `draft_id` when given. `keep` names the attachments
    of that saved draft to carry over, so a reopened draft keeps its files.
    shortcut: new files are sent again with every save; upgrade when large drafts make autosave slow."""
    fields, files = sent
    account_id, mode, reply_to, draft_id = (
        fields.account_id,
        fields.mode,
        fields.reply_to,
        fields.draft_id,
    )
    to, cc, bcc, subject, body, tz, keep = (
        fields.to,
        fields.cc,
        fields.bcc,
        fields.subject,
        fields.body,
        fields.tz,
        fields.keep,
    )
    state = request.app.state
    account = await account_of(request, account_id)
    address = account["address"]
    # the list is only needed to pick another address or to know every own address of a reply
    other = bool(fields.from_address) and fields.from_address.lower() != address.lower()
    list_ = [{"address": address, "name": account["name"]}]
    if other or mode != "new":
        try:  # a picked address is checked for real: a slow Google must not say "not yours"
            list_ = await senders.listed(
                state, account_id, account["provider"], address, account["name"], soft=not other
            )
        except ProviderError:
            raise fail(
                503,
                "provider_down",
                "Google is not answering, so the address could not be checked. "
                "The draft is saved on the next try.",
            ) from None
    used, used_name = address, ""
    if other:
        found = next(
            (s for s in list_ if s["address"].lower() == fields.from_address.lower()), None
        )
        if found is None:
            raise fail(422, "sender_not_yours", senders.NOT_YOURS)
        used, used_name = found["address"], found["name"]
    uploads: list[compose.Upload] = []
    left = compose.LIMIT
    for f in files:
        data = await read_upload(f, left)
        left -= len(data)
        uploads.append(compose.Upload(f.filename or "", f.content_type or "", data))
    async with state.sessionmaker() as session:
        signature = await session.get(SignatureRow, account_id)
        if draft_id and await session.scalar(
            select(JobRow.id).where(
                JobRow.account_id == account_id,
                JobRow.kind == "send_later",
                JobRow.message_id == draft_id,
                JobRow.state.in_(("running", "sending")),
            )
        ):
            raise fail(409, "being_sent", "This mail is being sent right now.")

    async def save(provider) -> str:
        carried: list[compose.Upload] = []
        if keep and draft_id:
            try:
                old = await asyncio.to_thread(mail.parse, await provider.draft(draft_id))
            except ProviderError as error:
                if error.code != "not_found":  # a passing error must not drop the files
                    raise
                old = None  # the old draft is gone: nothing to carry over
            wanted = list(
                keep
            )  # each name is carried once, so a new file of the same name stays separate
            for part in mail.parts_of(old) if old else []:
                name = mail.attachment_name(part)
                if name in wanted:
                    wanted.remove(name)
                    carried.append(
                        compose.Upload(
                            name,
                            "application/octet-stream"
                            if part.get_content_type() == "message/rfc822"
                            else part.get_content_type(),
                            mail.data_of(part),
                        )
                    )
            if sum(len(u.data) for u in carried + uploads) > compose.LIMIT:
                raise fail(413, "too_large", "Attachments are larger than 25 MB.")
        thread = None
        if draft_id and not (reply_to and mode != "new"):  # keep the old draft's thread headers
            try:
                head = await asyncio.to_thread(mail.parse, await provider.draft(draft_id))
                if head["In-Reply-To"]:
                    thread = (
                        str(head["In-Reply-To"]),
                        str(head["References"] or head["In-Reply-To"]),
                    )
            except ProviderError as problem:
                if problem.code == "not_found":  # another tab already replaced or removed it
                    raise fail(
                        409, "draft_changed", "This draft was changed in another tab."
                    ) from None
                raise  # any other error must not silently drop the thread
            except mail.Unreadable:
                pass  # an unreadable old draft has no thread to keep
        original = None
        if reply_to and mode != "new":
            try:
                original = await asyncio.to_thread(mail.parse, await provider.raw(reply_to))
            except mail.Unreadable as problem:
                raise fail(422, "too_complex", str(problem)) from None
        message = compose.build_message(
            compose.DraftIn(to, cc, bcc, subject, body),
            from_addr=used,
            from_name=used_name,
            mine=[s["address"] for s in list_],
            signature=signature.text if signature and signature.text else None,
            original=original,
            mode=mode,
            uploads=carried + uploads,
            now=state.now(),
            tz=tz,
            thread=thread,
        )
        return await provider.save_draft(message, draft_id)

    try:
        if draft_id:  # overlapping autosaves of one draft would leave copies
            if len(_draft_locks) > 500:
                for key in [k for k, v in _draft_locks.items() if not v.locked()]:
                    del _draft_locks[key]
            async with _draft_locks.setdefault((account_id, draft_id), asyncio.Lock()):
                saved = await state.sync.use(account_id, save)
        else:
            saved = await state.sync.use(account_id, save)
    except compose.BadAddress as error:
        raise fail(422, "invalid_address", f'"{error}" is not an email address.') from None
    except mail.Unreadable as error:
        raise fail(422, "unreadable", str(error)) from None
    except ValueError:  # a line break in the subject or a bad content type
        raise fail(
            422, "invalid_header", "The subject or an attachment name is not valid."
        ) from None
    if draft_id and saved != draft_id:  # a scheduled draft keeps its schedule on the new copy
        async with state.sessionmaker() as session, session.begin():
            await session.execute(
                update(JobRow)
                .where(
                    JobRow.account_id == account_id,
                    JobRow.kind == "send_later",
                    JobRow.message_id == draft_id,
                    JobRow.state.in_(("pending", "missed", "failed", "unsure")),
                )
                .values(message_id=saved)
            )
    state.sync.refresh(account_id)  # Drafts lists the saved copy soon
    return {"account_id": account_id, "draft_id": saved, "saved_at": iso(state.now())}


@router.delete("/drafts/{account_id}/{draft_id:path}", status_code=204)
async def delete_draft(account_id: str, draft_id: str, request: Request) -> Response:
    await request.app.state.sync.use(account_id, lambda p: p.delete_draft(draft_id))
    request.app.state.sync.refresh(account_id)
    return Response(status_code=204)


class SendIn(BaseModel):
    account_id: str
    draft_id: str
    thread_id: str | None = Field(None, max_length=1000)  # the conversation a reply answers


@router.post("/send", status_code=204)
async def send(body: SendIn, request: Request) -> Response:
    await address_of(request, body.account_id)
    try:
        kept = await send_draft(
            request.app.state,
            body.account_id,
            body.draft_id,
            actor=actor_of(request),
            thread_id=body.thread_id,
        )
    except SendBusy:
        raise fail(409, "already_sending", "This mail is already being sent.") from None
    except NoRecipient:
        raise fail(422, "no_recipient", "Add at least one recipient before sending.") from None
    except senders.SenderNotYours as error:
        raise fail(422, "sender_not_yours", error.message) from None
    except AuditUnavailable:
        raise fail(
            503,
            "audit_unavailable",
            "Not sent: OmniKrux could not write the audit record. Your draft is kept.",
        ) from None
    except MailSendError as error:
        if error.code == "unsure":  # a schedule on this draft must not send it a second time
            async with request.app.state.sessionmaker() as session, session.begin():
                await session.execute(
                    update(JobRow)
                    .where(
                        JobRow.account_id == body.account_id,
                        JobRow.kind == "send_later",
                        JobRow.message_id == body.draft_id,
                        JobRow.state.in_(("pending", "missed", "failed")),
                    )
                    .values(state="unsure")
                )
        raise fail(413 if error.code == "too_large" else 502, error.code, error.message) from None
    # 204 with a header: the mail went out, but its copy could not be filed in Sent
    return Response(status_code=204, headers={} if kept else {"X-Sent-Copy": "missing"})


class SignatureIn(BaseModel):
    text: str = Field(max_length=2000)
    version: str | None = None


@router.get("/signatures/{account_id}")
async def get_signature(account_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        row = await session.get(SignatureRow, account_id)
    text = row.text if row else ""
    return {"text": text, "version": stamp(text)}


@router.put("/signatures/{account_id}")
async def put_signature(account_id: str, body: SignatureIn, request: Request) -> dict:
    address = await address_of(request, account_id)
    record = await audit.begin(
        request, "signature_change", "signature", address, {"account": address}
    )
    try:
        async with (
            guard(f"signature:{account_id}"),
            request.app.state.sessionmaker() as session,
            session.begin(),
        ):
            row = await session.get(SignatureRow, account_id)
            check(body.version, stamp(row.text if row else ""))
            if row is None:
                session.add(SignatureRow(account_id=account_id, text=body.text))
            else:
                row.text = body.text
    except BaseException:
        await audit.finish(request, record, False)
        raise
    await audit.finish(request, record, True)
    return {"text": body.text, "version": stamp(body.text)}


class SenderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    address: str = Field(max_length=320)
    name: str = Field(max_length=100)


class SendersIn(BaseModel):
    senders: list[SenderIn] = Field(max_length=senders.MAX)
    version: str | None = None


async def senders_out(request: Request, account_id: str) -> dict:
    account = await account_of(request, account_id)
    args = (request.app.state, account_id, account["provider"], account["address"], account["name"])
    try:
        found, partial = await senders.listed(*args, soft=False), False
    except (
        ProviderError
    ):  # Google did not answer: only the own address, and the page is told it is not the whole list
        found, partial = await senders.listed(*args), True
    me = identity_of(request)
    editable = account["provider"] != "google" and (
        bool(account.get("mine")) or (me is not None and can(me, "email", "admin"))
    )
    return {"senders": found, "editable": editable, "version": stamp(found[1:]), "partial": partial}


@router.get("/senders/{account_id}")
async def get_senders(account_id: str, request: Request) -> dict:
    return await senders_out(request, account_id)


@router.put("/senders/{account_id}")
async def put_senders(account_id: str, body: SendersIn, request: Request) -> dict:
    """The typed list of an account that is not Google's. Only its owner or an Email Admin."""
    now = await senders_out(request, account_id)
    if not now["editable"]:
        raise fail(403, "not_editable", "These addresses can't be changed here.")
    account = await account_of(request, account_id)
    items = senders.clean([i.model_dump() for i in body.senders], account["address"])
    if items is None:
        raise fail(
            422,
            "invalid_sender",
            "One address or name is not valid. Use one plain address and no line breaks.",
        )
    record = await audit.begin(
        request,
        "mail_sender_change",
        "sender",
        account["address"],
        {"account": account["address"], "count": len(items)},
    )
    try:
        async with guard(f"senders:{account_id}"):
            check(body.version, (await senders_out(request, account_id))["version"])
            async with request.app.state.sessionmaker() as session, session.begin():
                await senders.replace(session, account_id, items)
    except BaseException:
        await audit.finish(request, record, False)
        raise
    await audit.finish(request, record, True)
    return await senders_out(request, account_id)


SHORTCUT_TAKEN = ("shortcut_taken", "Another template already uses that shortcut.")


@router.get("/templates")
async def get_templates(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        return {"templates": await templates.list_templates(session)}


async def change_template(request: Request, action: str, name: str, work) -> dict | None:
    """Audit first, then the change, then close the record; `work(session)` makes the change."""
    record = await audit.begin(request, action, "template", name, None)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            result = await work(session)
    except templates.ShortcutTaken:
        await audit.finish(request, record, False, SHORTCUT_TAKEN[1])
        raise fail(409, *SHORTCUT_TAKEN) from None
    except templates.Gone:
        await audit.finish(request, record, False, "That template is gone.")
        raise fail(404, "not_found", "That template is gone.") from None
    except HTTPException:  # 409 changed: the audit record is closed as failed
        await audit.finish(request, record, False, "Changed by someone else.")
        raise
    await audit.finish(request, record, True)
    return result


@router.post("/templates", status_code=201)
async def add_template(body: templates.TemplateIn, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        if await templates.taken(session, body.shortcut):
            raise fail(409, *SHORTCUT_TAKEN)
    return await change_template(
        request, "template_add", body.name, lambda s: templates.save(s, body)
    )


@router.put("/templates/{template_id}")
async def change_template_route(
    template_id: int, body: templates.TemplateIn, request: Request
) -> dict:
    async with request.app.state.sessionmaker() as session:
        row = await session.get(TemplateRow, template_id)
        if row is None:
            raise fail(404, "not_found", "That template is gone.")
        if await templates.taken(session, body.shortcut, template_id):
            raise fail(409, *SHORTCUT_TAKEN)
    async with guard(f"template:{template_id}"):
        return await change_template(
            request, "template_change", body.name, lambda s: templates.save(s, body, template_id)
        )


@router.delete("/templates/{template_id}", status_code=204)
async def remove_template(template_id: int, request: Request) -> Response:
    async with request.app.state.sessionmaker() as session:
        row = await session.get(TemplateRow, template_id)
    if row is None:
        raise fail(404, "not_found", "That template is gone.")

    async def drop(session):
        await session.execute(delete(TemplateRow).where(TemplateRow.id == template_id))

    await change_template(request, "template_remove", row.name, drop)
    return Response(status_code=204)


class SnoozeIn(BaseModel):
    account_id: str
    message_ids: list[str]
    until: datetime
    tz: str


class ScheduleIn(BaseModel):
    account_id: str
    draft_id: str
    due_at: datetime
    tz: str


def in_past() -> HTTPException:
    return fail(422, "time_in_past", "Pick a time in the future.")


@router.post("/snooze")
async def snooze(body: SnoozeIn, request: Request) -> dict:
    await address_of(request, body.account_id)
    try:
        jobs = await request.app.state.jobs.snooze(
            body.account_id, body.message_ids, body.until, body.tz
        )
    except TimeInPast:
        raise in_past() from None
    return {"snoozed": len(jobs), "jobs": jobs}


@router.delete("/snooze/{job_id}", status_code=204)
async def unsnooze(job_id: int, request: Request) -> Response:
    await job_in_reach(request, job_id)
    await request.app.state.jobs.unsnooze(job_id)
    return Response(status_code=204)


@router.post("/scheduled")
async def schedule(body: ScheduleIn, request: Request) -> dict:
    address = await address_of(request, body.account_id)
    state = request.app.state
    try:
        head = mail.parse(await state.sync.use(body.account_id, lambda p: p.draft(body.draft_id)))
    except (ProviderError, AccountProblem, mail.Unreadable):
        head = None  # the job below reports a draft that is gone
    details = mail_facts(
        address, *(str(head[h] or "") for h in ("To", "Cc", "Bcc")) if head else ()
    )
    record = await audit.begin(request, "mail_schedule", "mail", None, details)
    try:
        job_id = await state.jobs.schedule(body.account_id, body.draft_id, body.due_at, body.tz)
    except BaseException as error:
        await audit.finish(request, record, False, getattr(error, "message", None))
        if isinstance(error, TimeInPast):
            raise in_past() from None
        raise
    await audit.finish(request, record, True)
    return {"id": job_id}


def row_state(row: JobRow) -> dict:
    """`pending`, `missed` or `failed`, and for the last two the sentence that says why."""
    if row.state not in ("missed", "unsure", "failed"):
        return {"state": "pending"}
    stored = json.loads(row.note or "{}").get("reason")
    if row.state == "failed":
        why = "OmniKrux tried several times and could not send it."
    elif row.state == "unsure":
        why = "The send was not confirmed, so it may have gone out. Check Sent first."
    else:
        why = stored or "It was more than an hour late, so it was held back."
    out = {"state": "failed" if row.state == "failed" else "missed", "reason": why}
    return {**out, "unsure": True} if row.state == "unsure" else out


@router.get("/scheduled")
async def scheduled(request: Request) -> dict:
    mine = [a["id"] for a in await hub_accounts(request)]
    async with request.app.state.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(JobRow)
                .where(
                    JobRow.kind == "send_later",
                    JobRow.account_id.in_(mine),
                    JobRow.state.in_(
                        ("pending", "running", "sending", "unsure", "missed", "failed")
                    ),
                )
                .order_by(JobRow.due_at)
            )
        ).all()
    return {
        "jobs": [
            {
                "id": r.id,
                "account_id": r.account_id,
                "draft_id": r.message_id,
                "due_at": iso(r.due_at.replace(tzinfo=UTC)),
                "tz": r.tz,
                **row_state(r),
                **{k: v for k, v in json.loads(r.note or "{}").items() if k != "reason"},
            }
            for r in rows
        ]
    }


class RescheduleIn(BaseModel):
    due_at: datetime
    tz: str


@router.put("/scheduled/{job_id}")
async def change_time(job_id: int, body: RescheduleIn, request: Request) -> dict:
    """`{"result": "changed" | "gone" | "running"}`; the job stays one job, never passing through
    Drafts, and a mail being sent is not touched."""
    job, address = await job_in_reach(request, job_id)
    if job is None:
        return {"result": "gone"}
    note = json.loads(job.note or "{}")
    details = mail_facts(address, note.get("to", ""))
    record = await audit.begin(request, "mail_schedule_change", "mail", None, details)
    try:
        result = await request.app.state.jobs.reschedule(job_id, body.due_at, body.tz)
    except BaseException as error:
        await audit.finish(request, record, False, getattr(error, "message", None))
        if isinstance(error, TimeInPast):
            raise in_past() from None
        raise
    await audit.finish(
        request, record, result == "changed", None if result == "changed" else result
    )
    return {"result": result}


@router.post("/scheduled/{job_id}/send-now")
async def send_now(job_id: int, request: Request) -> dict:
    """`{"result": "sent" | "gone" | "running"}`: what really happened to the job."""
    await job_in_reach(request, job_id)
    try:
        result = await request.app.state.jobs.send_now(job_id, actor=actor_of(request))
    except NoRecipient:
        raise fail(422, "no_recipient", "Add at least one recipient before sending.") from None
    except AuditUnavailable:
        raise fail(
            503,
            "audit_unavailable",
            "Not sent: OmniKrux could not write the audit record. Your draft is kept.",
        ) from None
    except MailSendError as error:
        raise fail(413 if error.code == "too_large" else 502, error.code, error.message) from None
    return {"result": result}


@router.delete("/scheduled/{job_id}")
async def discard(job_id: int, request: Request, keep_draft: bool = False) -> dict:
    """`{"result": "discarded" | "unscheduled" | "gone" | "running"}`; a mail being sent is not
    touched. `keep_draft` only takes it off the schedule, so it can be edited."""
    job, address = await job_in_reach(request, job_id)
    jobs = request.app.state.jobs
    if job is None:
        return {"result": await jobs.discard(job_id)}
    note = json.loads(job.note or "{}")
    details = mail_facts(address, note.get("to", ""))
    if keep_draft:
        details["draft_kept"] = True
    record = await audit.begin(request, "mail_schedule_discard", "mail", None, details)
    try:
        result = await (jobs.unschedule if keep_draft else jobs.discard)(job_id)
    except BaseException as error:
        await audit.finish(request, record, False, getattr(error, "message", None))
        raise
    done = result in ("discarded", "unscheduled")
    await audit.finish(request, record, done, None if done else result)
    return {"result": result}


class AnswerIn(BaseModel):
    answer: invites.Answer


@router.post("/invites/{account_id}/{message_id:path}")
async def answer_invite(account_id: str, message_id: str, body: AnswerIn, request: Request) -> dict:
    state = request.app.state
    account = next((a for a in await hub_accounts(request) if a["id"] == account_id), None)
    if account is None:
        raise fail(404, "account_not_found", "This account is no longer in OmniKrux.")
    if "mail.send" in account["missing"]:
        raise fail(
            403,
            "need_not_granted",
            "This account is read only. Sign in again in Settings to let Email send from it.",
        )
    if account["provider"] != "imap" and "calendar" in account["missing"]:
        raise fail(
            403,
            "need_not_granted",
            "Sign in again in Settings to let Email answer invitations from this account.",
        )
    raw = await state.sync.raw(account_id, message_id)
    try:
        message = await asyncio.to_thread(mail.parse, raw)
    except mail.Unreadable:
        raise fail(404, "not_found", "That message has no invitation to answer.") from None
    invite = invites.read_invite(message, account["address"])
    if invite is None or invite["cancelled"]:
        raise fail(404, "not_found", "That message has no invitation to answer.")
    organizer = invite["organizer_addr"]
    senders = {a.lower() for name in ("From", "Reply-To") for a in mail.addresses(message, name)}
    if not compose.ADDRESS.fullmatch(organizer) or organizer.lower() not in senders:
        # the answer goes to the organizer: only to the one who sent the mail, never elsewhere
        raise fail(
            409,
            "not_from_organizer",
            "Email answers an invitation only when its organizer sent it. "
            "This one came from someone else.",
        )
    record = await audit.begin(
        request,
        "invite_answer",
        "invite",
        None,
        {"account": account["address"], "answer": body.answer},
    )
    try:
        if account["provider"] == "imap":
            reply = invites.reply_message(
                invites.calendar_bytes(message), account["address"], body.answer, invite
            )
            await invites.send_reply(state, account_id, reply)
        else:
            await state.sync.use(
                account_id,
                lambda p: p.rsvp(message_id, invite["uid"], body.answer),
                need="calendar",
            )
    except MailSendError as error:
        await audit.finish(request, record, False, error.message)
        raise fail(502, error.code, error.message) from None
    except ValueError:  # the invitation's own lines are not valid (a bad SEQUENCE, say)
        await audit.finish(request, record, False, "The invitation could not be read.")
        raise fail(422, "unreadable", "This invitation could not be read.") from None
    except BaseException as error:
        await audit.finish(request, record, False, getattr(error, "message", None))
        raise
    await audit.finish(request, record, True)
    in_calendar = False
    # Reply-To is free for any sender to set, so only the From address may touch Calendar
    from_organizer = organizer.lower() in {a.lower() for a in mail.addresses(message, "From")}
    if (
        from_organizer
        and body.answer == "decline"
        and invite["uid"] in await added_uids(state, account_id)
    ):
        # declining an event Email added takes it back out of Calendar; if that fails it stays ours
        outcome, _ = await invites.calendar_call(
            state.hub,
            "POST",
            "invites/cancel",
            {"uid": invite["uid"], "organizer": organizer},
            identity_of(request),
        )
        in_calendar = outcome not in ("ok", "gone")
    calendar = None
    if from_organizer:
        calendar = await invites.add_to_calendar(
            state.hub,
            account["provider"],
            invites.calendar_bytes(message),
            body.answer,
            account["address"],
            identity_of(request),
        )
    if body.answer != "decline":
        in_calendar = account["provider"] == "imap" and (
            (bool(calendar) and calendar["state"] == "added")
            # Calendar was down this time: an event it already holds stays ours to remove
            or invite["uid"] in await added_uids(state, account_id)
        )
    async with state.sessionmaker() as session, session.begin():
        await session.execute(  # one answer per invitation, whichever id the mail had
            delete(InviteAnswerRow).where(
                InviteAnswerRow.account_id == account_id,
                InviteAnswerRow.uid == invite["uid"],
                InviteAnswerRow.start == invite["start"],
                InviteAnswerRow.message_id != message_id,
            )
        )
        await session.merge(
            InviteAnswerRow(
                account_id=account_id,
                message_id=message_id,
                uid=invite["uid"],
                start=invite["start"],
                answer=invites.DONE[body.answer],
                in_calendar=in_calendar,
            )
        )
    return {"answer": invites.DONE[body.answer], "calendar": calendar}


async def added_uids(state, account_id: str) -> set[str]:
    async with state.sessionmaker() as session:
        return set(
            await session.scalars(
                select(InviteAnswerRow.uid).where(
                    InviteAnswerRow.account_id == account_id, InviteAnswerRow.in_calendar
                )
            )
        )


class RemoveIn(BaseModel):
    uid: str = Field(min_length=1, max_length=1000)
    organizer: str = Field(min_length=1, max_length=1000)


@router.post("/invites-remove")
async def remove_from_calendar(body: RemoveIn, request: Request) -> dict:
    """The user pressed "Remove from Calendar" on a cancellation: Calendar deletes its copy."""
    mine = [a["id"] for a in await hub_accounts(request)]
    async with request.app.state.sessionmaker() as session:
        added = await session.scalar(
            select(InviteAnswerRow.uid).where(
                InviteAnswerRow.uid == body.uid,
                InviteAnswerRow.in_calendar,
                InviteAnswerRow.account_id.in_(mine),
            )
        )
    if added is None:  # only an event this person's own mail put in the calendar
        raise fail(404, "not_found", "That event is not in the calendar.")
    outcome, _ = await invites.calendar_call(
        request.app.state.hub,
        "POST",
        "invites/cancel",
        {"uid": body.uid, "organizer": body.organizer},
        identity_of(request),
    )
    if outcome in ("ok", "gone"):
        async with request.app.state.sessionmaker() as session, session.begin():
            await session.execute(
                update(InviteAnswerRow)
                .where(InviteAnswerRow.uid == body.uid)
                .values(in_calendar=False)
            )
    if outcome == "ok":
        return {"removed": True}
    words = {
        "gone": (404, "not_found", "That event is not in the calendar."),
        "conflict": (409, "invite_conflict", "That event belongs to someone else, so it was kept."),
        "choose": (409, "no_invite_calendar", "No calendar is chosen for email invites."),
        "down": (503, "calendar_down", "Calendar did not answer. Try again in a moment."),
    }
    raise fail(*words.get(outcome, (502, "calendar_failed", "The event could not be removed.")))


# last: the plan steps import the checks defined above
from omnikrux.email import assistant_plan

# Added to this router itself, not included: an included router is one opaque entry, and the hub
# can only let the assistant reach a plan step it finds by its full path.
for plan_route in assistant_plan.router.routes:
    router.add_api_route(plan_route.path, plan_route.endpoint, methods=sorted(plan_route.methods))
