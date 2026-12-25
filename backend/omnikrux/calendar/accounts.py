"""The hub's accounts, and the credentials it lends. Tokens and passwords stay in memory:
OAuth tokens until 60 s before `expires_at`, a CalDAV password for a few minutes (so a password
changed in the hub is picked up) or until `forget`. Callers asking at once share one call to the
hub. Nothing the hub lends is logged."""

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from urllib.parse import quote

from omnikrux.appkit import HubAnswered, HubClient, HubUnreachable
from omnikrux.calendar.providers import ProviderError
from omnikrux.security.identity import Identity

APP = "calendar"
NEED = "calendar"
EARLY = timedelta(seconds=60)
PASSWORD_TTL = timedelta(minutes=5)
HUB_DOWN = "OmniKrux's hub can't be reached, so this account isn't available."


class HubAccounts:
    def __init__(self, hub: HubClient, clock: Callable[[], datetime]) -> None:
        self._hub = hub
        self._clock = clock
        self._cache: dict[str, tuple[dict, datetime]] = {}  # lent, valid until
        self._flights: dict[str, asyncio.Future] = {}

    async def busy(self, person: Identity | None) -> list[dict]:
        """The accounts `person` sees as busy times only: {"id", "name", "owner_name"}. An older
        hub has no such answer: nothing is shared that way there."""
        if person is None:
            return []
        try:
            body = await self._hub.call("GET", "/internal/accounts/busy", person=person)
        except HubUnreachable:
            raise ProviderError("unreachable", HUB_DOWN) from None
        except HubAnswered as exc:
            if exc.status in (404, 405):
                return []
            raise ProviderError("unreachable", HUB_DOWN) from None
        return list(body.get("accounts", []))

    async def list(self, person: Identity | None = None) -> list[dict]:
        """With a person: only the accounts they may use. None: every account, for the app's
        own background work (syncs, reminders, invites), which never shows it to anyone."""
        try:
            body = await self._hub.call("GET", f"/internal/accounts?app={APP}", person=person)
        except HubUnreachable:
            raise ProviderError("unreachable", HUB_DOWN) from None
        except HubAnswered:
            raise ProviderError("unreachable", HUB_DOWN) from None
        return list(body.get("accounts", []))

    async def creds(self, account_id: str) -> dict:
        cached = self._cache.get(account_id)
        if cached is not None and self._clock() < cached[1]:
            return cached[0]
        flight = self._flights.get(account_id)
        if flight is None:
            flight = self._flights[account_id] = asyncio.ensure_future(self._lend(account_id))
            flight.add_done_callback(
                lambda done: (
                    self._flights.pop(account_id, None),
                    done.cancelled() or done.exception(),  # read it: no "never retrieved" noise
                )
            )
        return await asyncio.shield(flight)  # one waiter leaving must not stop the others' call

    async def _lend(self, account_id: str) -> dict:
        try:
            lent = await self._hub.call(
                "POST",
                f"/internal/accounts/{quote(account_id, safe='')}/credentials",
                {"app": APP, "need": NEED},
            )
        except HubUnreachable:
            raise ProviderError("unreachable", HUB_DOWN) from None
        except HubAnswered as exc:
            raise _refused(exc) from None
        expires = lent.get("expires_at") if lent.get("kind") == "oauth" else None
        until = datetime.fromisoformat(expires) - EARLY if expires else self._clock() + PASSWORD_TTL
        self._cache[account_id] = (lent, until)
        return lent

    def drop(self, account_id: str) -> None:
        """The provider refused the token: ask the hub for a new one next time."""
        self._cache.pop(account_id, None)

    def forget(self, account_id: str) -> None:
        self._cache.pop(account_id, None)


def _refused(exc: HubAnswered) -> ProviderError:
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    message = str(detail.get("message") or "")
    code = detail.get("code")
    if exc.status == 409 and code == "sign_in_expired":
        return ProviderError("sign_in_expired", message or "Sign in again in Settings.")
    if exc.status == 403 and code == "need_not_granted":
        return ProviderError(
            "need_missing",
            message or "Sign in again in Settings to let Calendar use this account.",
        )
    if exc.status == 404:
        return ProviderError("not_found", "This account is no longer in OmniKrux.")
    return ProviderError("unreachable", "The account's provider can't be reached right now.")
