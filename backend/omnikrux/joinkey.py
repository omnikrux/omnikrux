"""The join keys: what the hub and the apps show each other on their internal routes.

Every internal request carries `X-OmniKrux-Join-Key`; a wrong or missing key answers 401 and is
logged without the key. Each app has its own key, so the hub knows which app is calling."""

import hmac
import ipaddress
import logging
from collections.abc import Mapping

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

HEADER = "x-omnikrux-join-key"
log = logging.getLogger(__name__)

NO_KEY = {"detail": {"code": "join_key", "message": "This needs OmniKrux's join key."}}


CALLER = "omnikrux.app"  # the scope entry where the hub's gate puts the calling app's id


def _sent(scope: Scope) -> bytes | None:
    for name, value in scope.get("headers", ()):
        if name == HEADER.encode():
            return value
    return None


def key_matches(scope: Scope, key: str) -> bool:
    sent = _sent(scope)
    return sent is not None and hmac.compare_digest(sent, key.encode())


def key_owner(scope: Scope, keys: Mapping[str, str]) -> str | None:
    """The app whose key the request carries; every key is compared, so timing says nothing."""
    sent = _sent(scope)
    owner = None
    for app_id, key in keys.items():
        if sent is not None and hmac.compare_digest(sent, key.encode()):
            owner = app_id
    return owner


def _is_remote_ip(address: str) -> bool:
    try:
        return not ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def caller(conn: HTTPConnection) -> str:
    """The app calling an internal route, from its key (set by `InternalGate`)."""
    return conn.scope[CALLER]


async def refuse(scope: Scope, receive: Receive, send: Send) -> None:
    client = scope.get("client")
    log.warning(
        "Refused %s %s from %s: wrong or missing join key",
        scope.get("method", "WEBSOCKET"),
        scope.get("path"),
        client[0] if client else "unknown",
    )
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    await JSONResponse(NO_KEY, status_code=401)(scope, receive, send)


class InternalGate:
    """The hub's gate: one process, two ports. The internal port answers only `/internal/*`,
    and only with an app's join key, which names the caller; the public port never answers
    `/internal/*`."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        keys: Mapping[str, str],
        internal_port: int,
        app_addresses: set[str] | None = None,
    ) -> None:
        self.app = app
        # Addresses that showed a join key: the public port refuses them (`PublicTrustedHost`).
        self.app_addresses = app_addresses if app_addresses is not None else set()
        self.keys = dict(keys)
        self.internal_port = internal_port

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        server = scope.get("server")
        internal = server is not None and server[1] == self.internal_port
        path: str = scope.get("path", "")
        is_internal_path = path == "/internal" or path.startswith("/internal/")
        if internal != is_internal_path:
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
                return
            await JSONResponse({"detail": "Not Found"}, status_code=404)(scope, receive, send)
            return
        if internal:
            owner = key_owner(scope, self.keys)
            if owner is None:
                await refuse(scope, receive, send)
                return
            scope[CALLER] = owner
            client = scope.get("client")
            if client and _is_remote_ip(client[0]):
                self.app_addresses.add(client[0])
        await self.app(scope, receive, send)


class JoinKeyGuard:
    """An app's gate: only the hub talks to an app, so every path but `/api/health` and
    `/api/ready` (the container and pod probes) needs the join key."""

    def __init__(self, app: ASGIApp, *, key: str) -> None:
        self.app = app
        self.key = key

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] in ("http", "websocket")
            and scope.get("path") not in ("/api/health", "/api/ready")
            and not key_matches(scope, self.key)
        ):
            await refuse(scope, receive, send)
            return
        await self.app(scope, receive, send)
