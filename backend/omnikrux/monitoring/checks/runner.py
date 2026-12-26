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

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.addresses import resolves_blocked
from omnikrux.monitoring.checks import certdates
from omnikrux.monitoring.checks.store import CheckStore, Result
from omnikrux.monitoring.models import CheckRow, now

if TYPE_CHECKING:
    from omnikrux.monitoring.services import MonitoringServices

log = logging.getLogger(__name__)

EVERY_SECONDS = 5.0
TIMEOUT = 10.0  # one call, connecting or reading
TOTAL = 20.0  # a check with all its redirects
AT_ONCE = 10
ASK_HUB_EVERY = 60.0  # jobs are judged only while the hub answers: their calls come through it
REDIRECTS = 5
BODY_MAX = 1_000_000
BLOCKED = (
    "The address leads to a cloud metadata or link-local address, which OmniKrux does not call"
)
EXPIRED = "The certificate has expired"
COMPRESSED = "The page came compressed, so its text could not be read"


def _cert_ends(response: httpx.Response) -> datetime | None:
    stream = response.extensions.get("network_stream")
    ssl_object = stream.get_extra_info("ssl_object") if stream is not None else None
    cert = ssl_object.getpeercert() if ssl_object is not None else None
    if not cert or "notAfter" not in cert:
        return None
    return datetime.fromtimestamp(ssl.cert_time_to_seconds(cert["notAfter"]), UTC)


def _words(exc: Exception) -> str:
    if isinstance(exc, httpx.TimeoutException | TimeoutError):
        return "The site did not answer in time"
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
    status = ms = None
    body = ""
    try:
        async with asyncio.timeout(TOTAL):  # all hops together, not each one
            for _ in range(REDIRECTS + 1):
                if await resolves_blocked(url):
                    return Result(False, error=BLOCKED, cert_ends_at=cert)
                request = http.build_request("GET", url, headers={"accept-encoding": "identity"})
                response = await http.send(request, stream=True)
                try:
                    ends = _cert_ends(response)
                    cert = min((c for c in (cert, ends) if c), default=None)  # the soonest end
                    # a redirect is followed unless it is the answer the check expects
                    if (
                        response.is_redirect
                        and response.headers.get("location")
                        and response.status_code != row.expect_status
                    ):
                        url = urljoin(url, response.headers["location"])
                        continue
                    status = response.status_code
                    ms = int((time.monotonic() - began) * 1000)
                    if row.expect_text:
                        if response.headers.get("content-encoding", "identity") != "identity":
                            return Result(False, status, ms, COMPRESSED, cert)
                        data = b""
                        async for part in response.aiter_bytes():
                            data += part
                            if len(data) >= BODY_MAX:
                                break
                        body = data[:BODY_MAX].decode("utf-8", "replace")
                    break
                finally:
                    await response.aclose()
            else:
                return Result(False, error="The site redirects too many times", cert_ends_at=cert)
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
        self._running: set[asyncio.Task] = set()
        self._tls = ssl.create_default_context()  # built once: building it takes real time
        self._asked_at: datetime | None = None
        self._judged_once = False  # the first answer after a start counts a restart as a gap
        self._dating = False  # one send of dates to Calendar at a time

    def start(self) -> None:
        if self.enabled and (self._task is None or self._task.done()):
            self._task = asyncio.create_task(self._loop(), name="omnikrux-check-runner")

    async def stop(self) -> None:
        task, self._task = self._task, None
        calls = [task, *self._running] if task is not None else list(self._running)
        for call in calls:
            call.cancel()
        await asyncio.gather(*calls, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await self.tick(self._clock(), wait=False)
            except Exception:
                log.exception("The check runner failed this round; it tries again")
            task = asyncio.create_task(self._services.uptime_report.tick(self._clock()))
            self._running.add(task)  # a mail that is tried again must not hold the checks
            task.add_done_callback(self._running.discard)
            if not self._dating:  # Calendar slow or off must never hold the checks
                self._dating = True
                task = asyncio.create_task(self.sync_dates(self._clock()))
                self._running.add(task)
                task.add_done_callback(self._running.discard)
            await asyncio.sleep(EVERY_SECONDS)

    async def tick(self, at: datetime, *, wait: bool = True) -> None:
        """Starts what is due. The loop does not wait for the calls (a slow site must not delay
        the others, or make a check late); tests do."""
        due = [r for r in await self._store.due(at) if r.id not in self._busy]
        self._busy.update(r.id for r in due)
        tasks = [asyncio.create_task(self._one(row)) for row in due]
        self._running.update(tasks)
        for task in tasks:
            task.add_done_callback(self._running.discard)
        await self._judge_jobs(at)  # after the websites are started: a sick hub never delays them
        if wait:
            await asyncio.gather(*tasks)

    async def _judge_jobs(self, at: datetime) -> None:
        """Once a minute ask the hub (the lightest internal call). While it does not answer, no
        job is judged: a call may have been lost. When it answers again, the gap is looked at
        before anything is called late."""
        hub = self._services.hub
        if hub is None:
            return
        if self._asked_at is not None and (at - self._asked_at).total_seconds() < ASK_HUB_EVERY:
            return
        self._asked_at = at
        try:
            await hub.call("GET", "/internal/public-address")
        except HubUnreachable:
            return  # judged only right after an answer, never on an old one
        except HubAnswered:  # the hub answered, with an error: it is listening
            pass
        await self._store.listening(at, restarted=not self._judged_once)
        self._judged_once = True
        await self._store.late(at)

    async def sync_dates(self, at: datetime) -> None:
        """Sends the certificate dates Calendar does not have yet (a few checks, once an hour
        each); only what Calendar says it saved is marked as sent."""
        try:
            hub = self._services.hub
            rows = await self._store.dates_due(at, certdates.MOST) if hub is not None else []
            if rows:
                saved = await certdates.send(hub, [certdates.item(r) for r in rows])
                if saved:
                    gone = {
                        r.id: (r.cert_owner_id, r.cert_date_next if r.cert_owner_id else None)
                        for r in rows
                    }
                    await self._store.dates_sent({i: gone[i] for i in saved if i in gone})
        except Exception:
            log.exception("The certificate dates could not be sent; they are tried again")
        finally:
            self._dating = False

    async def run_now(self, id: str) -> None:
        row = await self._store.get(id)
        if row is not None and row.id not in self._busy:
            self._busy.add(row.id)
            await self._one(row)

    async def _one(self, row: CheckRow) -> None:
        try:
            await self._call(row)
        finally:
            self._busy.discard(row.id)

    async def _call(self, row: CheckRow) -> None:
        async with self._limit:
            try:
                # a new client each time: nothing (cookies included) is kept between calls
                async with httpx.AsyncClient(
                    transport=self._transport,
                    follow_redirects=False,
                    timeout=TIMEOUT,
                    verify=self._tls,
                    trust_env=False,  # no proxy from the environment: the address check is the guard
                ) as http:
                    result = await run_check(http, row)
            except Exception:
                log.exception("A check failed in a way that was not expected")
                result = Result(False, error="The check could not be made")
            at = self._clock()
            # time down inside a quiet window is planned, not down (the uptime numbers)
            quiet = row.state == "failing" and await self._services.quiet.for_check(at, row.name)
            await self._store.record(row.id, result, at, quiet=bool(quiet), url=row.url)
