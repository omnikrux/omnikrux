"""Building the message a draft saves: plain text, the signature, the quote and attachments."""

import html as htmllib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime, formataddr, getaddresses, make_msgid
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import nh3

from omnikrux.email.mail import attachment_name, data_of, parts_of, text_of

ADDRESS = re.compile(r"[^@\s<>,;]+@[^@\s<>,;]+")
Mode = Literal["new", "reply", "reply_all", "forward"]
BREAKS = re.compile(r"<br\s*/?>|</(?:p|div|li|tr|h[1-6]|blockquote|pre|table)\s*>", re.IGNORECASE)
LIMIT = 25 * 1024 * 1024


class BadAddress(ValueError):
    pass


@dataclass
class DraftIn:
    to: str = ""
    cc: str = ""
    bcc: str = ""
    subject: str = ""
    body: str = ""


@dataclass
class Upload:
    filename: str
    content_type: str
    data: bytes


def addresses(value: str) -> list[str]:
    out = []
    for name, address in getaddresses([value], strict=False):
        if not address:
            continue
        if not ADDRESS.fullmatch(address):
            raise BadAddress(address)
        out.append(formataddr((name, address)))  # quoted: a name never adds recipients
    return out


def plain(message: EmailMessage) -> str:
    text = message.get_body(("plain",))
    if text is not None:
        return text_of(text)
    page = message.get_body(("html",))
    if page is None:
        return ""
    breaks = BREAKS.sub("\n", text_of(page))  # tags would otherwise glue the lines together
    stripped = htmllib.unescape(nh3.clean(breaks, tags=set()))
    return re.sub(r"\n{3,}", "\n\n", stripped).strip()


def once(prefix: str, subject: str) -> str:
    """`Re: ` or `Fwd: ` exactly once, however the original already starts."""
    bare = " ".join(subject.split())  # an encoded line break in a subject must not reach a header
    while bare[: len(prefix)].lower() == prefix.lower():
        bare = bare[len(prefix) :].strip()
    return f"{prefix} {bare}".strip()


def sender_of(original: EmailMessage) -> tuple[str, str]:
    try:
        first = original["From"].addresses[0]
        return first.display_name, first.addr_spec
    except Exception:  # noqa: BLE001 (a malformed header: reply to nobody rather than fail)
        return "", ""


def when_of(original: EmailMessage, tz: str | None = None) -> str:
    try:
        moment = original["Date"].datetime
        if tz:
            try:
                if moment.tzinfo is not None:
                    moment = moment.astimezone(ZoneInfo(tz))
            except (ZoneInfoNotFoundError, ValueError, OSError):
                pass  # an unknown zone keeps the sender's own clock
        return moment.strftime("%a, %d %b %Y %H:%M")
    except Exception:  # noqa: BLE001
        return "an earlier date"


def quoted(original: EmailMessage, tz: str | None = None) -> str:
    name, address = sender_of(original)
    lines = plain(original).splitlines()
    body = "\n".join(f"> {line}" if line else ">" for line in lines)
    return f"On {when_of(original, tz)}, {name or address} wrote:\n{body}"


def forwarded(original: EmailMessage, tz: str | None = None) -> str:
    name, address = sender_of(original)
    return (
        "---------- Forwarded message ----------\n"
        f"From: {f'{name} <{address}>' if name else address}\n"
        f"Date: {when_of(original, tz)}\n"
        f"Subject: {' '.join(str(original['Subject'] or '').split())}\n"
        f"To: {original['To'] or ''}\n\n{plain(original)}"
    )


def recipients(
    draft: DraftIn, from_addr: str, original, mode: Mode, mine: list[str] | None = None
) -> tuple[list, list]:
    to, cc = addresses(draft.to), addresses(draft.cc)
    if to or original is None or mode not in ("reply", "reply_all"):
        return to, cc
    reply_to = original["Reply-To"] or original["From"]
    own = {a.lower() for a in [from_addr, *(mine or [])]}  # every address of the account
    if getaddresses([str(original["From"] or "")])[0][1].lower() in own:
        reply_to = original["To"]  # answering a mail you sent goes to its recipients
    to = addresses(str(reply_to or ""))
    if mode == "reply_all":
        others = addresses(f"{original['To'] or ''}, {original['Cc'] or ''}")
        cc = [a for a in others if getaddresses([a])[0][1].lower() not in own and a not in to]
    return to, cc


def build_message(
    draft: DraftIn,
    *,
    from_addr: str,
    signature: str | None,
    original: EmailMessage | None,
    mode: Mode,
    uploads: list[Upload],
    now: datetime | None = None,
    tz: str | None = None,
    thread: tuple[str, str] | None = None,
    mine: list[str] | None = None,
    from_name: str = "",
) -> EmailMessage:
    message = EmailMessage()
    to, cc = recipients(draft, from_addr, original, mode, mine)
    message["From"] = formataddr((from_name, from_addr)) if from_name else from_addr
    if to:
        message["To"] = ", ".join(to)
    if cc:
        message["Cc"] = ", ".join(cc)
    if bcc := addresses(draft.bcc):
        message["Bcc"] = ", ".join(bcc)
    subject = draft.subject
    if original is not None and mode != "new":
        if not subject:
            subject = once("Re:" if mode != "forward" else "Fwd:", str(original["Subject"] or ""))
        if mode != "forward" and original["Message-ID"]:
            message["In-Reply-To"] = str(original["Message-ID"])
            refs = f"{original['References'] or ''} {original['Message-ID']}".strip()
            message["References"] = refs
    if thread and "In-Reply-To" not in message:  # a reopened reply draft keeps its thread
        message["In-Reply-To"], message["References"] = thread
    message["Subject"] = subject
    message["Date"] = format_datetime(now or datetime.now(UTC))
    message["Message-ID"] = make_msgid(domain=from_addr.rsplit("@", 1)[-1])
    text = draft.body
    if signature:
        text += f"\n\n-- \n{signature}"  # the usual delimiter, so a reopened draft cuts it exactly
    if original is not None and mode in ("reply", "reply_all"):
        text += f"\n\n{quoted(original, tz)}"
    elif original is not None and mode == "forward":
        text += f"\n\n{forwarded(original, tz)}"
    message.set_content(text)
    if original is not None and mode == "forward":
        for part in parts_of(original):
            if part.get_content_type() == "text/calendar":
                continue
            if name := attachment_name(part):
                kind = part.get_content_type()
                if kind == "message/rfc822":  # bytes cannot be set as a message part
                    kind = "application/octet-stream"
                maintype, _, subtype = kind.partition("/")
                message.add_attachment(
                    data_of(part), maintype=maintype, subtype=subtype, filename=name
                )
    for upload in uploads:
        maintype, _, subtype = (upload.content_type or "application/octet-stream").partition("/")
        message.add_attachment(
            upload.data,
            maintype=maintype or "application",
            subtype=subtype or "octet-stream",
            filename=upload.filename or "attachment",
        )
    return message
