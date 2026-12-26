"""The public address a server's program sends its numbers to (M26): `POST /server/report`, with
its key in `Authorization: Bearer`, never in the address. No sign-in. The hub checks the key's
shape, the size and the JSON, turns the key into its digest and passes digest and body to
Monitoring, which cleans every value again. The key is never kept, logged or sent on."""

import json

from fastapi import APIRouter, Request, Response

from omnikrux.appkit import limited_body
from omnikrux.hub.people.credentials import digest
from omnikrux.hub.people.routes import Failures
from omnikrux.hub.ping import METHODS, SHAPE, TOO_MANY, _text, ask_monitoring

router = APIRouter()
MOST_BYTES = 64 * 1024
WRONG_KEY = "This key is not known. Make a new key in OmniKrux and install again."


def _refuse_constant(name: str) -> None:
    raise ValueError(name)  # NaN and Infinity are not JSON


def _refused_key(failures: Failures, who: str, locked: bool) -> Response:
    if locked:
        return _text(TOO_MANY, 429)
    failures.add(who)
    return _text(WRONG_KEY, 401)


@router.api_route("/server/report", methods=METHODS, include_in_schema=False)
async def server_report(request: Request) -> Response:
    if request.method != "POST":
        return _text("Use POST.", 405, Allow="POST")
    state = request.app.state
    if getattr(state, "server_failures", None) is None:
        state.server_failures = Failures()  # its own count, apart from sign-in and jobs
    failures: Failures = state.server_failures
    who = request.client.host if request.client else "unknown"
    locked = not failures.under(who)
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not SHAPE.fullmatch(key):  # never asks Monitoring
        return _refused_key(failures, who, locked)
    body = await limited_body(request, MOST_BYTES)
    if body is None:
        return _text("The report is too large.", 413)
    try:
        report = json.loads(body, parse_constant=_refuse_constant)
    except (ValueError, RecursionError):
        return _text("The report is not JSON.", 400)
    version = report.get("version") if isinstance(report, dict) else None
    if type(version) is not int or version != 1:  # True is not 1 here
        return _text("This program does not match this OmniKrux. Install it again.", 400)
    known = await ask_monitoring(state, "server-report", {"digest": digest(key), "report": report})
    if known is None:
        return _text("OmniKrux cannot take this report now. It will be sent again.", 503)
    if not known:  # the tries only turn a wrong key away: a right one is never locked out
        return _refused_key(failures, who, locked)
    return _text("OK", 200)
