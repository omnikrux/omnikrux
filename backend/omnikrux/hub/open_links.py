"""Links that open without sign-in (C21): `/calendar-feed/{secret}.ics`, a person's own calendar
for their phone, and `/shared-board/{secret}`, a read-only board. Made like `/ping` (`ping.py`):
the hub turns the secret into its digest and asks Calendar; the secret is never kept, logged or
sent on. Both stay shut until an Admin turns on `Links without sign-in`, and turning it off shuts
every one at once. Each call checks again that the link's person may still use Calendar."""

import base64
import hashlib
import html
import json
from datetime import date, datetime
from typing import Any

import aiohttp
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from omnikrux.hub.address import public_address
from omnikrux.hub.api import audited_change
from omnikrux.hub.models import HubSetting
from omnikrux.hub.people.credentials import digest
from omnikrux.hub.people.routes import Failures
from omnikrux.hub.ping import METHODS, NO_SUCH, SHAPE, TOO_MANY
from omnikrux.security.identity import Identity, can

router = APIRouter()
KEY = "open_links"
ASK_SECONDS = 10  # a cold Team calendar is read in full once a minute
PRIVATE = {
    "Cache-Control": "private, no-store",
    "X-Robots-Tag": "noindex",
    "Referrer-Policy": "no-referrer",
}


async def links_on(state) -> bool:
    async with state.sessionmaker() as session:
        row = await session.get(HubSetting, KEY)
    return bool(row and json.loads(row.value).get("on"))


@router.get("/api/hub/open-links")
async def get_open_links(request: Request) -> dict[str, Any]:
    """Any signed-in person: Calendar's screens say whether links work and where they point."""
    state = request.app.state
    return {"on": await links_on(state), "address": await public_address(state, request)}


class OpenLinksIn(BaseModel):
    on: bool


@router.put("/api/hub/open-links")
async def put_open_links(body: OpenLinksIn, request: Request) -> dict[str, Any]:
    state = request.app.state
    async with (
        audited_change(
            request, "open_links_change", "Setting", "Links without sign-in", {"on": body.on}
        ),
        state.sessionmaker() as session,
    ):
        await session.merge(HubSetting(key=KEY, value=json.dumps({"on": body.on})))
        await session.commit()
    return await get_open_links(request)


def _text(text: str, status: int, **more: str) -> Response:
    return Response(text, status_code=status, media_type="text/plain", headers=PRIVATE | more)


async def _ask_calendar(state, body: dict) -> dict | None:
    """Calendar's answer for the digest in `body`; None when it cannot answer now."""
    directory = state.directory
    target = directory.get("calendar")
    if target is None or target.state(directory.now()) != "running":
        return None
    try:
        async with directory.http().post(
            f"{target.base_url}/internal/hub/open-link",
            json=body,
            headers=directory.headers("calendar"),
            timeout=aiohttp.ClientTimeout(total=ASK_SECONDS),
            allow_redirects=False,
        ) as answer:
            got = await answer.json(content_type=None) if answer.status == 200 else None
    except (TimeoutError, aiohttp.ClientError, ValueError):
        return None
    return got if isinstance(got, dict) and isinstance(got.get("known"), bool) else None


async def _may_use_calendar(state, person: Any, role: str) -> bool:
    """The account is still on and still holds the Calendar role the link needed to be made."""
    if not isinstance(person, str):
        return False
    who = await state.people.by_id(Identity("user", person, "", "", "sso"))
    return who is not None and can(who, "calendar", role)


async def _open(secret: str, kind: str, request: Request) -> tuple[Response | None, Any]:
    """(a refusal, None) or (None, Calendar's answer)."""
    if request.method not in ("GET", "HEAD"):
        return _text("Use GET.", 405, Allow="GET, HEAD"), None
    state = request.app.state
    if not await links_on(state):
        return _text(NO_SUCH, 404), None
    if getattr(state, "open_link_failures", None) is None:
        state.open_link_failures = Failures()  # its own count: never locks a sign-in or a job out
    failures: Failures = state.open_link_failures
    who = request.client.host if request.client else "unknown"
    locked = not failures.under(who)
    got = None
    if SHAPE.fullmatch(secret):  # a wrong shape never asks Calendar
        got = await _ask_calendar(state, {"digest": digest(secret), "kind": kind})
        if got is None:
            return _text("OmniKrux cannot answer now. Try again later.", 503), None
    if (
        not got
        or not got["known"]
        or not await _may_use_calendar(
            state, got.get("person"), "admin" if kind == "board" else "viewer"
        )
    ):
        if locked:
            return _text(TOO_MANY, 429), None
        failures.add(who)
        return _text(NO_SUCH, 404), None
    return None, got.get("answer")


@router.api_route("/calendar-feed/{name}", methods=METHODS, include_in_schema=False)
async def calendar_feed(name: str, request: Request) -> Response:
    secret = name.removesuffix(".ics") if name.endswith(".ics") else ""
    refused, answer = await _open(secret, "feed", request)
    if refused is not None:
        return refused
    if not isinstance(answer, str):
        return _text("OmniKrux cannot answer now. Try again later.", 503)
    return Response(answer, media_type="text/calendar; charset=utf-8", headers=PRIVATE)


# ---- the board page: plain HTML, no script, its one style allowed by its hash

STYLE = """
:root{color-scheme:light dark;--bg:#f6f5f1;--card:#fff;--ink:#1d2321;--soft:#5d6764;--line:#dcdad3;--tag:#e3efec;--tagink:#0b5f57}
@media (prefers-color-scheme:dark){:root{--bg:#121615;--card:#1b2120;--ink:#e6ebe9;--soft:#9aa5a2;--line:#2c3432;--tag:#163632;--tagink:#8fd6cc}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1400px;margin:0 auto;padding:24px 16px 40px}
h1{font-size:22px;margin:0 0 4px;overflow-wrap:anywhere}
.read{color:var(--soft);margin:0 0 20px;font-size:13px}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:14px;align-items:start}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px}
h2{font-size:14px;margin:0 0 10px}
h2 span{font-weight:400;color:var(--soft)}
ul{list-style:none;margin:0;padding:0;display:grid;gap:8px}
li{border:1px solid var(--line);border-radius:8px;padding:8px 10px;overflow-wrap:anywhere}
.meta{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px;font-size:12px;color:var(--soft)}
.tag{background:var(--tag);color:var(--tagink);border-radius:999px;padding:1px 8px}
.none{color:var(--soft);font-size:13px}
"""
STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
BOARD_POLICY = (
    f"default-src 'none'; style-src 'sha256-{STYLE_HASH}'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)


def _day(value: str) -> str:
    day = date.fromisoformat(value[:10])
    return f"{day.day} {day:%b %Y}"


def board_page(board: dict) -> str:
    e = html.escape
    read = datetime.fromisoformat(board["read_at"]).strftime("%H:%M UTC on %d %b %Y")
    columns = []
    for c in board["columns"]:
        items = []
        for t in c["tasks"]:
            meta = "".join(
                [
                    f'<span class="tag">{e(t["label"])}</span>' if t.get("label") else "",
                    f"<span>Due {e(_day(t['due']))}</span>" if t.get("due") else "",
                ]
            )
            items.append(
                f"<li>{e(t['title'])}{f'<div class=meta>{meta}</div>' if meta else ''}</li>"
            )
        body = f"<ul>{''.join(items)}</ul>" if items else '<p class="none">Nothing here.</p>'
        columns.append(
            f"<section><h2>{e(c['name'])} <span>{len(items)}</span></h2>{body}</section>"
        )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="robots" content="noindex">'
        f"<title>{e(board['title'])}</title><style>{STYLE}</style></head><body><main>"
        f"<h1>{e(board['title'])}</h1>"
        f'<p class="read">Read only. Read from OmniKrux at {e(read)}. '
        "Refreshes about every minute. Done tasks show for 14 days.</p>"
        f'<div class="cols">{"".join(columns)}</div></main></body></html>'
    )


@router.api_route("/shared-board/{secret}", methods=METHODS, include_in_schema=False)
async def shared_board(secret: str, request: Request) -> Response:
    refused, answer = await _open(secret, "board", request)
    if refused is not None:
        return refused
    try:
        page = board_page(answer)
    except (TypeError, KeyError, ValueError, AttributeError):  # an answer of the wrong shape
        return _text("OmniKrux cannot answer now. Try again later.", 503)
    return Response(
        page,
        media_type="text/html; charset=utf-8",
        headers=PRIVATE | {"Content-Security-Policy": BOARD_POLICY},
    )
