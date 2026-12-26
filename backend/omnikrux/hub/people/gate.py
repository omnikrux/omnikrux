"""The hub's sign-in gate on the public port: who is calling (session cookie or service token),
and whether they may reach this path at all. Routes and apps check finer roles themselves."""

import re

from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.websockets import WebSocket

from omnikrux.hub import ADMIN_APPS
from omnikrux.hub.address import is_local
from omnikrux.hub.apps import AppDirectory
from omnikrux.hub.people.store import READ_TOKEN, People
from omnikrux.joinkey import CALLER
from omnikrux.security.identity import (
    HUB_APP,
    SATISFIES,
    SCOPE_KEY,
    Identity,
    forbidden,
    signed_out,
)
from omnikrux.web_security import WRITE_METHODS, bearer_of

SESSION_COOKIE = "omnikrux_session"
SIGNIN_COOKIE = "omnikrux_signin"
SETUP_NEEDED = {
    "code": "setup_needed",
    "message": "OmniKrux is not set up yet. Enter the setup code from the container log.",
}
HTTPS_REQUIRED = {
    "code": "https_required",
    "message": "Compliance mode is on: sign in over HTTPS, or from this machine.",
}
HSTS = (b"strict-transport-security", b"max-age=31536000")
NO_ACCESS = {
    "code": "no_access",
    "message": "Your account has no OmniKrux access. Ask an administrator to add you.",
}
BROWSER_ONLY = {
    "code": "browser_only",
    "message": "The agent terminal opens only in a browser signed in here, not with a token.",
}
# Paths anyone may reach: the health check, who-am-I, signing in and out, first setup.
OPEN = ("/api/health", "/api/hub/me", "/api/hub/signout")
OPEN_PREFIXES = ("/api/hub/signin/", "/api/hub/setup")
# Hub reads that show hub-wide settings: Viewer on OmniKrux.
SETTINGS_READS = (
    "/api/hub/channels",
    "/api/hub/oauth-clients",
    "/api/hub/address",
    "/api/hub/alive",
    "/api/hub/backups",
    "/api/hub/people",
    "/api/hub/invites",
    "/api/hub/grants",
    "/api/hub/tokens",
    "/api/hub/sso",
    "/api/hub/session-settings",
    "/api/hub/compliance",
    "/api/settings",
    "/api/cloud/logins",
    "/api/cloud/accounts",
    "/api/cloud/discovered",
)
# Hub writes any signed-in person may send.
ANYONE_WRITES = (
    re.compile(r"/api/hub/notices(/.*)?"),
    re.compile(r"/api/clusters/[^/]+/retry"),
    re.compile(r"/api/clusters/[^/]+/unlock"),  # a person who may change it (the route checks)
    re.compile(r"/api/hub/my-tokens(/[^/]+(/asks)?)?"),  # their own agent tokens (the route checks)
    re.compile(r"/api/hub/me/(password|totp|totp/new|sessions)"),  # their own sign-in
)
SIGNED_IN = ("", "")
READ_ONLY_TOKEN = {"code": "read_only_token", "message": "This token can only read."}
# The apps a read token may hold (X230): never mail, calendar, the Assistant or agents.
READ_APPS = ("kubernetes", "monitoring", "infra", "compliance", "secops")
# The hub's own reads a read token may send; every other hub path is refused, new ones too.
READ_HUB = ("/api/health", "/api/hub/me", "/api/hub/apps", "/api/clusters")
# Mail and calendar accounts are personal (the routes check who owns each): Viewer on OmniKrux,
# Email or Calendar sees their own; changing one (which reaches out to a server) takes Operator on
# Email or Calendar, or Admin on OmniKrux. The OAuth app registrations stay Admin.
ACCOUNTS = "accounts"
ACCOUNT_APPS = frozenset({HUB_APP, "email", "calendar"})


def opens_accounts(app: str, held: str, role: str) -> bool:
    """A grant of `held` on `app` lets its holder do `role` work in Settings, Accounts."""
    if app == HUB_APP:  # OmniKrux itself has no Operator work: changes stay the admin's
        return held == "admin" or (role == "viewer" and role in SATISFIES[held])
    return app in ACCOUNT_APPS and role in SATISFIES[held]


def _under(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def guarded(path: str) -> bool:
    """The API and the apps' paths; the shell's own files are open (they hold no data)."""
    return _under(path, "/api") or _under(path, "/apps")


def needs(method: str, path: str, directory: AppDirectory) -> tuple[str, str]:
    """(app, role) the caller needs for this path, or `SIGNED_IN` for anyone signed in. For an
    app's path any grant on that app passes here; the app checks the scope itself."""
    owner = directory.owner(path)
    if owner is not None and owner.id in ADMIN_APPS:
        return HUB_APP, "admin"
    if owner is not None:
        # Compliance also takes its Members (their own tasks; the app's routes ask Viewer).
        return owner.id, "member" if owner.id == "compliance" else "viewer"
    if (
        _under(path, "/api/hub/accounts")
        or path == "/api/hub/oauth/callback"
        or (path == "/api/hub/oauth-clients" and method not in WRITE_METHODS)
    ):
        return ACCOUNTS, "operator" if method in WRITE_METHODS else "viewer"
    if _under(path, "/api/audit") and method not in WRITE_METHODS:  # retention is the admin's
        # shortcut: one Auditor on OmniKrux reads every app's trail; per-app auditors with X44.
        return HUB_APP, "auditor"
    if method in WRITE_METHODS:
        if any(p.fullmatch(path) for p in ANYONE_WRITES):
            return SIGNED_IN
        return HUB_APP, "admin"
    if any(_under(path, p) for p in SETTINGS_READS):
        return HUB_APP, "viewer"
    return SIGNED_IN


def read_token_may(scope: Scope, directory: AppDirectory) -> bool:
    """A read token sends only GET, never a websocket, and only to a read app or `READ_HUB`."""
    if scope["type"] != "http" or scope["method"] not in ("GET", "HEAD"):
        return False
    owner = directory.owner(scope["path"])
    return scope["path"] in READ_HUB if owner is None else owner.id in READ_APPS


def browser_session(identity: Identity) -> bool:
    """A person in their own browser session: never a token, never the Assistant."""
    cred = identity.credential
    return identity.kind == "user" and cred is not None and cred[0] == "session"


def cookie_of(scope: Scope, name: str) -> str | None:
    # Starlette's parser skips a malformed cookie; SimpleCookie would drop the whole header.
    return HTTPConnection(scope).cookies.get(name)


async def identify(scope: Scope, people: People, *, cookies: bool = True) -> Identity | None:
    """A bearer token wins over a cookie: a script never rides on someone's browser session."""
    token = bearer_of(scope)
    if token is not None:
        return await people.token_identity(token)
    secret = cookie_of(scope, SESSION_COOKIE) if cookies else None
    return await people.session_identity(secret) if secret else None


def _secure(scope: Scope) -> bool:
    """Over HTTPS (here, or at a trusted proxy), or from this machine."""
    client = scope.get("client")
    return scope.get("scheme") in ("https", "wss") or bool(client and is_local(client[0]))


async def _refuse(scope: Scope, receive: Receive, send: Send, status: int, detail, code: int):
    if scope["type"] == "websocket":
        # Closed before accept, the browser would see only 1006; accepted first, it gets the code.
        websocket = WebSocket(scope, receive, send)
        await websocket.accept()
        await websocket.close(code)
        return
    await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)


def _with_hsts(send: Send) -> Send:
    async def sending(message) -> None:
        if message["type"] == "http.response.start":
            message["headers"] = [*message.get("headers", []), HSTS]
        await send(message)

    return sending


class SignInGate:
    """Outside the hub's routes, on the public port: puts the caller in the scope, answers 503
    until the install is claimed, 401 without a caller, 403 without the role this path needs."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or CALLER in scope:
            await self.app(scope, receive, send)  # lifespan, or an app on the internal port
            return
        scope.pop(SCOPE_KEY, None)
        state = scope["app"].state
        people: People = state.people
        path: str = scope["path"]
        strict = await people.strict()
        if strict and scope.get("scheme") == "https":
            send = _with_hsts(send)
        if not guarded(path):
            await self.app(scope, receive, send)
            return
        # Compliance mode on: no session cookie and no sign-in over plain HTTP from elsewhere.
        plain = strict and not _secure(scope)
        identity = await identify(scope, people, cookies=not plain)
        if identity is not None:
            scope[SCOPE_KEY] = identity
        read_only = identity is not None and identity.method == READ_TOKEN
        if read_only and not read_token_may(scope, state.directory):
            await _refuse(scope, receive, send, 403, READ_ONLY_TOKEN, 4403)
            return
        if path in OPEN or path.startswith(OPEN_PREFIXES):
            if plain and path.startswith(OPEN_PREFIXES):
                await _refuse(scope, receive, send, 403, HTTPS_REQUIRED, 4403)
                return
            await self.app(scope, receive, send)
            return
        if not await people.claimed():
            await _refuse(scope, receive, send, 503, SETUP_NEEDED, 4503)
            return
        if identity is None:
            await _refuse(scope, receive, send, 401, signed_out().detail, 4401)
            return
        if not identity.grants:
            await _refuse(scope, receive, send, 403, NO_ACCESS, 4403)
            return
        app, role = needs(scope.get("method", "GET"), path, state.directory)
        # Any scope will do here: finer checks inside an app are the app's (hub grants have none).
        allowed = (app, role) == SIGNED_IN or any(
            opens_accounts(g.app, g.role, role)
            if app == ACCOUNTS
            else g.app == app and role in SATISFIES[g.role]
            for g in identity.grants
        )
        if not allowed:
            where = "Email or Calendar" if app == ACCOUNTS else None
            await _refuse(scope, receive, send, 403, forbidden(app, role, where).detail, 4403)
            return
        owner = state.directory.owner(path)
        if owner is not None and owner.id in ADMIN_APPS and not browser_session(identity):
            await _refuse(scope, receive, send, 403, BROWSER_ONLY, 4403)
            return
        await self.app(scope, receive, send)
