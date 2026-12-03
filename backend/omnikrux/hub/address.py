"""The hub's public address: where a browser (and a provider's sign-in redirect) reaches it.

The saved value wins; else the origin of the browser's latest request to the hub; else the
default published address."""

from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request

from omnikrux.hub.models import HubSetting

DEFAULT_ADDRESS = "http://127.0.0.1:8080"
KEY = "public_address"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "host.docker.internal")


class BadAddress(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def is_local(host: str) -> bool:
    host = host.lower().strip("[]")
    return host in LOCAL_HOSTS or host.endswith(".localhost")


def needs_https(address: str) -> bool:
    parts = urlsplit(address)
    return parts.scheme == "http" and not is_local(parts.hostname or "")


def checked(address: str) -> str:
    """`https://host[:port]` (or http for a local host), without a trailing slash."""
    try:
        parts = urlsplit(address.strip())
        parts.port  # noqa: B018 (raises on a bad port)
    except ValueError:
        raise BadAddress("bad_address", "That is not a web address.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BadAddress("bad_address", "Start with http:// or https:// and a host name.")
    if (
        parts.path not in ("", "/")
        or parts.query
        or parts.fragment
        or parts.username is not None
    ):
        raise BadAddress(
            "bad_address",
            "Give only the scheme and host, like https://omnikrux.example.com, with no path.",
        )
    if needs_https(address):
        raise BadAddress("needs_https", "Use https:// for any address other than localhost.")
    return f"{parts.scheme}://{parts.netloc.lower()}"


def origin_of(request: Request) -> str:
    return f"{request.url.scheme}://{request.headers.get('host') or request.url.netloc}"


def remember_origin(request: Request) -> None:
    """A router dependency: the origin the browser used, for when no address is saved."""
    request.app.state.seen_origin = origin_of(request)


async def saved_address(sessionmaker: async_sessionmaker[AsyncSession]) -> str | None:
    async with sessionmaker() as session:
        row = await session.get(HubSetting, KEY)
    return row.value if row else None


async def save_address(sessionmaker: async_sessionmaker[AsyncSession], address: str | None) -> None:
    async with sessionmaker() as session:
        if address is None:
            await session.execute(delete(HubSetting).where(HubSetting.key == KEY))
        else:
            await session.merge(HubSetting(key=KEY, value=address))
        await session.commit()


async def public_address(state: Any, request: Request | None = None) -> str:
    """`state` is the hub's `app.state`; `request` a browser request, never an internal one."""
    saved = await saved_address(state.sessionmaker)
    if saved:
        return saved
    if request is not None:
        return origin_of(request)
    return getattr(state, "seen_origin", None) or DEFAULT_ADDRESS
