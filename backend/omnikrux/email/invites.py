"""Meeting invitations in mail: what the card shows, and the reply that answers one."""

import logging
import re
from datetime import UTC, date, datetime, timedelta
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid
from typing import Literal, TypedDict

from icalendar import Calendar, Event, vCalAddress, vText
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert

from omnikrux.appkit import HubAnswered, HubClient, HubUnreachable
from omnikrux.email.models import HeaderRow, InviteFactRow
from omnikrux.mailsend import send_mail
from omnikrux.security.identity import Identity

log = logging.getLogger(__name__)

Answer = Literal["accept", "tentative", "decline"]
PARTSTAT = {"accept": "ACCEPTED", "tentative": "TENTATIVE", "decline": "DECLINED"}
DONE = {"accept": "accepted", "tentative": "tentative", "decline": "declined"}
WORDS = {"accept": "Accepted", "tentative": "Tentative", "decline": "Declined"}
BACK = {"ACCEPTED": "accepted", "TENTATIVE": "tentative", "DECLINED": "declined"}
CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class Invite(TypedDict):
    uid: str
    title: str
    start: str
    end: str
    tz: str
    location: str
    organizer_name: str
    organizer_addr: str
    guests: int
    attendee_addr: str  # the address the invitation named, which may be an alias of the account
    answer: str | None
    cancelled: bool
    sequence: int


def calendar_bytes(message: EmailMessage) -> bytes | None:
    for part in message.walk():
        if part.get_content_type() == "text/calendar":
            return part.get_payload(decode=True) or None
    return None


def address_of(value) -> str:
    text = str(value)
    return text[7:] if text.lower().startswith("mailto:") else text


def attendees_of(event) -> list:
    found = event.get("ATTENDEE")
    return [] if found is None else found if isinstance(found, list) else [found]


def moment(value: date | datetime) -> str:
    return value.isoformat()


MAX_INVITE = 256_000


def oversized_zone(ics: str) -> bool:
    """A VTIMEZONE with more than 50 rule parts: building it takes seconds, so it is not read."""
    # as the library reads it: folded lines joined, any case, parameters allowed on BEGIN
    # the library's own pattern: a run of line ends is tried once, so blank lines cost no more
    ics = re.sub(r"(?:(?<!\n)\r\n|(?<![\r\n])\n)(?:\r?\n)*[ \t]", "", ics).upper()
    zones = re.split(r"^BEGIN(?:;[^\r\n]*)?:VTIMEZONE[ \t]*\r?$", ics, flags=re.MULTILINE)[1:]
    part_line = r"^BEGIN(?:;[^\r\n]*)?:(?:STANDARD|DAYLIGHT)[ \t]*\r?$"
    return any(len(re.findall(part_line, zone, re.MULTILINE)) > 50 for zone in zones)


def request_event(ics: bytes, methods: tuple[str, ...] = ("REQUEST",)):
    """The first event of a calendar with one of these METHODs, or None for anything else."""
    if len(ics) > MAX_INVITE or oversized_zone(ics.decode(errors="replace")):
        return None  # a stranger's time zone can take seconds to read
    try:
        calendar = Calendar.from_ical(ics)
    except ValueError:
        return None
    if str(calendar.get("METHOD", "")).upper() not in methods:
        return None
    return next(iter(calendar.walk("VEVENT")), None)


def read_invite(message: EmailMessage, own_addr: str) -> Invite | None:
    ics = calendar_bytes(message)
    event = request_event(ics, ("REQUEST", "CANCEL")) if ics else None
    if event is None or "DTSTART" not in event:
        return None
    try:  # a part that is not quite valid (spam, old booking systems) shows the mail without a card
        start = event.decoded("DTSTART")
        if "DTEND" in event:
            end = event.decoded("DTEND")
        elif "DURATION" in event:
            end = start + event.decoded("DURATION")
        else:
            end = start
        organizer = event.get("ORGANIZER")
        guests = attendees_of(event)
        mine = next((g for g in guests if address_of(g).lower() == own_addr.lower()), None)
        answered = str(mine.params.get("PARTSTAT", "")).upper() if mine is not None else ""
        return {
            "uid": str(event.get("UID", "")),
            "title": str(event.get("SUMMARY", "")),
            "start": moment(start),
            "end": moment(end),
            "tz": str(event["DTSTART"].params.get("TZID", "UTC")),
            "location": str(event.get("LOCATION", "")),
            "organizer_name": str(organizer.params.get("CN", "")) if organizer else "",
            "organizer_addr": address_of(organizer) if organizer else "",
            "guests": len(guests),
            "attendee_addr": address_of(mine) if mine is not None else own_addr,
            "answer": BACK.get(answered),
            "cancelled": request_event(ics, ("CANCEL",)) is not None,
            "sequence": int(str(event.get("SEQUENCE", 0))),
        }
    except (AttributeError, ValueError, TypeError, KeyError):
        return None


def ical_reply(
    request_ics: bytes, own_addr: str, answer: Answer, attendee: str | None = None
) -> bytes:
    """A METHOD:REPLY with the same UID and SEQUENCE, saying how the invited address (`attendee`,
    else `own_addr`) answers. Raises ValueError for a request that is not valid."""
    event = request_event(request_ics)
    if event is None:
        raise ValueError("not an invitation")
    reply = Calendar()
    reply.add("PRODID", "-//OmniKrux//Email//EN")
    reply.add("VERSION", "2.0")
    reply.add("METHOD", "REPLY")
    out = Event()
    for key in ("UID", "SUMMARY", "DTSTART", "DTEND", "ORGANIZER", "RECURRENCE-ID"):
        if key in event:
            out.add(key, event[key])
    out.add("SEQUENCE", int(str(event.get("SEQUENCE", 0))))
    out.add("DTSTAMP", datetime.now(UTC))
    invited = attendee or own_addr
    me = vCalAddress(f"mailto:{invited}")
    me.params["PARTSTAT"] = PARTSTAT[answer]
    me.params["CN"] = vText(invited)
    out.add("ATTENDEE", me)
    reply.add_component(out)
    return reply.to_ical()


def reply_message(request_ics: bytes, own_addr: str, answer: Answer, invite: Invite):
    """The mail an IMAP account sends to the organizer."""
    message = EmailMessage()
    message["From"] = own_addr
    message["To"] = invite["organizer_addr"]
    title = " ".join(CONTROL.sub(" ", invite["title"]).split())  # a line break would fail the send
    message["Subject"] = f"{WORDS[answer]}: {title}"
    invited = invite.get("attendee_addr") or own_addr
    message["Date"] = format_datetime(datetime.now(UTC))
    message["Message-ID"] = make_msgid(domain=own_addr.rsplit("@", 1)[-1])
    message.set_content(f"{invited} {DONE[answer]} the invitation.")
    message.add_alternative(
        ical_reply(request_ics, own_addr, answer, invited).decode(),
        subtype="calendar",
        params={"method": "REPLY"},
    )
    return message


async def send_reply(state, account_id: str, message: EmailMessage) -> None:
    creds = await state.accounts.creds(account_id, "mail.send")
    await send_mail(creds, message, endpoints=state.endpoints.mail)
    if creds["kind"] != "password":
        return  # Microsoft and Google keep their own copy in Sent
    try:  # the answer is out: filing the copy must never fail it
        await state.sync.use(account_id, lambda p: p.save_sent(message))
        state.sync.refresh(account_id)
    except Exception:  # noqa: BLE001
        log.warning("The invitation answer went out but could not be filed in Sent")


# --- Calendar, through the hub's relay (Email never calls it directly) ---------------------


async def calendar_call(
    hub: HubClient,
    method: str,
    path: str,
    body: dict | None = None,
    person: Identity | None = None,
):
    """`person`: the signed-in caller, so Calendar uses only an account they may use.
    (outcome, answer): "ok", "not_installed", "choose" (no invite calendar chosen), "gone"
    (Calendar has no such event), "down" (not responding) or "failed"."""
    try:
        return "ok", await hub.call(method, f"/internal/relay/calendar/{path}", body, person=person)
    except HubUnreachable:
        return "down", None
    except HubAnswered as error:
        code = error.detail.get("code") if isinstance(error.detail, dict) else None
        if code in ("app_not_installed", "no_invite_calendar", "not_found", "invite_conflict"):
            return {
                "app_not_installed": "not_installed",
                "no_invite_calendar": "choose",
                "not_found": "gone",
                "invite_conflict": "conflict",
            }[code], None
        return ("down" if code == "app_not_responding" else "failed"), None
    except Exception:  # noqa: BLE001 (the answer to the organizer has gone out; nothing here may fail it)
        return "failed", None


async def add_to_calendar(
    hub: HubClient,
    provider: str,
    ics: bytes | None,
    answer: Answer,
    address: str,
    person: Identity | None = None,
) -> dict | None:
    """What the invite card says about Calendar after an accepted or tentative answer: None
    (nothing, Calendar is not installed or the answer was a decline), or {"state", "name"}.
    A Microsoft or Google account's own calendar already has the event."""
    if answer == "decline":
        return None
    if provider != "imap" or ics is None:
        outcome, got = await calendar_call(hub, "GET", "invites/ready", None, person)
        return {"state": "added", "name": None} if outcome == "ok" else None
    outcome, got = await calendar_call(
        hub,
        "POST",
        "invites",
        {"ics": ics.decode(errors="replace"), "answer": DONE[answer], "account_address": address},
        person,
    )
    if outcome == "not_installed":
        return None
    if outcome == "ok":
        return {"state": "added", "name": got["calendar_name"]}
    return {"state": outcome, "name": None}


# --- Facts for Today: what the person has not answered yet -----------------------------------

UNREADABLE = datetime(1970, 1, 1)
FACT_DAYS = 30
FACTS_PER_ROUND = 20


def _utc_naive(text: str) -> datetime:
    """UTC time without a zone from an invitation's start or end text; a time with no
    zone is read as UTC. shortcut: a floating time is off by the zone, upgrade if Today needs it."""
    moment_ = datetime.fromisoformat(text)
    if "T" not in text or not moment_.tzinfo:
        return moment_
    return moment_.astimezone(UTC).replace(tzinfo=None)


def fact_row(account_id: str, message_id: str, invite: Invite | None) -> InviteFactRow:
    if invite is None or not invite["uid"]:
        return InviteFactRow(
            account_id=account_id,
            message_id=message_id,
            uid="",
            sequence=0,
            start=UNREADABLE,
            end=UNREADABLE,
            cancelled=False,
            answered=False,
        )
    if not 0 <= invite["sequence"] <= 2**31 - 1:  # more than the database can hold
        raise ValueError("sequence")
    start = _utc_naive(invite["start"])
    return InviteFactRow(
        account_id=account_id,
        message_id=message_id,
        uid=invite["uid"][:500],
        sequence=invite["sequence"],
        start=start,
        end=_utc_naive(invite["end"]),
        cancelled=invite["cancelled"],
        answered=invite["answer"] is not None,
    )


async def save_facts(sessionmaker, account_id: str, pairs: list[tuple[str, Invite | None]]):
    if not pairs:
        return
    rows = []
    for message_id, invite in pairs:
        try:
            rows.append(fact_row(account_id, message_id, invite))
        except (ValueError, TypeError, OverflowError):  # a time that is not one: never read again
            rows.append(fact_row(account_id, message_id, None))
    async with sessionmaker() as session, session.begin():
        for row in rows:  # an upsert: two readers of one mail may race
            values = {c.name: getattr(row, c.name) for c in InviteFactRow.__table__.columns}
            await session.execute(
                insert(InviteFactRow)
                .values(values)
                .on_conflict_do_update(index_elements=["account_id", "message_id"], set_=values)
            )


async def read_missing_facts(
    sessionmaker, now: datetime, provider, account_id: str, own_addr: str
) -> None:
    """A small step of the sync: the inbox invitations of the last 30 days that have no facts
    yet, at most FACTS_PER_ROUND. A mail that cannot be read is stored as not open, so it is not
    read again. A server that stops answering ends only this account's round."""
    from omnikrux.email.mail import parse  # the mail module imports this one
    from omnikrux.email.models import FolderRow

    since = now - timedelta(days=FACT_DAYS)
    async with sessionmaker() as session:
        ids = list(
            await session.scalars(
                select(HeaderRow.message_id)
                .join(
                    FolderRow,
                    (FolderRow.account_id == HeaderRow.account_id)
                    & (FolderRow.folder_id == HeaderRow.folder_id),
                )
                .outerjoin(
                    InviteFactRow,
                    (InviteFactRow.account_id == HeaderRow.account_id)
                    & (InviteFactRow.message_id == HeaderRow.message_id),
                )
                .where(
                    HeaderRow.account_id == account_id,
                    HeaderRow.invite.is_(True),
                    FolderRow.role == "inbox",
                    HeaderRow.sent_at >= since.replace(tzinfo=None),
                    InviteFactRow.uid.is_(None),
                )
                .order_by(HeaderRow.sent_at.desc())
                .limit(FACTS_PER_ROUND)
            )
        )
    found: list[tuple[str, Invite | None]] = []
    try:
        for message_id in ids:
            raw = await provider.raw(message_id)
            try:
                found.append((message_id, read_invite(parse(raw), own_addr)))
            except Exception:  # noqa: BLE001 (a mail that cannot be parsed is not an invitation)
                found.append((message_id, None))
    finally:
        await save_facts(sessionmaker, account_id, found)
