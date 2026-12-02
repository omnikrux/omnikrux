"""The bearer-token calls Google and Graph share: one token from the hub, one retry after a 401,
and errors in plain words. A response body is never put in a message or a log line."""

from typing import Any

import aiohttp

from omnikrux.calendar.accounts import HubAccounts
from omnikrux.calendar.providers import PROVIDER_SECONDS, ProviderError


class Bearer:
    def __init__(
        self, account_id: str, accounts: HubAccounts, http: aiohttp.ClientSession, name: str
    ) -> None:
        self.account_id = account_id
        self._accounts = accounts
        self._http = http
        self._name = name

    async def call(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        json: Any = None,
        headers: dict | None = None,
    ) -> Any:
        for attempt in (1, 2):
            token = (await self._accounts.creds(self.account_id))["access_token"]
            try:
                async with self._http.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers={**(headers or {}), "Authorization": f"Bearer {token}"},
                    timeout=aiohttp.ClientTimeout(total=PROVIDER_SECONDS),
                    allow_redirects=False,
                ) as response:
                    status = response.status
                    if status == 401 and attempt == 1:
                        self._accounts.drop(self.account_id)
                        continue
                    if status >= 400:
                        raise self._error(status)
                    if status == 204 or response.content_length == 0:
                        return None
                    try:
                        return await response.json(content_type=None)
                    except ValueError:
                        return None
            except (aiohttp.ClientError, TimeoutError):
                raise ProviderError("unreachable", f"Could not reach {self._name}.") from None
        raise AssertionError("unreachable")

    def _error(self, status: int) -> ProviderError:
        if status == 401:
            self._accounts.drop(self.account_id)
            return ProviderError(
                "sign_in_expired", f"{self._name} sign-in expired. Sign in again in Settings."
            )
        if status == 403:
            return ProviderError("rejected", "The calendar refused this change.")
        if status == 404:
            return ProviderError("not_found", "This event is no longer in the calendar.")
        if status in (409, 412):
            return ProviderError(
                "conflict",
                "This event changed in the calendar since it was loaded. Reload and try again.",
            )
        if status == 400:
            return ProviderError("rejected", "The calendar refused this change.")
        return ProviderError("unreachable", f"Could not reach {self._name}.")
