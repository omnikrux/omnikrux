"""The one public address that needs no sign-in (M23): `/ping/{secret}` and `/ping/{secret}/fail`.
A job calls it when it is done. The hub turns the secret into its digest and asks Monitoring;
the secret itself is never kept, logged or sent on. The body and the query are never read, and
the answers hold no name."""

import logging
import re

import aiohttp
from fastapi import APIRouter, Request, Response

from omnikrux.hub.people.credentials import digest
from omnikrux.hub.people.routes import Failures

router = APIRouter()
log = logging.getLogger(__name__)
SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")  # what `secrets.token_urlsafe(32)` makes
ASK_SECONDS = 4
HEADERS = {"Cache-Control": "no-store"}
NO_SUCH = "There is no such address."
TOO_MANY = "Too many wrong tries. Wait 15 minutes and try again."


def _text(text: str, status: int, **more: str) -> Response:
    return Response(text, status_code=status, media_type="text/plain", headers=HEADERS | more)


async def ask_monitoring(state, path: str, body: dict) -> bool | None:
    """Whether Monitoring knows the digest in `body`; None when it cannot answer now."""
    directory = state.directory
    target = directory.get("monitoring")
    if target is None or target.state(directory.now()) != "running":
        return None
    try:
        async with directory.http().post(
            f"{target.base_url}/internal/hub/{path}",
            json=body,
            headers=directory.headers("monitoring"),
            timeout=aiohttp.ClientTimeout(total=ASK_SECONDS),
            allow_redirects=False,
        ) as answer:
            return (await answer.json(content_type=None))["known"] if answer.status == 200 else None
    except (TimeoutError, aiohttp.ClientError, ValueError, KeyError, TypeError):
        return None


async def _take(secret: str, request: Request, failed: bool) -> Response:
    if request.method not in ("GET", "POST"):
        return _text("Use GET or POST.", 405, Allow="GET, POST")
    state = request.app.state
    if getattr(state, "ping_failures", None) is None:
        state.ping_failures = Failures()  # its own count: sign-in tries never lock a job out
    failures: Failures = state.ping_failures
    who = request.client.host if request.client else "unknown"
    locked = not failures.under(who)
    if not SHAPE.fullmatch(secret):  # a wrong shape never asks Monitoring
        if locked:
            return _text(TOO_MANY, 429)
        failures.add(who)
        return _text(NO_SUCH, 404)
    known = await ask_monitoring(state, "ping", {"digest": digest(secret), "failed": failed})
    if known is None:
        return _text("OmniKrux cannot take this call now. Try again.", 503)  # curl --retry
    if not known:  # the tries only turn a wrong address away: a right one is never locked out
        if locked:
            return _text(TOO_MANY, 429)
        failures.add(who)
        return _text(NO_SUCH, 404)
    return _text("OK", 200)


METHODS = ["GET", "POST", "HEAD", "PUT", "DELETE", "PATCH", "OPTIONS"]


@router.api_route("/ping/{secret}", methods=METHODS, include_in_schema=False)
async def ping(secret: str, request: Request) -> Response:
    return await _take(secret, request, False)


@router.api_route("/ping/{secret}/fail", methods=METHODS, include_in_schema=False)
async def ping_failed(secret: str, request: Request) -> Response:
    return await _take(secret, request, True)
