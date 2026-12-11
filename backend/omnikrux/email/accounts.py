"""The hub's accounts and the credentials it lends for them, kept in memory only."""

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Literal, TypedDict
from urllib.parse import quote

from omnikrux.appkit import HubAnswered, HubClient, HubUnreachable
from omnikrux.security.identity import Identity

log = logging.getLogger(__name__)

Need = Literal["mail.read", "mail.send", "calendar"]
OAUTH_MARGIN = timedelta(seconds=60)
PASSWORD_KEEP = timedelta(minutes=10)
HUB_DOWN = "OmniKrux could not reach the hub. Try again in a moment."
KNOWN_CODES = {"account_not_found", "sign_in_expired", "need_not_granted", "provider_unreachable"}


class Account(TypedDict):
    id: str
    provider: str
    address: str
    name: str
    state: str
    needs: list[str]
    missing: list[str]


class AccountProblem(Exception):
    """`code` is account_not_found, sign_in_expired, need_not_granted, provider_unreachable or
    hub_unreachable; `message` is the hub's own plain words."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _problem(exc: Exception) -> AccountProblem:
    if isinstance(exc, HubUnreachable):
        return AccountProblem("hub_unreachable", HUB_DOWN)
    assert isinstance(exc, HubAnswered)
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    code = detail.get("code")
    if code is None and exc.status >= 500:  # a proxy or a hub that is starting, not an answer
        return AccountProblem("hub_unreachable", HUB_DOWN)
    if exc.status == 404:
        code = "account_not_found"
    elif code not in KNOWN_CODES:
        code = "provider_unreachable"
    message = detail.get("message") or {
        "account_not_found": "This account is no longer in OmniKrux.",
        "provider_unreachable": "The hub could not reach the mail provider.",
    }.get(code, "The hub could not lend this account.")
    return AccountProblem(code, str(message))


class HubAccounts:
    def __init__(self, hub: HubClient, *, now: Callable[[], datetime]) -> None:
        self._hub = hub
        self._now = now
        self._cache: dict[tuple[str, str], tuple[dict, datetime]] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._generation: dict[str, int] = {}

    async def list(self, person: Identity | None = None) -> list[Account]:
        """With a person: only the accounts they may use. None: every account, for the app's
        own background work (sync, jobs), which never shows the result to anyone."""
        try:
            answer = await self._hub.call("GET", "/internal/accounts?app=email", person=person)
            return answer["accounts"]
        except (HubUnreachable, HubAnswered) as exc:
            raise _problem(exc) from None

    async def creds(self, account_id: str, need: Need) -> dict:
        key = (account_id, need)
        async with self._locks.setdefault(key, asyncio.Lock()):
            cached = self._cache.get(key)
            if cached is not None and self._now() < cached[1]:
                return cached[0]
            generation = self._generation.get(account_id, 0)
            try:
                answer = await self._hub.call(
                    "POST",
                    f"/internal/accounts/{quote(account_id, safe='')}/credentials",
                    {"app": "email", "need": need},
                )
            except (HubUnreachable, HubAnswered) as exc:
                raise _problem(exc) from None
            if self._generation.get(account_id, 0) == generation:  # not forgotten meanwhile
                self._cache[key] = (answer, self._valid_until(answer))
            return answer

    def _valid_until(self, answer: dict) -> datetime:
        if answer.get("kind") == "oauth":
            expires = datetime.fromisoformat(answer["expires_at"])
            if expires.tzinfo is None:
                expires = expires.replace(tzinfo=UTC)
            return expires - OAUTH_MARGIN
        return self._now() + PASSWORD_KEEP

    def drop(self, account_id: str) -> None:
        self._generation[account_id] = self._generation.get(account_id, 0) + 1
        for key in [k for k in self._cache if k[0] == account_id]:
            del self._cache[key]
        for key in [k for k in self._locks if k[0] == account_id]:
            del self._locks[key]  # a forgotten account keeps no lock

    def reject(self, account_id: str) -> None:
        """The provider refused a token: fetch a fresh one next time (the caller retries once)."""
        for key in [k for k in self._cache if k[0] == account_id]:
            del self._cache[key]

    async def notify(
        self,
        title: str,
        *,
        link: str | None,
        level: str = "info",
        when: datetime | None = None,
        late: bool = False,
        account: str | None = None,
    ) -> None:
        """`account`: the notice is about this account, so only its users see it, in the bell
        only: the default channel may be read by people who may not use the account."""
        body = {
            "app": "email",
            "title": title,
            "when": when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if when else None,
            "link": link,
            "level": level,
            "channels": None,
            "late": late,
            "account": account,
            "bell_only": account is not None,
        }
        try:
            await self._hub.call("POST", "/internal/notify", body)
        except (HubUnreachable, HubAnswered) as exc:
            log.warning("Could not send a notice through the hub (%s)", type(exc).__name__)
