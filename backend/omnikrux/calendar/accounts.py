"""The hub's accounts, and the credentials it lends. Tokens and passwords stay in memory:
OAuth tokens until 60 s before `expires_at`, a CalDAV password until `forget`. Nothing the hub
lends is logged."""

from collections.abc import Callable
from datetime import datetime, timedelta
from urllib.parse import quote

from omnikrux.appkit import HubAnswered, HubClient, HubUnreachable
from omnikrux.calendar.providers import ProviderError

APP = "calendar"
NEED = "calendar"
EARLY = timedelta(seconds=60)
HUB_DOWN = "OmniKrux's hub can't be reached, so this account isn't available."


class HubAccounts:
    def __init__(self, hub: HubClient, clock: Callable[[], datetime]) -> None:
        self._hub = hub
        self._clock = clock
        self._cache: dict[str, tuple[dict, datetime | None]] = {}

    async def list(self) -> list[dict]:
        try:
            body = await self._hub.call("GET", f"/internal/accounts?app={APP}")
        except HubUnreachable:
            raise ProviderError("unreachable", HUB_DOWN) from None
        except HubAnswered:
            raise ProviderError("unreachable", HUB_DOWN) from None
        return list(body.get("accounts", []))

    async def creds(self, account_id: str) -> dict:
        cached = self._cache.get(account_id)
        if cached is not None and (cached[1] is None or self._clock() < cached[1] - EARLY):
            return cached[0]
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
        self._cache[account_id] = (
            lent,
            datetime.fromisoformat(expires.replace("Z", "+00:00")) if expires else None,
        )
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
