"""Meeting invites from Email (through the hub's relay) land in one CalDAV calendar the user
chose in Settings. The same UID is updated, never duplicated; a cancelled one is removed only
when Email asks (the user pressed "Remove from Calendar"). Audit records never hold the title."""

import asyncio
import copy
import json
from typing import Literal

from fastapi import APIRouter, Request, Response
from icalendar import Calendar
from pydantic import BaseModel
from sqlalchemy import delete

from omnikrux.calendar.audit import begin_change, finish_change
from omnikrux.calendar.events import refused
from omnikrux.calendar.models import Setting
from omnikrux.calendar.providers import ProviderError
from omnikrux.calendar.web import Session, fail

KEY = "invite_calendar"
MAX_ICS = 1_000_000
PARTSTAT = {"accepted": "ACCEPTED", "tentative": "TENTATIVE"}
NONE_CHOSEN = "No calendar is chosen for email invites. Choose one in Calendar's settings."

internal = APIRouter(prefix="/internal/invites")
router = APIRouter()


async def chosen(session) -> dict | None:
    row = await session.get(Setting, KEY)
    return json.loads(row.value) if row else None


async def forget(state, account_id: str) -> None:
    """The account is gone from the hub: so is the choice that pointed at it."""
    async with state.sessionmaker() as session:
        found = await chosen(session)
        if found and found["account_id"] == account_id:
            await session.execute(delete(Setting).where(Setting.key == KEY))
            await session.commit()


async def target(request: Request, session):
    """The chosen calendar's provider, or 409 when none is (or its account is gone)."""
    found = await chosen(session)
    if found is None:
        raise fail(409, "no_invite_calendar", NONE_CHOSEN)
    service = request.app.state.events
    try:
        provider = service.provider(await service.account_named(found["account_id"]))
    except ProviderError:
        raise fail(409, "no_invite_calendar", NONE_CHOSEN) from None
    return found, provider


def bad(message: str):
    return fail(422, "bad_invite", message)


def stored_copy(ics: str, answer: str, address: str) -> tuple[str, str, int]:
    """The calendar text to store (no METHOD, the user's PARTSTAT set), the UID and SEQUENCE."""
    if len(ics.encode()) > MAX_ICS:
        raise bad("That invitation is too large.")
    try:
        source = Calendar.from_ical(ics)
    except ValueError:
        raise bad("That invitation can't be read.") from None
    event = next(iter(source.walk("VEVENT")), None)
    if event is None or "DTSTART" not in event or not str(event.get("UID", "")):
        raise bad("That invitation has no event to add.")
    out = Calendar()
    out.add("PRODID", "-//OmniKrux//Calendar//EN")
    out.add("VERSION", "2.0")
    for zone in source.walk("VTIMEZONE"):
        out.add_component(copy.deepcopy(zone))
    mine = copy.deepcopy(event)
    guests = mine.get("ATTENDEE")
    for guest in guests if isinstance(guests, list) else [guests] if guests else []:
        if str(guest).removeprefix("mailto:").lower() == address.lower():
            guest.params["PARTSTAT"] = PARTSTAT[answer]
    out.add_component(mine)
    return out.to_ical().decode(), str(event["UID"]), int(event.get("SEQUENCE", 0))


class InviteIn(BaseModel):
    ics: str
    answer: Literal["accepted", "tentative"]
    account_address: str


@internal.post("", status_code=201)
async def add(body: InviteIn, request: Request, session: Session) -> dict:
    ics, uid, sequence = stored_copy(body.ics, body.answer, body.account_address)
    found, provider = await target(request, session)
    calendar_id = found["calendar_id"]
    try:
        name = await request.app.state.events.calendar_name(
            provider, found["account_id"], calendar_id
        )
        existing = await provider.find_uid(calendar_id, uid)
        if existing is not None and existing[1] > sequence:  # an older copy: keep the newer one
            return {
                "event_id": f"{existing[0]}|",
                "calendar_id": calendar_id,
                "calendar_name": name,
            }
        record = await begin_change(
            request,
            "calendar_event_change" if existing else "calendar_event_add",
            "event",
            name,
            {"account": found["account_id"], "source": "email_invite"},
        )
    except ProviderError as exc:
        raise refused(exc) from None
    try:
        event_id = await provider.put_invite(calendar_id, uid, ics)
    except ProviderError as exc:
        await finish_change(request, record, False, exc.message)
        raise refused(exc) from None
    finally:
        request.app.state.events.changed(found["account_id"], calendar_id, whole=True)
    await finish_change(request, record, True)
    return {"event_id": event_id, "calendar_id": calendar_id, "calendar_name": name}


class CancelIn(BaseModel):
    uid: str


@internal.post("/cancel", status_code=204)
async def cancel(body: CancelIn, request: Request, session: Session) -> Response:
    found, provider = await target(request, session)
    try:
        existing = await provider.find_uid(found["calendar_id"], body.uid)
        if existing is None:
            raise fail(404, "not_found", "That event is not in the calendar.")
        record = await begin_change(
            request,
            "calendar_event_remove",
            "event",
            found["name"],
            {"account": found["account_id"], "source": "email_invite"},
        )
    except ProviderError as exc:
        raise refused(exc) from None
    try:
        await provider.delete(found["calendar_id"], f"{existing[0]}|", "all")
    except ProviderError as exc:
        await finish_change(request, record, False, exc.message)
        raise refused(exc) from None
    finally:
        request.app.state.events.changed(found["account_id"], found["calendar_id"], whole=True)
    await finish_change(request, record, True)
    return Response(status_code=204)


@internal.get("/ready")
async def ready(session: Session) -> dict:
    # shortcut: the name was saved with the choice and can be out of date after a rename in
    # the CalDAV server; Email only shows it from the live answer of POST.
    found = await chosen(session)
    return {"calendar_name": found["name"] if found else None}


@router.get("/invite-calendar")
async def read_choice(request: Request, session: Session) -> dict:
    """The choice, and the CalDAV calendars to choose from (an account that can't answer is
    left out and named in `unavailable`)."""
    service = request.app.state.events
    accounts = [a for a in await service.accounts.list() if a["provider"] == "caldav"]

    async def listed(account: dict) -> list | None:
        try:
            return await service.provider(account).calendars()
        except ProviderError:
            # the last answer the server gave is better than an empty list
            return service._known.get(account["id"]) or None

    # asked together, so one slow server does not add up with the others
    answers = await asyncio.gather(*(listed(a) for a in accounts))
    choices, unavailable = [], []
    for account, infos in zip(accounts, answers, strict=True):
        label = account.get("name") or account.get("address") or ""
        if infos is None:
            unavailable.append(label or "an account")
            continue
        choices += [
            {"account_id": account["id"], "calendar_id": i.id, "name": i.name, "account": label}
            for i in infos
        ]
    return {
        "current": await chosen(session),
        "choices": choices,
        "unavailable": unavailable,
        "connected": len(accounts),
    }


class ChoiceIn(BaseModel):
    account_id: str | None = None
    calendar_id: str | None = None


@router.put("/invite-calendar")
async def put_choice(body: ChoiceIn, request: Request, session: Session) -> dict:
    """Choose a CalDAV calendar for email invites, or clear the choice (both fields null)."""
    value = None
    if body.account_id and body.calendar_id:
        service = request.app.state.events
        try:
            account = await service.account_named(body.account_id)
            if account["provider"] != "caldav":
                raise fail(422, "not_caldav", "Invites can only be added to a CalDAV calendar.")
            name = await service.calendar_name(
                service.provider(account), body.account_id, body.calendar_id
            )
        except ProviderError as exc:
            raise refused(exc) from None
        value = {"account_id": body.account_id, "calendar_id": body.calendar_id, "name": name}
    elif body.account_id or body.calendar_id:
        raise fail(422, "bad_choice", "Choose an account and a calendar, or neither.")
    record = await begin_change(
        request, "calendar_invite_calendar_set", "event", value["name"] if value else "none"
    )
    try:
        await session.execute(delete(Setting).where(Setting.key == KEY))
        if value:
            session.add(Setting(key=KEY, value=json.dumps(value)))
        await session.commit()
    except Exception:
        await session.rollback()
        await finish_change(request, record, False, "The choice could not be saved.")
        raise
    await finish_change(request, record, True)
    return {"current": value}
