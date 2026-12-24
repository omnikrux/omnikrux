"""What every mail provider adapter offers, and the types they share."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from typing import Literal, Protocol

import aiohttp

Role = Literal["inbox", "sent", "drafts", "archive", "trash", "snoozed", "junk", "label", "other"]
TIMEOUT = aiohttp.ClientTimeout(total=30)
# the time to read a header grows much faster than its length, so a list row reads this much;
# recipients are counted on the whole header
HEADER_CHARS = 2_000


def address_of(value: str) -> tuple[str, str]:
    """`parseaddr` for a stranger's header, which must never stop a sync."""
    try:
        return parseaddr(value[:HEADER_CHARS])
    except Exception:  # noqa: BLE001  # the library raises more than one kind on broken text
        return "", ""


def recipient_count(*values: str) -> int:
    return sum("@" in part for value in values for part in value.split(","))


def addresses_of(values: list[str], **options) -> list[tuple[str, str]]:
    try:
        return getaddresses([v[:HEADER_CHARS] for v in values], **options)
    except Exception:  # noqa: BLE001
        return []


@dataclass(frozen=True)
class Endpoints:
    graph: str = "https://graph.microsoft.com/v1.0"
    gmail: str = "https://gmail.googleapis.com"
    gcal: str = "https://www.googleapis.com/calendar/v3"

    @property
    def mail(self):
        from omnikrux.mailsend import MailEndpoints  # X8's library

        return MailEndpoints(graph=self.graph, gmail=self.gmail.rstrip("/") + "/gmail/v1")


DEFAULT_ENDPOINTS = Endpoints()


@dataclass
class Folder:
    folder_id: str
    name: str
    role: str
    parent: str | None = None


@dataclass
class Header:
    message_id: str
    thread_id: str
    from_name: str
    from_addr: str
    to_count: int
    subject: str
    sent_at: datetime
    unread: bool
    flagged: bool
    has_attachment: bool
    invite: bool
    labels: list[str] = field(default_factory=list)
    to_name: str = ""  # the first recipient, for Drafts and Sent where the sender is you
    folder_id: str | None = None  # where a search found it, so a hit can join the cache


@dataclass
class Changes:
    upserts: list[Header]
    removed: list[str]
    cursor: str
    more: bool = False
    reset: bool = False  # the cursor was no good, so these upserts are the whole folder again


@dataclass
class Query:
    text: str = ""
    from_: str | None = None
    to: str | None = None
    subject: str | None = None
    has_attachment: bool = False
    flagged: bool = False


def term(key: str, value: str) -> str:
    """`key:value` for a Gmail or Graph search; a value with spaces keeps its words together."""
    value = value.replace('"', " ").strip()
    return f'{key}:"{value}"' if len(value.split()) > 1 else f"{key}:{value}"


class Found(list):
    """Search hits; `complete` is False when the time ran out before every folder was searched."""

    complete: bool = True


class Moved(list):
    """The new ids of the mails that moved. `old` are their ids before, `left` how many did not move."""

    old: list[str]
    left: int = 0


class ProviderError(Exception):
    """`code`: auth_failed, throttled, unreachable, not_found or rejected; `message` is plain words and
    never the provider's own answer."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message or MESSAGES.get(code, "The mail server refused the request.")
        super().__init__(self.message)


MESSAGES = {
    "auth_failed": "The mail server did not accept the sign-in. Sign in again in Settings.",
    "throttled": "The mail server is limiting connections. Retrying soon.",
    "unreachable": "The mail server could not be reached.",
    "not_found": "That message is no longer on the server.",
    "rejected": "The mail server refused the request.",
}


class Provider(Protocol):
    supports_idle: bool
    supports_delete_forever: bool

    async def folders(self) -> list[Folder]: ...
    async def changes(
        self,
        folder: Folder,
        cursor: str | None,
        known: dict[str, tuple[bool, bool]] | None = None,  # message id to (unread, flagged)
    ) -> Changes: ...
    async def older(self, folder: Folder, before: datetime, limit: int = 200) -> list[Header]: ...
    async def raw(self, message_id: str) -> bytes: ...
    async def search(self, query: Query, limit: int = 100) -> list[Header]: ...
    async def set_flags(
        self, ids: list[str], *, unread: bool | None = None, flagged: bool | None = None
    ) -> None: ...
    async def move(self, ids: list[str], to: Folder) -> list[str]: ...
    async def delete_forever(self, ids: list[str]) -> None: ...
    async def ensure_folder(self, role: Literal["snoozed"]) -> Folder: ...
    async def create_folder(self, name: str) -> Folder: ...
    async def rename_folder(self, folder: Folder, name: str) -> Folder: ...
    async def delete_folder(self, folder: Folder, trash: Folder | None) -> None: ...
    async def save_draft(self, message: EmailMessage, replace_id: str | None) -> str: ...
    async def draft(self, draft_id: str) -> bytes: ...
    async def delete_draft(self, draft_id: str) -> None: ...
    async def rsvp(
        self, message_id: str, uid: str, answer: Literal["accept", "tentative", "decline"]
    ) -> None: ...
    def idle(self, folder: Folder) -> AsyncIterator[None]: ...
    async def close(self) -> None: ...


def provider_for(
    creds: dict, endpoints: Endpoints, session: aiohttp.ClientSession, *, calendar_token=None
) -> Provider:
    """The adapter for a credentials answer from the hub (`creds["provider"]`)."""
    kind = creds.get("provider")
    if kind == "microsoft":
        from omnikrux.email.providers.graph import GraphProvider

        return GraphProvider(creds, endpoints, session)
    if kind == "google":
        from omnikrux.email.providers.gmail import GmailProvider

        return GmailProvider(creds, endpoints, session, calendar_token=calendar_token)
    if kind == "imap":
        from omnikrux.email.providers.imap import ImapProvider

        return ImapProvider(creds, endpoints, session)
    raise ProviderError("rejected", "This account type cannot be used for mail.")


async def api(
    session: aiohttp.ClientSession,
    method: str,
    url: str,
    token: str,
    *,
    json=None,
    data=None,
    params=None,
    headers: dict | None = None,
    raw: bool = False,
):
    """One HTTP call to a mail API. Failures become `ProviderError`; the provider's own answer is
    never kept (it can hold mail content)."""
    try:
        async with session.request(
            method,
            url,
            headers={"Authorization": f"Bearer {token}", **(headers or {})},
            json=json,
            data=data,
            params=params,
            timeout=TIMEOUT,
        ) as response:
            if response.status == 401:
                raise ProviderError("auth_failed")
            if response.status in (404, 410):
                raise ProviderError("not_found")
            if response.status in (408, 429) or response.status >= 500:
                raise ProviderError("unreachable")
            if response.status >= 400:
                raise ProviderError("rejected")
            if response.status == 204:
                return None
            if raw:
                return await response.read()
            return await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError):  # ValueError: a body that is no JSON
        raise ProviderError("unreachable") from None
