"""Notification channels in the hub's database. Secret fields (webhook addresses, tokens) are
encrypted and answered only as `secret_set`."""

import json
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux import blocked_hosts
from omnikrux.hub.address import is_local
from omnikrux.hub.models import ChannelRecord
from omnikrux.hub.notify.notices import iso
from omnikrux.security.secrets import SecretBox

log = logging.getLogger(__name__)
BUILTIN = "ch_omnikrux"
KINDS = (
    "omnikrux",
    "email",
    "slack",
    "teams",
    "ntfy",
    "webhook",
    "discord",
    "mattermost",
    "telegram",
    "matrix",
)
KIND_TITLES = {
    "omnikrux": "OmniKrux",
    "email": "Email",
    "slack": "Slack",
    "teams": "Teams",
    "ntfy": "ntfy",
    "webhook": "Webhook",
    "discord": "Discord",
    "mattermost": "Mattermost",
    "telegram": "Telegram",
    "matrix": "Matrix",
}
SECRET_FIELDS = {
    "omnikrux": (),
    "email": (),
    "slack": ("webhook_url",),
    "teams": ("webhook_url",),
    "ntfy": ("token",),
    "webhook": ("url", "bearer_token"),
    "discord": ("webhook_url",),
    "mattermost": ("webhook_url",),
    "telegram": ("token",),
    "matrix": ("token",),
}
REQUIRED_SECRETS = {
    "slack": ("webhook_url",),
    "teams": ("webhook_url",),
    "webhook": ("url",),
    "discord": ("webhook_url",),
    "mattermost": ("webhook_url",),
    "telegram": ("token",),
    "matrix": ("token",),
}
SETTING_FIELDS = {
    "email": ("account_id", "to"),
    "ntfy": ("server", "topic"),
    "telegram": ("chat_id",),
    "matrix": ("server", "room"),
}
_BOT_TOKEN = re.compile(r"^\d+:[A-Za-z0-9_-]{30,}$")
_CHAT_ID = re.compile(r"^(-?\d+|@\w{5,})$")
_TOPIC = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_ADDRESS = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


class ChannelInvalid(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass
class Channel:
    id: str
    kind: str
    name: str
    settings: dict
    is_default: bool
    secret_set: dict[str, bool]
    last_ok: bool | None
    last_message: str | None
    last_sent_at: datetime | None
    created_by: str | None = None  # who set it up; an email channel needs them to use its account

    def out(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "name": self.name,
            "builtin": self.kind == "omnikrux",
            "is_default": self.is_default,
            "settings": self.settings,
            "secret_set": self.secret_set,
            "last_ok": self.last_ok,
            "last_message": self.last_message,
            "last_sent_at": iso(self.last_sent_at),
        }


def _web(value: str, code: str, message: str) -> str:
    """https, or http to this machine (a receiver next to the hub)."""
    try:
        url = httpx.URL(value.strip())
    except httpx.InvalidURL:
        raise ChannelInvalid(code, message) from None
    if not url.host or not (url.scheme == "https" or (url.scheme == "http" and is_local(url.host))):
        raise ChannelInvalid(code, message)
    if blocked_hosts.is_blocked_ip(url.host):  # names are checked again when sending
        raise ChannelInvalid(code, blocked_hosts.REFUSED)
    return str(url)


def checked(
    kind: str, name: str, settings: dict, given: dict, stored: dict | None = None
) -> tuple[str, dict, dict]:
    """The clean name, settings and secrets of a channel; `given` secrets replace `stored` ones
    (an empty value clears an optional one). Raises ChannelInvalid in plain words."""
    if kind not in KINDS or kind == "omnikrux":
        raise ChannelInvalid("bad_kind", "That kind of channel doesn't exist.")
    name = (name or "").strip()
    if not 1 <= len(name) <= 60:
        raise ChannelInvalid("bad_name", "Give the channel a name of up to 60 characters.")
    unknown = (set(settings) - set(SETTING_FIELDS.get(kind, ()))) | (
        set(given) - set(SECRET_FIELDS[kind])
    )
    if unknown:
        raise ChannelInvalid("bad_field", f"A {KIND_TITLES[kind]} channel has no {min(unknown)}.")
    values = {**(stored or {}), **{k: v.strip() for k, v in given.items() if isinstance(v, str)}}
    values = {k: v for k, v in values.items() if v}
    for field in REQUIRED_SECRETS.get(kind, ()):
        if field not in values:
            if kind in ("telegram", "matrix"):
                raise ChannelInvalid("bad_token", "Fill in the token.")
            raise ChannelInvalid(
                "bad_url" if kind == "webhook" else "bad_webhook_url", "Fill in the address."
            )
    clean: dict = {}
    if kind == "slack" and not values["webhook_url"].startswith("https://hooks.slack.com/"):
        raise ChannelInvalid(
            "bad_webhook_url", "Slack webhook addresses start with https://hooks.slack.com/."
        )
    if kind == "teams":
        teams = "Use the https:// address Teams gave you."
        if not values["webhook_url"].startswith("https://"):
            raise ChannelInvalid("bad_webhook_url", teams)
        _web(values["webhook_url"], "bad_webhook_url", teams)  # the blocked-address check
    if kind == "discord" and not values["webhook_url"].startswith(
        "https://discord.com/api/webhooks/"
    ):
        raise ChannelInvalid(
            "bad_webhook_url",
            "Discord webhook addresses start with https://discord.com/api/webhooks/.",
        )
    if kind == "mattermost":
        _web(
            values["webhook_url"],
            "bad_webhook_url",
            "Use the https:// address Mattermost gave you (http only for this machine).",
        )
    if kind == "telegram":
        if not _BOT_TOKEN.match(values["token"]):
            raise ChannelInvalid("bad_token", "That doesn't look like a Telegram bot token.")
        chat = str(settings.get("chat_id") or "").strip()
        if not _CHAT_ID.match(chat):
            raise ChannelInvalid(
                "bad_chat", "A chat id is a number (or @name for a public channel)."
            )
        clean["chat_id"] = chat
    if kind == "matrix":
        clean["server"] = _web(
            str(settings.get("server") or ""),
            "bad_url",
            "Use an https:// address for the Matrix server (http only for this machine).",
        ).rstrip("/")
        room = str(settings.get("room") or "").strip()
        if not room.startswith("!") or len(room) > 255:
            raise ChannelInvalid("bad_room", "A room id starts with ! (not the #name of a room).")
        clean["room"] = room
    if kind == "webhook":
        values["url"] = _web(
            values["url"], "bad_url", "Use an https:// address (http only for this machine)."
        )
    if kind == "ntfy":
        clean["server"] = _web(
            str(settings.get("server") or "https://ntfy.sh"),
            "bad_url",
            "Use an https:// address for the ntfy server (http only for this machine).",
        ).rstrip("/")
        topic = str(settings.get("topic") or "").strip()
        if not _TOPIC.match(topic):
            raise ChannelInvalid(
                "bad_topic", "A topic is 1 to 64 letters, digits, dashes or underscores."
            )
        clean["topic"] = topic
    if kind == "email":
        clean["account_id"] = str(settings.get("account_id") or "")
        to = str(settings.get("to") or "").strip()
        if len(to) > 254 or not _ADDRESS.match(to):
            raise ChannelInvalid("bad_address", "Enter one mail address to send to.")
        clean["to"] = to
    return name, clean, values


def _channel(row: ChannelRecord, secret: dict) -> Channel:
    sent = row.last_sent_at
    return Channel(
        id=row.id,
        kind=row.kind,
        name=row.name,
        settings=dict(row.settings or {}),
        is_default=row.is_default,
        secret_set={field: field in secret for field in SECRET_FIELDS[row.kind]},
        last_ok=row.last_ok,
        last_message=row.last_message,
        last_sent_at=sent if sent is None or sent.tzinfo else sent.replace(tzinfo=UTC),
        created_by=row.created_by,
    )


class ChannelStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], box: SecretBox) -> None:
        self._sessionmaker = sessionmaker
        self._box = box

    def _open(self, row: ChannelRecord) -> dict:
        return json.loads(self._box.decrypt(row.secret_enc)) if row.secret_enc else {}

    async def list(self) -> list[Channel]:
        async with self._sessionmaker() as session:
            rows = (await session.execute(select(ChannelRecord))).scalars().all()
        rows = sorted(rows, key=lambda r: (r.kind != "omnikrux", r.name.lower(), r.id))
        return [_channel(row, self._open_or_empty(row)) for row in rows]

    def _open_or_empty(self, row: ChannelRecord) -> dict:
        """For the list only: an unreadable secret shows as not set, and the rest still lists."""
        try:
            return self._open(row)
        except Exception as exc:  # noqa: BLE001 (logged by type; the secret never is)
            log.warning("Cannot read the secrets of channel %s (%s)", row.id, type(exc).__name__)
            return {}

    async def get(self, channel_id: str) -> tuple[Channel, dict] | None:
        """The channel and its secrets."""
        async with self._sessionmaker() as session:
            row = await session.get(ChannelRecord, channel_id)
        if row is None:
            return None
        secret = self._open(row)
        return _channel(row, secret), secret

    async def default_id(self) -> str:
        async with self._sessionmaker() as session:
            query = select(ChannelRecord.id).where(ChannelRecord.is_default.is_(True))
            return (await session.execute(query)).scalars().first() or BUILTIN

    async def add(
        self, kind: str, name: str, settings: dict, secret: dict, created_by: str | None = None
    ) -> Channel:
        async with self._sessionmaker() as session:
            row = ChannelRecord(
                id=f"ch_{secrets.token_hex(6)}",
                kind=kind,
                name=name,
                settings=settings,
                secret_enc=self._box.encrypt(json.dumps(secret).encode()) if secret else None,
                is_default=False,
                created_by=created_by,
            )
            session.add(row)
            await session.commit()
            return _channel(row, secret)

    async def change(
        self,
        channel_id: str,
        name: str,
        settings: dict,
        secret: dict,
        created_by: str | None = None,
    ) -> Channel:
        """`created_by`: the person who now answers for the account (given when it changed)."""
        async with self._sessionmaker() as session:
            row = await session.get(ChannelRecord, channel_id)
            if row is None:
                raise KeyError(channel_id)
            row.name, row.settings = name, settings
            if created_by is not None:
                row.created_by = created_by
            row.secret_enc = self._box.encrypt(json.dumps(secret).encode()) if secret else None
            await session.commit()
            return _channel(row, secret)

    async def remove(self, channel_id: str) -> None:
        """Removing the default makes the built-in channel the default."""
        async with self._sessionmaker() as session:
            row = await session.get(ChannelRecord, channel_id)
            if row is None:
                return
            was_default = row.is_default
            await session.delete(row)
            if was_default:
                builtin = await session.get(ChannelRecord, BUILTIN)
                if builtin is not None:
                    builtin.is_default = True
            await session.commit()

    async def set_default(self, channel_id: str) -> None:
        async with self._sessionmaker() as session:
            await session.execute(update(ChannelRecord).values(is_default=False))
            await session.execute(
                update(ChannelRecord).where(ChannelRecord.id == channel_id).values(is_default=True)
            )
            await session.commit()

    async def record(
        self, channel_id: str, ok: bool, message: str | None
    ) -> tuple[datetime, bool | None]:
        """When it was sent, and whether the send before it worked (None: never sent)."""
        sent = datetime.now(UTC)
        async with self._sessionmaker() as session:
            row = await session.get(ChannelRecord, channel_id)
            if row is None:
                return sent, None
            before = row.last_ok
            row.last_ok, row.last_message, row.last_sent_at = ok, message, sent
            await session.commit()
        return sent, before
