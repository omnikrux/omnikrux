"""Dry-run plan steps for the assistant's changes to Email (X169): a draft or a reply saved as a
draft, message actions, snooze and its end, a new folder, a new template.

Each step runs the checks of the write route it stands for, through the same functions, and stores
nothing, audits nothing and sends nothing. Mail is never sent from here: there is no plan for
`/send` or `/scheduled`, and nothing is deleted for good. The person applies through the write
route; the answer's `apply` is the body it gets."""

import asyncio
from datetime import UTC
from email.utils import getaddresses
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select

from omnikrux.appkit_plan import answer
from omnikrux.email import compose, mail, templates
from omnikrux.email.jobs import TimeInPast, zone_of
from omnikrux.email.models import FolderRow, HeaderRow, JobRow, SignatureRow
from omnikrux.email.providers import ProviderError
from omnikrux.email.router import SHORTCUT_TAKEN as _TAKEN
from omnikrux.email.router import (
    DraftFields,
    FolderIn,
    SnoozeIn,
    address_of,
    clean_name,
    fail,
    free_name,
    in_past,
    job_in_reach,
)
from omnikrux.email.sync import PENDING

router = APIRouter()
LISTED = 30  # mails named in an answer; the count says the rest


class ActionArgs(BaseModel):
    account_id: str
    message_ids: list[str] = Field(min_length=1, max_length=200)
    action: Literal["read", "unread", "flag", "unflag", "archive", "move", "trash", "delete"]
    folder_id: str | None = None


def _blocked(*sentences: str) -> dict:
    return {"blocked": list(sentences)}


def _valid(model: type[BaseModel], body: dict) -> BaseModel:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        why = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise fail(422, "invalid", why) from None


def _people(value: str) -> set[str]:
    return {a.lower() for _, a in getaddresses([value or ""], strict=False) if a}


def _at(when, tz: str | None) -> str:
    """A time in the zone that was asked for, with the zone's name."""
    zone, _ = zone_of(tz or "UTC")  # an unknown zone is UTC, as in the write route
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return f"{when.astimezone(zone):%Y-%m-%d %H:%M} {getattr(zone, 'key', 'UTC')}"


async def _names(request: Request, account_id: str, ids: list[str]) -> list[str]:
    """Each mail as the person knows it: sender and subject, from the cached headers."""
    async with request.app.state.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(HeaderRow).where(
                    HeaderRow.account_id == account_id, HeaderRow.message_id.in_(ids)
                )
            )
        ).all()
    found = {
        r.message_id: f"{r.subject or '(no subject)'} from {r.from_name or r.from_addr}"
        for r in rows
    }
    return [found.get(i, "a mail that is not in the list yet") for i in ids]


# -- drafts -------------------------------------------------------------------------------------


@router.post("/drafts/plan")
async def plan_draft(body: dict, request: Request) -> dict:
    fields = _valid(DraftFields, body)
    assert isinstance(fields, DraftFields)
    address = await address_of(request, fields.account_id)
    state = request.app.state
    if fields.mode != "new" and not fields.reply_to:
        return _blocked("Say which mail this answers (reply_to) for a reply or a forward.")
    async with state.sessionmaker() as session:
        signature = await session.get(SignatureRow, fields.account_id)
        if fields.draft_id and await session.scalar(
            select(JobRow.id).where(
                JobRow.account_id == fields.account_id,
                JobRow.kind == "send_later",
                JobRow.message_id == fields.draft_id,
                JobRow.state.in_(("running", "sending")),
            )
        ):
            raise fail(409, "being_sent", "This mail is being sent right now.")

    async def read(provider):
        original = old = None
        if fields.mode != "new":
            try:
                original = await asyncio.to_thread(mail.parse, await provider.raw(fields.reply_to))
            except mail.Unreadable as problem:
                raise fail(422, "too_complex", str(problem)) from None
        if fields.draft_id:
            try:
                old = await asyncio.to_thread(mail.parse, await provider.draft(fields.draft_id))
            except ProviderError as problem:
                if problem.code == "not_found":
                    raise fail(
                        409, "draft_changed", "This draft was changed in another tab."
                    ) from None
                raise
            except mail.Unreadable:
                return original, mail.Unreadable  # said below, outside the provider's session
        return original, old

    original, old = await state.sync.use(fields.account_id, read)
    if old is mail.Unreadable:
        return _blocked(
            "That draft can't be read here, so what it holds can't be shown. "
            "Change it yourself in Email."
        )
    if old is not None and any(mail.attachment_name(p) for p in mail.parts_of(old)):
        return _blocked(
            "That draft has files, and saving it from here would drop them. Change it yourself in Email."
        )
    try:
        to, cc = compose.recipients(
            compose.DraftIn(fields.to, fields.cc, fields.bcc, fields.subject, fields.body),
            address,
            original,
            fields.mode,
        )
        compose.addresses(fields.bcc)
    except compose.BadAddress as error:
        raise fail(422, "invalid_address", f'"{error}" is not an email address.') from None
    if "\n" in fields.subject or "\r" in fields.subject:
        raise fail(422, "invalid_header", "The subject or an attachment name is not valid.")
    warnings = []
    if original is not None:
        known = set()
        for h in ("From", "To", "Cc", "Reply-To"):
            known |= _people(str(original[h] or ""))
        known.add(address.lower())
        for name in to + cc + compose.addresses(fields.bcc):
            if (addr := getaddresses([name])[0][1]).lower() not in known:
                warnings.append(f"{addr} is not in the conversation this answers.")
    text = fields.body
    if signature and signature.text:
        text += "\n\n(Your signature is added.)"
    after = {
        "from": address,
        "to": ", ".join(to),
        "cc": ", ".join(cc),
        **({"bcc": fields.bcc} if fields.bcc else {}),
        "subject": fields.subject,
        "text": text,
    }
    kind = {"new": "new draft", "reply": "reply", "reply_all": "reply to all", "forward": "forward"}
    title = f"Save a {kind[fields.mode]} as a draft: {fields.subject or '(no subject)'}"
    before = replaced = None
    if old is not None:  # saving replaces it: show what is lost and have it confirmed
        before = {
            "from": ", ".join(mail.addresses(old, "From")),
            "to": ", ".join(mail.addresses(old, "To")),
            "cc": ", ".join(mail.addresses(old, "Cc")),
            **({"bcc": ", ".join(b)} if (b := mail.addresses(old, "Bcc")) else {}),
            "subject": str(old["Subject"] or ""),
            "text": mail.text_of(old.get_body(("plain", "html"))),
        }
        # one space between words: the window shows it so, and it is typed to confirm
        replaced = " ".join(before["subject"].split()) or "(no subject)"
        title = f"Replace the draft: {replaced}"
        warnings.insert(
            0, "This replaces the draft you have now. Its old text can't be brought back."
        )
    else:
        warnings.insert(0, "It is only saved in Drafts. You send it yourself.")
    return answer(
        "draft_save",
        title,
        {"app": "email", "account": address, "name": fields.subject or "(no subject)"},
        before,
        after,
        affects={"sent": False},
        apply=fields.model_dump(exclude_none=True),
        warnings=warnings,
        confirm_text=replaced,
    )


# -- message actions ----------------------------------------------------------------------------


@router.post("/messages/actions/plan")
async def plan_actions(body: dict, request: Request) -> dict:
    args = _valid(ActionArgs, body)
    assert isinstance(args, ActionArgs)
    if args.action == "delete":
        return _blocked("Deleting mail for good is not something the assistant prepares.")
    address = await address_of(request, args.account_id)
    ids = [i for i in dict.fromkeys(args.message_ids) if not i.startswith(PENDING)]
    if not ids:
        return _blocked("These mails are not in the account yet, so nothing can change.")
    target = None
    if args.action in ("archive", "trash", "move"):
        async with request.app.state.sessionmaker() as session:
            query = select(FolderRow).where(FolderRow.account_id == args.account_id)
            if args.action == "move":
                query = query.where(FolderRow.folder_id == args.folder_id)
            else:
                query = query.where(FolderRow.role == args.action)
            target = (await session.scalars(query)).first()
        if target is None:
            raise fail(
                409,
                {"archive": "no_archive_folder", "trash": "no_trash_folder"}.get(
                    args.action, "no_target_folder"
                ),
                {
                    "archive": "This account has no Archive folder.",
                    "trash": "This account has no Trash folder.",
                }.get(args.action, "That folder is not in this account."),
            )
    if target is not None and target.role == "trash" and args.action == "move":
        return _blocked("To put mail in Trash, prepare the Trash change, not a move.")
    names = await _names(request, args.account_id, ids[:LISTED])
    count = len(ids)
    what = {
        "read": "Mark as read",
        "unread": "Mark as unread",
        "flag": "Flag",
        "unflag": "Remove the flag from",
        "archive": "Archive",
        "move": f"Move to {target.name if target else ''}",
        "trash": "Move to Trash",
    }[args.action]
    after = {
        "action": what,
        "mails": names,
        **({"and_more": count - LISTED} if count > LISTED else {}),
    }
    trash = args.action == "trash"
    return answer(
        "mail_trash" if trash else "mail_organize",
        f"{what}: {count} mail{'s' if count != 1 else ''}",
        {"app": "email", "account": address, "name": names[0] if count == 1 else f"{count} mails"},
        None,
        after,
        affects={"mails": count},
        apply=args.model_dump(exclude_none=True) | {"message_ids": ids},
        warnings=["Mail in Trash can be moved back, until Trash is emptied."] if trash else None,
        confirm_text=(names[0] if count == 1 else f"{count} mails") if trash else None,
    )


# -- snooze -------------------------------------------------------------------------------------


@router.post("/snooze/plan")
async def plan_snooze(body: dict, request: Request) -> dict:
    args = _valid(SnoozeIn, body)
    assert isinstance(args, SnoozeIn)
    address = await address_of(request, args.account_id)
    try:
        due = request.app.state.jobs._due(args.until, args.tz)  # the write's own time check
    except TimeInPast:
        raise in_past() from None
    ids = list(dict.fromkeys(args.message_ids))
    if not ids or any(i.startswith(PENDING) for i in ids):
        return _blocked("These mails are not in the account yet, so they cannot be snoozed.")
    names = await _names(request, args.account_id, ids[:LISTED])
    return answer(
        "mail_snooze",
        f"Snooze {len(ids)} mail{'s' if len(ids) != 1 else ''} until {_at(due, args.tz)}",
        {
            "app": "email",
            "account": address,
            "name": names[0] if len(ids) == 1 else f"{len(ids)} mails",
        },
        None,
        {"mails": names, "back_at": _at(due, args.tz)},
        affects={"mails": len(ids)},
        apply={
            "account_id": args.account_id,
            "message_ids": ids,
            "until": args.until.isoformat(),
            "tz": args.tz,
        },
        warnings=["The mails move to the Snoozed folder and come back to the Inbox then."],
    )


@router.post("/snooze/{job_id}/delete/plan")
async def plan_unsnooze(job_id: int, request: Request) -> dict:
    job, address = await job_in_reach(request, job_id)
    if job is None or job.kind != "snooze" or job.state != "pending":
        return _blocked("That mail is not snoozed any more.")
    (name,) = await _names(request, job.account_id, [job.message_id])
    return answer(
        "snooze_end",
        f"End the snooze of {name}",
        {"app": "email", "account": address, "name": name},
        {"back_at": _at(job.due_at, job.tz)},
        {"back_at": "now"},
        affects={"mails": 1},
        confirm_text=name,
    )


# -- folders and templates ----------------------------------------------------------------------


@router.post("/folders/plan")
async def plan_folder(body: dict, request: Request) -> dict:
    args = _valid(FolderIn, body)
    assert isinstance(args, FolderIn)
    address = await address_of(request, args.account_id)
    name = clean_name(args.name)
    async with request.app.state.sessionmaker() as session:
        rows = (
            await session.scalars(select(FolderRow).where(FolderRow.account_id == args.account_id))
        ).all()
    free_name(rows, name)
    return answer(
        "folder_create",
        f"Create the folder {name}",
        {"app": "email", "account": address, "name": name},
        None,
        {"name": name, "account": address},
        apply={"account_id": args.account_id, "name": name},
    )


@router.post("/templates/plan")
async def plan_template(body: dict, request: Request) -> dict:
    args = _valid(templates.TemplateIn, body)
    assert isinstance(args, templates.TemplateIn)
    async with request.app.state.sessionmaker() as session:
        if await templates.taken(session, args.shortcut):
            raise fail(409, *_TAKEN)
    return answer(
        "template_create",
        f"Add the reply template {args.name}",
        {"app": "email", "name": args.name},
        None,
        {"name": args.name, "shortcut": args.shortcut, "text": args.body},
        apply=args.model_dump(exclude_none=True),
        warnings=["Templates are shared: everyone who uses Email can insert it."],
    )
