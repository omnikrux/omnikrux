"""Reading one message and changing messages: the parts that go to the provider live."""

import asyncio
import logging
import re
from dataclasses import asdict
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from types import SimpleNamespace
from urllib.parse import quote

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from omnikrux.email.invites import read_invite
from omnikrux.email.models import HeaderRow
from omnikrux.email.providers import Header
from omnikrux.email.safehtml import safe_html

log = logging.getLogger(__name__)
# A real mail has far fewer; a crafted one with more would freeze Email while it is read.
MAX_BOUNDARY_LINES = 1000
MAX_CONTAINERS = 200
CONTAINER = re.compile(rb"^content-type:\s*(?:multipart|message)/", re.IGNORECASE | re.MULTILINE)
CID_REF = re.compile(r"cid:\s*<?([^\s\"'<>()]+)", re.IGNORECASE)
TOO_COMPLEX = "Email can't show this message: it has too many parts or is nested too deeply."


class Unreadable(ValueError):
    pass


class _Tolerant(policy.EmailPolicy):
    """A stranger's header must never fail the request that reads it: a broken one is empty."""

    def header_fetch_parse(self, name, value):
        if name.lower().startswith("content-"):  # a huge one takes the library seconds to read
            value = value[:10_000]  # never To or Cc: reply to all needs the whole list
        try:
            return super().header_fetch_parse(name, value)
        except Exception:  # noqa: BLE001  # the library raises more than one kind on broken text
            return super().header_fetch_parse(name, "")  # empty, with the fields callers read


TOLERANT = _Tolerant()


def parse(raw: bytes) -> EmailMessage:
    """Raises `Unreadable` for a mail built to be too costly to read."""
    lines = raw.replace(b"\r\n", b"\n").replace(b"\r", b"\n")  # the parser also ends at a bare CR
    top = lines.split(b"\n\n", 1)[0].lower()
    multipart = b"multipart/" in top or b"message/" in top  # a text mail has no boundaries
    if (multipart and lines.count(b"\n--") > MAX_BOUNDARY_LINES) or len(
        CONTAINER.findall(lines)
    ) > MAX_CONTAINERS:
        raise Unreadable(TOO_COMPLEX)
    try:
        return BytesParser(policy=TOLERANT).parsebytes(raw)  # type: ignore[return-value]
    except Exception:  # noqa: BLE001  # the library raises more than one kind on a broken mail
        raise Unreadable(TOO_COMPLEX) from None


def parts_of(msg: EmailMessage) -> list[EmailMessage]:
    """Every leaf part, numbered by position: the number in `/parts/{n}` is index + 1."""

    def leaves(part: EmailMessage) -> list[EmailMessage]:
        # a mail attached to a mail is one attachment: its own parts are not this mail's
        if part.get_content_type() == "message/rfc822" or not part.is_multipart():
            return [part]
        return [leaf for child in part.iter_parts() for leaf in leaves(child)]  # type: ignore[arg-type]

    return leaves(msg)


def data_of(part: EmailMessage) -> bytes:
    """The bytes of a file part; for an attached mail, the mail itself."""
    if part.get_content_type() == "message/rfc822":
        inner = part.get_payload(0)
        return inner.as_bytes() if inner is not None else b""
    return part.get_payload(decode=True) or b""


def cids_of(parts: list[EmailMessage]) -> dict[str, int]:
    out = {}
    for number, part in enumerate(parts, 1):
        cid = str(part.get("Content-ID") or "").strip("<> ")
        if cid:
            out[cid] = number
    return out


def addresses(msg: EmailMessage, name: str) -> list[str]:
    try:
        header = msg[name]
        return [a.addr_spec for a in header.addresses] if header else []
    except Exception:  # noqa: BLE001 (a malformed header is shown as empty, not as an error)
        return []


def sender(msg: EmailMessage) -> tuple[str, str]:
    try:
        first = msg["From"].addresses[0]
        return first.display_name, first.addr_spec
    except Exception:  # noqa: BLE001
        return "", ""


def text_of(part: EmailMessage | None) -> str:
    if part is None:
        return ""
    try:
        text = part.get_content()
    except Exception:  # noqa: BLE001 (an unknown charset: show what decodes)
        text = part.get_payload(decode=True).decode("utf-8", "replace")
    # mail arrives with CRLF; the composer and quoting match on "\n" (the signature line above all)
    return text.replace("\r\n", "\n")


def read_message(
    raw: bytes, *, account_id: str, message_id: str, allow_images: bool, own_addr: str = ""
) -> dict:
    """One message to show; a mail Email can't read safely comes back with only `error` set."""
    try:
        return shown(raw, account_id, message_id, allow_images, own_addr)
    except Exception as error:  # noqa: BLE001
        log.warning("A mail could not be shown: %s", type(error).__name__)
        return {
            "message_id": message_id,
            "from_name": "",
            "from_addr": "",
            "to": [],
            "cc": [],
            "bcc": [],
            "sent_at": None,
            "html": None,
            "text": None,
            "blocked_images": 0,
            "attachments": [],
            "invite": None,
            "error": TOO_COMPLEX,
        }


def attachment_name(part: EmailMessage) -> str | None:
    """The name the reader and a draft resave both use for a file part; None for a body part."""
    if name := part.get_filename():
        return name
    if part.get_content_type() == "message/rfc822":
        inner = part.get_payload(0)
        subject = str(inner["Subject"] or "") if inner is not None else ""
        subject = "".join(c for c in subject[:80] if c.isprintable())
        return f"{subject or 'mail'}.eml"
    return "attachment" if part.get_content_disposition() == "attachment" else None


def size_of(part: EmailMessage) -> int:
    """The size of an attachment; base64 is measured from its text, not decoded."""
    if str(part.get("Content-Transfer-Encoding") or "").strip().lower() == "base64":
        text = part.get_payload()
        if isinstance(text, str):
            letters = "".join(text.split())
            return max(len(letters) * 3 // 4 - letters[-2:].count("="), 0)
    return len(data_of(part))


def shown(raw: bytes, account_id: str, message_id: str, allow_images: bool, own_addr: str) -> dict:
    msg = parse(raw)
    parts = parts_of(msg)
    html_part = msg.get_body(("html",))
    text_part = msg.get_body(("plain",))
    body_parts = {id(html_part), id(text_part)}
    path = f"/api/email/messages/{quote(account_id, safe='')}/{quote(message_id, safe='')}"
    html = text_of(html_part)
    cids = cids_of(parts)
    safe = safe_html(html, message_path=path, allow_images=allow_images, cids=cids)
    referenced = {c.lower() for c in CID_REF.findall(html)}
    attachments = []
    for number, part in enumerate(parts, 1):
        if id(part) in body_parts or part.get_content_type() == "text/calendar":
            continue
        cid = str(part.get("Content-ID") or "").strip("<> ")
        if cid and cid.lower() in referenced:
            continue  # an inline picture, not a file
        if name := attachment_name(part):
            attachments.append(
                {
                    "part": number,
                    "filename": name,
                    "size": size_of(part),
                    "content_type": part.get_content_type(),
                }
            )
    name, address = sender(msg)
    try:
        sent_at = msg["Date"].datetime.isoformat() if msg["Date"] else None
    except Exception:  # noqa: BLE001
        sent_at = None
    invite = read_invite(msg, own_addr)
    if invite:  # the router keeps this to itself: only the organizer's own mail may cancel
        # From only: Reply-To is free for any sender to set
        invite["sent_by_organizer"] = invite["organizer_addr"].lower() in {
            a.lower() for a in addresses(msg, "From")
        }
    return {
        "message_id": message_id,
        "from_name": name,
        "from_addr": address,
        "to": addresses(msg, "To"),
        "cc": addresses(msg, "Cc"),
        "bcc": addresses(msg, "Bcc"),
        "sent_at": sent_at,
        "html": safe.html if html_part is not None else None,
        "text": text_of(text_part) if text_part is not None else None,
        "blocked_images": safe.blocked_images,
        "attachments": attachments,
        "invite": invite,
        "error": None,
    }


def part_of(raw: bytes, number: int) -> EmailMessage | None:
    try:
        parts = parts_of(parse(raw))
    except Exception:  # noqa: BLE001
        return None
    return parts[number - 1] if 1 <= number <= len(parts) else None


def as_row(account_id: str, header: Header) -> SimpleNamespace:
    """A search hit shaped like a cache row, so one grouping serves both."""
    return SimpleNamespace(**asdict(header), account_id=account_id, back_at=None)


async def update_cache(
    sessions: async_sessionmaker, account_id: str, message_ids: list[str], **values
) -> None:
    async with sessions() as session, session.begin():
        for start in range(0, len(message_ids), 500):  # SQLite caps the variables in one statement
            where = (
                HeaderRow.account_id == account_id,
                HeaderRow.message_id.in_(message_ids[start : start + 500]),
            )
            if values:
                await session.execute(update(HeaderRow).where(*where).values(**values))
            else:  # moved or deleted: the next sync lists them where they went
                await session.execute(delete(HeaderRow).where(*where))


async def gather_limited(coros: list, timeout: float) -> list:
    async def one(coro):
        return await asyncio.wait_for(coro, timeout)

    return await asyncio.gather(*[one(c) for c in coros], return_exceptions=True)
