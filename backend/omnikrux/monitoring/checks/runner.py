"""Runs the website checks (M22): the loop wakes every 5 seconds and asks what is due, at most
10 calls at once, 10 seconds each. Every address and every redirect target (at most 5) passes
`addresses.resolves_blocked` before the call. No cookies, no sign-in, no own headers; the body
is read only when a text is expected, at most 1 MB. Errors are plain words and never hold the
address."""

from __future__ import annotations

import asyncio
import logging
import socket
import ssl
import time
from collections.abc import Callable
from datetime import UTC, datetime
from http.cookiejar import DefaultCookiePolicy
from typing import TYPE_CHECKING
from urllib.parse import urljoin

import httpx

from omnikrux.monitoring.addresses import resolves_blocked
from omnikrux.monitoring.checks.store import CheckStore, Result
from omnikrux.monitoring.models import CheckRow, now

if TYPE_CHECKING:
    from omnikrux.monitoring.services import MonitoringServices

log = logging.getLogger(__name__)

EVERY_SECONDS = 5.0
TIMEOUT = 10.0
AT_ONCE = 10
REDIRECTS = 5
BODY_MAX = 1_000_000
BLOCKED = (
    "The address leads to a cloud metadata or link-local address, which OmniKrux does not call"
)
EXPIRED = "The certificate has expired"


def _cert_ends(response: httpx.Response) -> datetime | None:
    stream = response.extensions.get("network_stream")
    ssl_object = stream.get_extra_info("ssl_object") if stream is not None else None
    cert = ssl_object.getpeercert() if ssl_object is not None else None
    if not cert or "notAfter" not in cert:
        return None
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), UTC)


def _words(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException):
        return "The site did not answer in 10 seconds"
    if isinstance(exc, httpx.TooManyRedirects):
        return "The site redirects too many times"
    cause = exc.__cause__ or exc.__context__
    while cause is not None and not isinstance(
        cause, ssl.SSLCertVerificationError | ConnectionRefusedError | socket.gaierror
    ):
        cause = cause.__cause__ or cause.__context__
    if isinstance(cause, ssl.SSLCertVerificationError):
        return EXPIRED if cause.verify_code == 10 else "The certificate cannot be trusted"
    if isinstance(cause, ConnectionRefusedError):
        return "The connection was refused"
    if isinstance(cause, socket.gaierror):
        return "The name of the site could not be found"
    return "The site could not be reached"


async def run_check(http: httpx.AsyncClient, row: CheckRow) -> Result:
    http.cookies.jar.set_policy(DefaultCookiePolicy(allowed_domains=[]))  # no cookies, ever
    url, began, cert = row.url, time.monotonic(), None
    try:
        for hop in range(REDIRECTS + 1):
            if await resolves_blocked(url):
                return Result(False, error=BLOCKED)
            request = http.build_request("GET", url)
            async with asyncio.timeout(TIMEOUT):
                response = await http.send(request, stream=True)
                try:
                    cert = _cert_ends(response) or cert
                    if response.is_redirect and response.headers.get("location"):
                        url = urljoin(url, response.headers["location"])
                        continue
                    status = response.status_code
                    ms = int((time.monotonic() - began) * 1000)
                    body = ""
                    if row.expect_text:
                        data = b""
                        async for part in response.aiter_bytes():
                            data += part
                            if len(data) >= BODY_MAX:
                                break
                        body = data[:BODY_MAX].decode("utf-8", "replace")
                finally:
                    await response.aclose()
            break
        else:
            return Result(False, error="The site redirects too many times")
    except (httpx.HTTPError, TimeoutError, ValueError) as exc:
        return Result(False, error=_words(exc), cert_ends_at=cert)
    good = status == row.expect_status if row.expect_status else 200 <= status < 400
    if not good:
        return Result(False, status, ms, f"The site answered {status}", cert)
    if row.expect_text and row.expect_text not in body:
        return Result(False, status, ms, "The page does not hold the expected text", cert)
    return Result(True, status, ms, None, cert)


class CheckRunner:
    def __init__(
        self,
        services: MonitoringServices,
        store: CheckStore,
        *,
        enabled: bool = True,
        clock: Callable[[], datetime] = now,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._services = services
        self._store = store
        self.enabled = enabled
        self._clock = clock
        self._transport = transport  # tests put a fake network here
        self._task: asyncio.Task | None = None
        self._limit = asyncio.Semaphore(AT_ONCE)
        self._busy: set[str] = set()  # a slow call is never started twice

    def start(self) -> None:
        if self.enabled and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._loop(), name="omnikrux-check-runner")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick(self._clock())
            except Exception:
                log.exception("The check runner failed this round; it tries again")
            await asyncio.sleep(EVERY_SECONDS)

    async def tick(self, at: datetime) -> None:
        due = [r for r in await self._store.due(at) if r.id not in self._busy]
        await asyncio.gather(*(self._one(row) for row in due))

    async def run_now(self, id: str) -> None:
        row = await self._store.get(id)
        if row is not None:
            await self._one(row)

    async def _one(self, row: CheckRow) -> None:
        self._busy.add(row.id)
        try:
            await self._call(row)
        finally:
            self._busy.discard(row.id)

    async def _call(self, row: CheckRow) -> None:
        async with self._limit:
            try:
                # a new client each time: nothing (cookies included) is kept between calls
                async with httpx.AsyncClient(
                    transport=self._transport, follow_redirects=False, timeout=TIMEOUT
                ) as http:
                    result = await run_check(http, row)
            except Exception:
                log.exception("A check failed in a way that was not expected")
                result = Result(False, error="The check could not be made")
            await self._store.record(row.id, result, self._clock())
