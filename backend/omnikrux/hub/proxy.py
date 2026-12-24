"""The hub forwards each app's paths to the app, streaming both ways (HTTP and WebSocket).

The hub's own checks (trusted host, sign-in, same-origin writes) run before anything is forwarded;
the app gets the browser's Host and Origin, so its own same-origin checks still hold, and the
caller the hub signed in (`security.identity`), never the browser's cookie or token."""

import asyncio
import logging
import re
from contextlib import suppress
from dataclasses import replace

import aiohttp
from fastapi import APIRouter, HTTPException, Request, WebSocket
from starlette.background import BackgroundTask
from starlette.requests import ClientDisconnect
from starlette.responses import RedirectResponse, Response, StreamingResponse
from starlette.websockets import WebSocketDisconnect
from yarl import URL

from omnikrux.hub import ADMIN_APPS, KNOWN_APPS, grant_app
from omnikrux.hub.agents import UNLOCK_HEADER
from omnikrux.hub.apps import AppDirectory, RegisteredApp
from omnikrux.joinkey import HEADER
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import identity_of

log = logging.getLogger(__name__)

# Headers that belong to one connection, never forwarded (RFC 9110, 7.6.1).
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
    HEADER,
}
WS_OWN = {
    "sec-websocket-key",
    "sec-websocket-version",
    "sec-websocket-extensions",
    "sec-websocket-protocol",
}
# What the browser sends that is the hub's alone: its credentials and any identity it made up.
BROWSER_ONLY = {IDENTITY_HEADER, UNLOCK_HEADER, "authorization", "cookie"}
HEADERS_SECONDS = 120  # an app that sends no headers in this long is stuck, not slow
CONNECT_SECONDS = 5
REVOKED = 4401  # a stream closed because its session ended or its grants changed

router = APIRouter(include_in_schema=False)


def not_responding(title: str) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail={"code": "app_not_responding", "message": f"{title} is not responding."},
    )


def _target(directory: AppDirectory, path: str) -> RegisteredApp:
    """The app that serves `path`, ready to take it; otherwise the contract's error."""
    app = directory.owner(path)
    if app is None:
        known = next(
            (
                (app_id, title)
                for app_id, title in KNOWN_APPS.items()
                if path.startswith(f"/apps/{app_id}/")
            ),
            None,
        )
        if known is not None:
            raise HTTPException(
                status_code=404,
                detail={"code": "app_not_installed", "message": f"{known[1]} is not installed."},
            )
        raise HTTPException(status_code=404, detail="Not Found")
    state = app.state(directory.now())
    if state == "needs_newer_hub":
        raise HTTPException(
            status_code=503,
            detail={"code": "app_needs_newer_hub", "message": f"{app.title} needs a newer hub."},
        )
    if state != "running":
        raise not_responding(app.title)
    return app


def _url(app: RegisteredApp, scope: dict) -> URL:
    raw = scope.get("raw_path") or scope["path"].encode()
    query = scope.get("query_string") or b""
    target = app.base_url + raw.decode("latin-1") + (f"?{query.decode('latin-1')}" if query else "")
    return URL(target, encoded=True)


def _forward_headers(
    conn: Request | WebSocket, app: RegisteredApp, key: str, *, skip: set[str]
) -> list:
    identity = identity_of(conn)
    if identity is not None and identity.kind == "token":
        skip = skip | {"origin"}  # a script's call: the apps' same-origin checks are for browsers
    headers = [
        (name.decode("latin-1"), value.decode("latin-1"))
        for name, value in conn.scope["headers"]
        if name.decode("latin-1").lower() not in skip | BROWSER_ONLY
    ]
    headers.append((HEADER, key))
    if identity is not None:
        told = identity.for_app(grant_app(app.id))
        if identity.credential is not None and app.id in (
            "kubernetes",
            "compliance",
            "assistant",
            "secops",
            "email",
        ):
            # Kubernetes checks its port-forwards' callers; Compliance names who runs a scan;
            # the Assistant hands it back to reach other apps for this caller (`/internal/assistant`).
            told = replace(told, ref=conn.app.state.people.ref_of(identity.credential))
        headers.append((IDENTITY_HEADER, told.encode()))
    return headers


def _headers(conn: Request | WebSocket, app: RegisteredApp, *, skip: set[str]) -> list:
    headers = _forward_headers(conn, app, _directory(conn).join_key(app.id), skip=skip)
    if app.id in ADMIN_APPS:
        state = conn.app.state
        until = state.unlocks.until(identity_of(conn))
        if until is not None:
            headers.append((UNLOCK_HEADER, until.isoformat()))
    return headers


def _directory(conn: Request | WebSocket) -> AppDirectory:
    return conn.app.state.directory


@router.api_route(
    "/api/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
)
@router.api_route(
    "/apps/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
)
async def forward(request: Request) -> Response:
    directory = _directory(request)
    entry = re.fullmatch(r"/apps/([a-z0-9-]+)/?", request.url.path)
    if entry and request.method == "GET" and "text/html" in request.headers.get("accept", ""):
        return RedirectResponse(f"/#/{entry[1]}")  # a browser address, not an API call: the shell
    if request.url.path.startswith("/apps/"):  # the hub serves every app's UI itself (mount_ui)
        raise HTTPException(status_code=404, detail="Not Found")
    app = _target(directory, request.url.path)
    headers = _headers(request, app, skip=HOP_BY_HOP)
    has_body = "content-length" in request.headers or "transfer-encoding" in request.headers
    session: aiohttp.ClientSession = request.app.state.proxy_http
    hung_up = False

    async def incoming():
        nonlocal hung_up
        try:
            async for chunk in request.stream():
                yield chunk
        except ClientDisconnect:
            hung_up = True
            raise

    try:
        # shortcut: the deadline counts a slow upload too, upgrade if uploads over 2 minutes appear
        upstream = await asyncio.wait_for(
            session.request(
                request.method,
                _url(app, request.scope),
                headers=headers,
                data=incoming() if has_body else None,
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=None, connect=CONNECT_SECONDS),
            ),
            HEADERS_SECONDS,
        )
    except (aiohttp.ClientConnectionError, TimeoutError, ClientDisconnect) as exc:
        if hung_up or isinstance(exc, ClientDisconnect):  # the browser cancelled, the app is fine
            log.debug("The browser dropped %s", request.url.path)
            return Response(status_code=499)
        log.warning("%s didn't take %s (%s)", app.title, request.url.path, type(exc).__name__)
        raise not_responding(app.title) from None

    streams = request.app.state.streams

    async def body():
        # Closing the answer ends the stream when the caller's session or grants change.
        stream = streams.add(identity_of(request), grant_app(app.id), upstream.close)
        try:
            async for chunk in upstream.content.iter_any():
                yield chunk
        except aiohttp.ClientError as exc:  # the app went away mid-answer: end the stream
            if stream is None or stream in streams.open:
                log.warning("%s stopped answering %s (%s)", app.title, request.url.path, exc)
            raise  # drop the connection, so a cut download never looks like a finished file
        finally:
            streams.remove(stream)
            upstream.release()  # a browser that left mid-answer must not hold the connection

    response = StreamingResponse(
        body(), status_code=upstream.status, background=BackgroundTask(upstream.release)
    )
    response.raw_headers = [
        (name, value)
        for name, value in upstream.raw_headers
        if name.decode("latin-1").lower() not in HOP_BY_HOP | {"set-cookie", "clear-site-data"}
    ] + [
        (b"content-security-policy", b"sandbox")
    ]  # a page an app sends never runs as the hub  # an app never sets a cookie on the hub's origin
    return response


@router.websocket("/api/{path:path}")
async def forward_socket(websocket: WebSocket) -> None:
    directory = _directory(websocket)
    try:
        app = _target(directory, websocket.url.path)
    except HTTPException:
        await websocket.close(code=1008)  # before accepting: the browser sees a refusal (403)
        return
    headers = _headers(websocket, app, skip=HOP_BY_HOP | WS_OWN)
    session: aiohttp.ClientSession = websocket.app.state.proxy_http
    try:
        upstream = await session.ws_connect(
            _url(app, websocket.scope),
            headers=headers,
            protocols=websocket.scope.get("subprotocols") or (),
            autoclose=False,
            max_msg_size=0,
            timeout=aiohttp.ClientWSTimeout(ws_close=CONNECT_SECONDS),
        )
    except aiohttp.WSServerHandshakeError:  # the app refused it (as it would have here)
        await websocket.close(code=1008)
        return
    except (aiohttp.ClientError, TimeoutError) as exc:
        log.warning("%s didn't take %s (%s)", app.title, websocket.url.path, type(exc).__name__)
        await websocket.close(code=1008)
        return
    streams = websocket.app.state.streams
    revoked = asyncio.Event()
    stream = streams.add(identity_of(websocket), grant_app(app.id), revoked.set)
    try:
        await websocket.accept(subprotocol=upstream.protocol)
        await _pump(websocket, upstream, revoked)
    finally:
        streams.remove(stream)
        await upstream.close()


async def _pump(
    websocket: WebSocket, upstream: aiohttp.ClientWebSocketResponse, revoked: asyncio.Event
) -> None:
    async def from_browser() -> None:
        try:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    await upstream.close(code=message.get("code") or 1000)
                    return
                if message.get("text") is not None:
                    await upstream.send_str(message["text"])
                elif message.get("bytes") is not None:
                    await upstream.send_bytes(message["bytes"])
        except (WebSocketDisconnect, ConnectionError):
            return

    async def from_app() -> None:
        while True:
            message = await upstream.receive()
            if message.type == aiohttp.WSMsgType.TEXT:
                await websocket.send_text(message.data)
            elif message.type == aiohttp.WSMsgType.BINARY:
                await websocket.send_bytes(message.data)
            else:  # CLOSE, CLOSING, CLOSED or ERROR: pass the app's code and reason on
                closed = message.type == aiohttp.WSMsgType.CLOSE
                code = message.data if closed else upstream.close_code
                code = code if isinstance(code, int) and code not in (1005, 1006) else 1011
                reason = message.extra if closed else None
                with suppress(Exception):
                    await websocket.close(code=code, reason=reason or None)
                return

    async def until_revoked() -> None:
        await revoked.wait()
        with suppress(Exception):
            await websocket.close(code=REVOKED, reason="Signed out or access changed")

    tasks = [
        asyncio.create_task(from_browser()),
        asyncio.create_task(from_app()),
        asyncio.create_task(until_revoked()),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
