"""Shared HTTP plumbing: one client per platform, errors mapped to PlatformError, safe paging."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import inspect
import time
from collections.abc import AsyncIterator, Awaitable, Iterable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from . import ErrorCode, PlatformError

MAX_FILE = 1_000_000
MAX_ANSWER = 50_000_000  # no listing or file answer comes near this
_UNKNOWN_WAIT = 60.0
MAX_PAGES = 1000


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


def parse_dt(text: str | None) -> datetime | None:
    """An ISO time from a platform answer (Azure sends 7 fraction digits), or None."""
    if not text:
        return None
    try:
        d = datetime.fromisoformat(text)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=UTC)


def utc(when: datetime) -> datetime:
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def seconds(a: datetime | None, b: datetime | None) -> float | None:
    return max(0.0, (b - a).total_seconds()) if a and b else None


async def guard(missing: dict[str, str], field: str, right: str, coro: Awaitable[Any]) -> Any:
    """A part the token may not read: a 403 or 404 becomes None and a line in `missing`, never an error."""
    try:
        return await coro
    except PlatformError as e:
        if e.code not in ("forbidden", "not_found"):
            raise
        missing[field] = right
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
        self.skipped: list[str] = []  # repos a listing left out because the token may not read them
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
        body = bytearray()
        try:
            async with self._http.stream(method, url, **kw) as r:
                # packed twice, a few bytes unpack to gigabytes before they can be counted
                if "," not in r.headers.get("content-encoding", ""):
                    async for chunk in r.aiter_bytes():  # counted as unpacked
                        body += chunk
                        if len(body) > MAX_ANSWER:
                            break
                else:
                    r = None
                if r is not None:
                    r._content = bytes(body)  # what `.json()` reads; the stream itself is spent
        except httpx.HTTPError:
            r = None
        if len(body) > MAX_ANSWER:
            raise PlatformError("unreachable", f"the answer of {self.kind} is too large")
        if (
            r is None
        ):  # raised outside the except block: no __context__, whose text can carry the address
            raise PlatformError("unreachable", f"cannot reach {self.kind}")
        if (200 <= r.status_code < 300 and r.status_code != 203) or r.status_code in allow:
            return r
        raise self._fail(r)

    async def each_page(
        self, url: str, key: str | None = None, **kw: Any
    ) -> AsyncIterator[list[Any]]:
        """One list per answer, following Link: rel=next; `key` names the list inside an object answer.

        The next link is requested by its path and query on our own base address, so the token
        never goes to another host and a server behind a proxy with another public name still works.
        """
        nxt: Any = url
        for _ in range(MAX_PAGES):
            r = await self.call("GET", nxt, **kw)
            kw = {}  # the next link already carries the query
            body = r.json()
            yield body[key] if key else body
            link = r.links.get("next", {}).get("url")
            if not link:
                return
            u = httpx.URL(link)
            nxt = self._http.base_url.copy_with(path=u.path, query=u.query)
        raise PlatformError("unreachable", "too many pages")

    async def pages(self, url: str, key: str | None = None, **kw: Any) -> list[Any]:
        """Every item of a list answer."""
        return [x async for page in self.each_page(url, key, **kw) for x in page]

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        for name in _API:
            if name in cls.__dict__:
                fn = cls.__dict__[name]
                setattr(cls, name, (_safe_gen if inspect.isasyncgenfunction(fn) else _safe)(fn))


_API = ("repos", "tree", "read", "can_write", "open_fix", "fix_state", "settings", "orgs", "runs")


def _safe(fn: Any) -> Any:
    """An answer that is not JSON or not the shape we know becomes a PlatformError, not a crash."""

    @functools.wraps(fn)
    async def wrapped(self: Any, *a: Any, **kw: Any) -> Any:
        try:
            return await fn(self, *a, **kw)
        except (KeyError, IndexError, TypeError, ValueError):
            bad = True
        if bad:  # raised outside the except block: the JSON error text holds the whole body
            raise PlatformError("unreachable", f"{self.kind}: unexpected answer")

    return wrapped


def _safe_gen(fn: Any) -> Any:
    """The same for an async generator (runs)."""

    @functools.wraps(fn)
    async def wrapped(self: Any, *a: Any, **kw: Any) -> Any:
        bad = False
        try:
            async with contextlib.aclosing(fn(self, *a, **kw)) as inner:
                async for item in inner:
                    yield item
        except (KeyError, IndexError, TypeError, ValueError):
            bad = True
        if bad:
            raise PlatformError("unreachable", f"{self.kind}: unexpected answer")

    return wrapped
