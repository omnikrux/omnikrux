"""Checks shared by every browser-facing route."""

import base64
import hashlib
import re
from pathlib import Path
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Requests that change something: a page on another site must not be able to send them.
WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def is_cross_origin(conn: HTTPConnection) -> bool:
    """True when a browser sent this request, or opened this socket, from another site (Origin
    host:port != Host).

    Browsers don't apply the same-origin policy to WebSockets, so any page could otherwise read
    every cluster's pods and logs; and any page can send a "simple" POST without asking first,
    so it could otherwise start a privileged node shell. Clients that send no Origin (CLI tools,
    tests) are not browsers. Every WebSocket route calls this and closes with 4403 before
    accepting; `CrossOriginWriteGuard` applies it to every write under /api.
    """
    origin = conn.headers.get("origin")
    if origin is None:
        return False
    host = (conn.headers.get("host") or "").lower()
    return not host or urlsplit(origin).netloc.lower() != host


def bearer_of(scope: Scope) -> str | None:
    """A service token in Authorization: a browser can't send one to another site without a CORS
    answer OmniKrux never gives, so the same-origin check is for cookie sessions only."""
    for name, value in scope.get("headers", ()):
        if name == b"authorization" and value[:7].lower() == b"bearer ":
            return value[7:].decode("latin-1").strip()
    return None


class CrossOriginWriteGuard:
    """Answers 403 to a POST, PUT, PATCH or DELETE under /api sent from another origin, before
    any route sees it. Reads and WebSockets pass through (sockets check for themselves)."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] in WRITE_METHODS
            and (scope["path"] == "/api" or scope["path"].startswith("/api/"))
            and is_cross_origin(HTTPConnection(scope))
            and bearer_of(scope) is None
        ):
            refused = JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
            await refused(scope, receive, send)
            return
        await self.app(scope, receive, send)


# Every hub answer: no other site may frame the console, and a baseline policy for the page
# itself. Images allow http: and https: because Email shows remote images on request; fonts
# allow data: because the build inlines the small ones.
SECURITY_HEADERS = (
    (b"x-frame-options", b"DENY"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
)
_INLINE_SCRIPT = re.compile(
    r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE
)


def content_policy(static_dir: Path | None) -> bytes:
    """The page's policy. Scripts run only from this origin, plus the inline scripts of the
    built index.html (the import map), allowed by their hash and nothing else."""
    page = static_dir / "index.html" if static_dir else None
    html = page.read_text(encoding="utf-8") if page and page.is_file() else ""
    hashes = [
        "'sha256-" + base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() + "'"
        for body in _INLINE_SCRIPT.findall(html)
    ]
    return "; ".join(
        (
            "default-src 'self'",
            " ".join(["script-src 'self'", *hashes]),
            "img-src 'self' data: blob: https: http:",
            "font-src 'self' data:",
            "style-src 'self' 'unsafe-inline'",
            "object-src 'none'",
            "base-uri 'none'",
            "frame-ancestors 'none'",
        )
    ).encode()


class SecurityHeaders:
    """Adds SECURITY_HEADERS and the content policy to every HTTP answer that does not set its own."""

    def __init__(self, app: ASGIApp, static_dir: Path | None = None):
        self.app = app
        self.headers = (*SECURITY_HEADERS, (b"content-security-policy", content_policy(static_dir)))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers += [item for item in self.headers if item[0] not in present]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
