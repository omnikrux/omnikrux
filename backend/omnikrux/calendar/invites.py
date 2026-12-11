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
from omnikrux.calendar.providers import ProviderError, oversized_zone, rule_never_matches
from omnikrux.calendar.web import Session, fail
from omnikrux.security.identity import can, identity_of

KEY = "invite_calendar"
MAX_ICS = 1_000_000
PARTSTAT = {"accepted": "ACCEPTED", "tentative": "TENTATIVE"}
DENSE = ("SECONDLY", "MINUTELY", "HOURLY")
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
    """The chosen calendar's provider, or 409 when none is (or its account is gone, or the
    caller may not use it or may not add events there: an invite never lands in someone else's
    calendar)."""
    found = await chosen(session)
    who = identity_of(request)
    if found is None or (who is not None and not can(who, "calendar", "operator")):
        raise fail(409, "no_invite_calendar", NONE_CHOSEN)
    service = request.app.state.events
    try:
        account = await service.account_named(found["account_id"], who)
        provider = service.provider(account)
    except ProviderError:
        raise fail(409, "no_invite_calendar", NONE_CHOSEN) from None
    return found, provider


def bad(message: str):
    return fail(422, "bad_invite", message)


def address_of(value) -> str:
    text = str(value or "").strip()
    return (text[7:] if text.lower().startswith("mailto:") else text).lower()


def listed(value) -> list:
    return value if isinstance(value, list) else [value] if value else []


def stored_copy(ics: str, answer: str, address: str) -> tuple[str, str, int, str, bool]:
    """The calendar text to store, the UID, SEQUENCE and organizer, and whether the message
    holds only changed occurrences of a series (merged into the stored one). A series with its
    changed occurrences is kept whole. The copy keeps only what
    shows the event: no METHOD, alarms or files, and only the organizer and the user as guests,
    so a CalDAV server that schedules never mails anyone or runs anything because of it."""
    if len(ics.encode()) > MAX_ICS:
        raise bad("That invitation is too large.")
    if oversized_zone(ics):
        raise bad("That invitation's time zone data is too large.")
    try:
        source = Calendar.from_ical(ics)
    except ValueError:
        raise bad("That invitation can't be read.") from None
    event = next(iter(source.walk("VEVENT")), None)
    if event is None or "DTSTART" not in event or not str(event.get("UID", "")):
        raise bad("That invitation has no event to add.")
    uid = str(event["UID"])
    series = [e for e in source.walk("VEVENT") if str(e.get("UID", "")) == uid and "DTSTART" in e]
    master = next((e for e in series if "RECURRENCE-ID" not in e), None)
    event = master or series[0]
    organizer, me = address_of(event.get("ORGANIZER")), address.strip().lower()
    if organizer == me:
        raise bad("This invitation names you as its organizer, so it can't be added.")
    try:
        dense = any(
            str((rule.get("FREQ") or [""])[0]).upper() in DENSE
            or int((rule.get("INTERVAL") or [1])[0]) < 1
            for part in series
            for rule in listed(part.get("RRULE"))
        )
    except (TypeError, ValueError):
        raise bad("That invitation can't be read.") from None
    if dense:
        raise bad("Calendar doesn't add events that repeat every hour or more often.")
    try:
        never = any(
            rule_never_matches(rule, part.decoded("DTSTART"))
            for part in series
            for rule in listed(part.get("RRULE"))
        )
    except (TypeError, ValueError, KeyError):
        raise bad("That invitation can't be read.") from None
    if never:
        raise bad("That invitation repeats on a day that never comes, so it was not added.")
    try:
        sequence = int(event.get("SEQUENCE", 0))
    except (TypeError, ValueError):
        raise bad("That invitation can't be read.") from None
    out = Calendar()
    out.add("PRODID", "-//OmniKrux//Calendar//EN")
    out.add("VERSION", "2.0")
    for zone in source.walk("VTIMEZONE"):
        out.add_component(copy.deepcopy(zone))
    for part in series:
        mine = copy.deepcopy(part)
        mine.subcomponents = [c for c in mine.subcomponents if c.name != "VALARM"]
        mine.pop("ATTACH", None)
        guests = [g for g in listed(mine.pop("ATTENDEE", None)) if address_of(g) in (me, organizer)]
        for guest in guests:
            if address_of(guest) == me:
                guest.params["PARTSTAT"] = PARTSTAT[answer]
            mine.add("ATTENDEE", guest)
        out.add_component(mine)
    return out.to_ical().decode(), uid, sequence, organizer, master is None


class InviteIn(BaseModel):
    ics: str
    answer: Literal["accepted", "tentative"]
    account_address: str


@internal.post("", status_code=201)
async def add(body: InviteIn, request: Request, session: Session) -> dict:
    ics, uid, sequence, organizer, partial = stored_copy(
        body.ics, body.answer, body.account_address
    )
    found, provider = await target(request, session)
    calendar_id = found["calendar_id"]
    try:
        name = await request.app.state.events.calendar_name(
            provider, found["account_id"], calendar_id
        )
        existing = await provider.find_uid(calendar_id, uid)
        # an empty organizer on either side never matches: nothing proves who owns the event
        if existing is not None and (not organizer or address_of(existing[2]) != organizer):
            raise fail(
                409,
                "invite_conflict",
                "An event with the same ID from someone else is already in the calendar. "
                "It was kept and the invitation was not added.",
            )
        # an older copy: keep the newer one (a changed occurrence is compared when it is merged)
        if existing is not None and existing[1] > sequence and not partial:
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
    except Exception:
        await finish_change(request, record, False, "The invitation could not be saved.")
        raise
    finally:
        request.app.state.events.changed(found["account_id"], calendar_id, whole=True)
    await finish_change(request, record, True)
    return {"event_id": event_id, "calendar_id": calendar_id, "calendar_name": name}


class CancelIn(BaseModel):
    uid: str
    organizer: str


@internal.post("/cancel", status_code=204)
async def cancel(body: CancelIn, request: Request, session: Session) -> Response:
    found, provider = await target(request, session)
    try:
        existing = await provider.find_uid(found["calendar_id"], body.uid)
        if existing is None:
            raise fail(404, "not_found", "That event is not in the calendar.")
        owner = address_of(existing[2])
        if not owner or owner != address_of(body.organizer):
            raise fail(
                409,
                "invite_conflict",
                "That event belongs to someone else, so it was kept.",
            )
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
    mine = await service.accounts.list(identity_of(request))
    accounts = [a for a in mine if a["provider"] == "caldav"]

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
    current = await chosen(session)
    elsewhere = current is not None and current["account_id"] not in {a["id"] for a in mine}
    return {
        "current": None if elsewhere else current,  # someone else's calendar stays theirs
        "chosen_elsewhere": elsewhere,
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
            account = await service.account_named(body.account_id, identity_of(request))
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
