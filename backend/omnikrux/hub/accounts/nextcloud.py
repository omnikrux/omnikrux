"""Nextcloud Login Flow v2: the user grants access in the server's own browser page and the hub
receives a login name and an app password made for OmniKrux. Waiting sign-ins live in memory
(a hub restart drops them and the user starts again). The hub talks only to the origin the user
typed; anything else in an answer is refused."""

import asyncio
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

WAIT_SECONDS = 20 * 60  # Nextcloud's own limit for a login flow
POLL_GAP = 2.0  # never ask the server more often than this
MAX_PENDING = 20
CALL_SECONDS = 10
AGENT = {"User-Agent": "OmniKrux"}  # Nextcloud lists this as the device name
TIMED_OUT = "The Nextcloud sign-in timed out. Start again."


class NextcloudError(Exception):
    """`message` is plain words, never the server's answer."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


def origin(url: str) -> tuple[str, str, int] | None:
    try:
        parts = httpx.URL(url)
    except httpx.InvalidURL:
        return None
    if parts.scheme not in ("http", "https") or not parts.host:
        return None
    return parts.scheme, parts.host, parts.port or (443 if parts.scheme == "https" else 80)


def same_origin(a: str, b: str) -> bool:
    return origin(a) is not None and origin(a) == origin(b)


@dataclass
class Waiting:
    base: str  # what the user typed, no trailing slash
    login_url: str
    poll_endpoint: str
    poll_token: str
    account_id: str | None
    started: float
    last_poll: float = float("-inf")
    person: str = ""  # who started it: the account becomes theirs
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


@dataclass
class Granted:
    server: str
    login_name: str
    app_password: str


class NextcloudSignIns:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self._waiting: dict[str, Waiting] = {}

    def add(self, waiting: Waiting) -> str:
        now = self.clock()
        self._waiting = {
            key: w for key, w in self._waiting.items() if now - w.started < WAIT_SECONDS
        }
        while len(self._waiting) >= MAX_PENDING:
            self._waiting.pop(next(iter(self._waiting)))
        key = secrets.token_urlsafe(24)
        self._waiting[key] = waiting
        return key

    def get(self, key: str) -> Waiting | None:
        waiting = self._waiting.get(key)
        if waiting is not None and self.clock() - waiting.started >= WAIT_SECONDS:
            del self._waiting[key]
            return None
        return waiting

    def drop(self, key: str) -> None:
        self._waiting.pop(key, None)


async def start(http: httpx.AsyncClient, base: str, account_id: str | None, clock: float):
    """Ask the server for a login flow. Returns the waiting sign-in."""
    try:
        answer = await http.post(f"{base}/index.php/login/v2", headers=AGENT, timeout=CALL_SECONDS)
        body = answer.json() if answer.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        body = None
    if not isinstance(body, dict):
        raise NextcloudError(
            "That address did not answer like a Nextcloud server. Check it and try again."
        )
    poll = body.get("poll")
    login = body.get("login")
    if not (
        isinstance(poll, dict)
        and isinstance(poll.get("token"), str)
        and isinstance(poll.get("endpoint"), str)
        and isinstance(login, str)
    ):
        raise NextcloudError(
            "That address did not answer like a Nextcloud server. Check it and try again."
        )
    if not (same_origin(login, base) and same_origin(poll["endpoint"], base)):
        raise NextcloudError(
            "The server sent a sign-in address on another site, so OmniKrux refused it."
        )
    return Waiting(base, login, poll["endpoint"], poll["token"], account_id, clock)


async def poll(http: httpx.AsyncClient, waiting: Waiting) -> Granted | None:
    """None while the user has not granted access yet."""
    try:
        answer = await http.post(
            waiting.poll_endpoint,
            data={"token": waiting.poll_token},
            headers=AGENT,
            timeout=CALL_SECONDS,
        )
    except httpx.HTTPError:
        raise NextcloudError("Couldn't reach the Nextcloud server.") from None
    if answer.status_code == 404:
        return None
    try:
        body = answer.json() if answer.status_code == 200 else None
    except ValueError:
        body = None
    if not (
        isinstance(body, dict)
        and all(
            isinstance(body.get(k), str) and body[k] for k in ("server", "loginName", "appPassword")
        )
    ):
        raise NextcloudError("Nextcloud did not give OmniKrux a sign-in. Start again.")
    if not same_origin(body["server"], waiting.base):
        raise NextcloudError(
            "Nextcloud answered for another server, so OmniKrux refused it. Start again."
        )
    return Granted(waiting.base, body["loginName"], body["appPassword"])


async def revoke(http: httpx.AsyncClient, base: str, login: str, app_password: str) -> None:
    """Best effort: the app password stops working on the server."""
    await http.delete(
        f"{base}/ocs/v2.php/core/apppassword",
        headers={"OCS-APIRequest": "true"} | AGENT,
        auth=(login, app_password),
        timeout=CALL_SECONDS,
    )
