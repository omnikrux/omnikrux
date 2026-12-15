"""Shared HTTP plumbing: one client per platform, errors mapped to PlatformError, safe paging."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Iterable
from typing import Any
from urllib.parse import quote

import httpx

from . import ErrorCode, PlatformError

MAX_FILE = 1_000_000
_UNKNOWN_WAIT = 60.0


def enc(text: str) -> str:
    """Percent-encode one URL piece, slashes too."""
    return quote(text, safe="")


def decode(raw: bytes) -> str | None:
    """File text, or None for binary and for anything over 1 MB."""
    if len(raw) > MAX_FILE:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


async def gather_limited(coros: Iterable[Awaitable[Any]], limit: int = 8) -> list[Any]:
    gate = asyncio.Semaphore(limit)

    async def one(c: Awaitable[Any]) -> Any:
        async with gate:
            return await c

    return await asyncio.gather(*(one(c) for c in coros))


class Client:
    kind: Any = None

    def __init__(
        self,
        base_url: str,
        headers: dict[str, str],
        params: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        url = httpx.URL(base_url)
        if url.scheme not in ("http", "https") or not url.host:
            raise ValueError("the address must start with http:// or https://")
        # The token lives only in the client's headers; no attribute of ours holds it.
        # base_url ends with "/" so relative paths join under it, whatever its own path is.
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            params=params,
            timeout=httpx.Timeout(30.0, connect=10.0),
            follow_redirects=False,
            transport=transport,
        )

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self._http.base_url}>"

    async def aclose(self) -> None:
        await self._http.aclose()

    def _fail(self, r: httpx.Response) -> PlatformError:
        s = r.status_code
        text = r.text.lower() if s in (400, 422) else ""
        code: ErrorCode
        if s == 429 or (
            s == 403
            and ("retry-after" in r.headers or r.headers.get("x-ratelimit-remaining") == "0")
        ):
            return PlatformError("rate_limited", "rate limited", self._wait(r))
        if s == 401:
            code = "auth"
        elif s == 403:
            code = "forbidden"
        elif s == 404:
            code = "not_found"
        elif s == 409 or "already exists" in text:
            code = "conflict"
        else:
            return PlatformError("unreachable", f"unexpected answer (status {s})")
        return PlatformError(code, f"{self.kind}: {code}")

    @staticmethod
    def _wait(r: httpx.Response) -> float:
        h = r.headers
        try:
            if "retry-after" in h:
                return max(0.0, float(h["retry-after"]))
            reset = h.get("x-ratelimit-reset") or h.get("ratelimit-reset")
            if reset:
                return max(0.0, float(reset) - time.time())
        except ValueError:
            pass
        return _UNKNOWN_WAIT

    async def call(
        self, method: str, url: str, *, allow: tuple[int, ...] = (), **kw: Any
    ) -> httpx.Response:
        """Return the answer for 2xx and for the statuses in `allow`; raise PlatformError otherwise."""
        try:
            r = await self._http.request(method, url, **kw)
        except httpx.HTTPError:
            r = None
        if (
            r is None
        ):  # raised outside the except block: no __context__, whose text can carry the address
            raise PlatformError("unreachable", f"cannot reach {self.kind}")
        if (200 <= r.status_code < 300 and r.status_code != 203) or r.status_code in allow:
            return r
        raise self._fail(r)

    async def pages(self, url: str, **kw: Any) -> list[Any]:
        """Every item of a list answer, following Link: rel=next on the same host only."""
        out: list[Any] = []
        nxt: str | None = url
        origin = self._http.base_url
        while nxt:
            r = await self.call("GET", nxt, **kw)
            kw = {}  # the next link already carries the query
            out.extend(self.items(r.json()))
            nxt = r.links.get("next", {}).get("url")
            if nxt and not _same_origin(httpx.URL(nxt), origin):
                raise PlatformError("unreachable", "paging pointed to another host")
        return out

    @staticmethod
    def items(body: Any) -> list[Any]:
        return body


def _same_origin(a: httpx.URL, b: httpx.URL) -> bool:
    return (a.scheme, a.host, a.port) == (b.scheme, b.host, b.port)
