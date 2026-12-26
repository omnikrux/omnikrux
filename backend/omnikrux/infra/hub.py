"""The hub's cloud logins and the credentials it lends Cloud. Short-lived ones stay in memory
until 60 s before they expire; OCI's tenancy and regions and a token cloud's own API token for a
few minutes. Nothing the hub lends is stored or logged."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from urllib.parse import quote

from omnikrux.appkit import HubAnswered, HubClient, HubUnreachable
from omnikrux.cloud.http import CloudError

EARLY = timedelta(seconds=60)
PLAIN_TTL = timedelta(minutes=5)
LIST_SECONDS = 30.0
log = logging.getLogger(__name__)
HUB_DOWN = "OmniKrux's hub can't be reached, so this cloud account can't be read."


class HubCloud:
    def __init__(self, hub: HubClient, clock: Callable[[], datetime]) -> None:
        self._hub = hub
        self._clock = clock
        self._cache: dict[str, tuple[dict, datetime]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._listed: tuple[list[dict], float] | None = None

    async def accounts(self, *, fresh: bool = False) -> list[dict]:
        """The hub's cloud logins ({id, provider, name, scope}); raises CloudError when down."""
        now = asyncio.get_running_loop().time()
        if not fresh and self._listed and now - self._listed[1] < LIST_SECONDS:
            return self._listed[0]
        listed = await self._call("GET", "/internal/cloud/accounts")
        # An account removed (or added again, under the same id) must not keep its lent keys.
        added = {a["id"]: a.get("added_at") for a in listed}
        for old in self._listed[0] if self._listed else []:
            if old["id"] not in added or added[old["id"]] != old.get("added_at"):
                self.drop(old["id"])
        self._listed = (list(listed), now)
        return self._listed[0]

    async def creds(self, account_id: str) -> dict:
        lock = self._locks.setdefault(account_id, asyncio.Lock())
        async with lock:  # one hub call per account, even when sync and a detail ask at once
            cached = self._cache.get(account_id)
            if cached is not None and self._clock() < cached[1]:
                return cached[0]
            lent = await self._call(
                "POST", f"/internal/cloud/accounts/{_seg(account_id)}/credentials"
            )
            expires = lent.get("expires_at")
            until = (
                datetime.fromisoformat(expires) - EARLY if expires else self._clock() + PLAIN_TTL
            )
            self._cache[account_id] = (lent, until)
            return lent

    async def sign(self, account_id: str, method: str, url: str, body: bytes) -> dict:
        answer = await self._call(
            "POST",
            f"/internal/cloud/accounts/{_seg(account_id)}/sign",
            {"method": method, "url": url, "body": body.decode()},
        )
        return answer["headers"]

    async def session(self, account_id: str) -> dict:
        """An Oracle Cloud session token and its throwaway key for one run: never cached."""
        return await self._call("POST", f"/internal/cloud/accounts/{_seg(account_id)}/session")

    async def state_key(self, account_id: str) -> dict:
        """An Oracle login's Customer Secret Key for one run with state in a bucket: never cached."""
        return await self._call("POST", f"/internal/cloud/accounts/{_seg(account_id)}/state-key")

    async def changes(self, body: dict) -> None:
        """What one environment's watch saw, for the hub's change timeline."""
        await self._hub.call("POST", "/internal/changes", body)

    async def notify(
        self, title: str, link: str, environment: str | None = None, level: str = "warning"
    ) -> bool:
        """A bell notice for one environment (only people whose grant covers it see it); False
        when the hub did not take it, so the caller tries next time."""
        body = {
            "app": "infra",
            "title": title[:200],
            "link": link,
            "level": level,
        }
        if environment is not None:  # without one, everybody with a role in Cloud is told
            body["environment"] = environment
        try:
            await self._hub.call("POST", "/internal/notify", body)
        except (HubUnreachable, HubAnswered) as exc:
            log.warning("Could not send a notice through the hub (%s)", type(exc).__name__)
            return False
        return True

    def drop(self, account_id: str) -> None:
        """The cloud refused the credentials: ask the hub again next time."""
        self._cache.pop(account_id, None)

    async def _call(self, method: str, path: str, body: dict | None = None):
        try:
            return await self._hub.call(method, path, body)
        except HubUnreachable:
            raise CloudError(HUB_DOWN, code="hub_down") from None
        except HubAnswered as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            status = detail.get("status") if isinstance(detail.get("status"), int) else exc.status
            raise CloudError(
                str(detail.get("message") or HUB_DOWN),
                status=status,
                code=str(detail.get("code") or "hub_refused"),
            ) from None


def _seg(value: str) -> str:
    return quote(value, safe="")
