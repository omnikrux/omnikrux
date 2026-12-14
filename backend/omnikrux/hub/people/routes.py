"""Signing in and out, first setup, and the hub's people, grants, service tokens and sign-in
settings. The gate (`gate.py`) has already decided who may reach each path; routes check what
the gate can't (a token's grants within its maker's, the setup code, the break-glass password)."""

import asyncio
import base64
import binascii
import logging
import re
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import timedelta
from html import escape
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

from omnikrux.audit.store import Action, AppAuditEntry, AuditUnavailable, no_audit_message
from omnikrux.hub import KNOWN_APPS
from omnikrux.hub.address import public_address, remember_origin
from omnikrux.hub.api import audited_change
from omnikrux.hub.apps import utcnow
from omnikrux.hub.compliance import security_event
from omnikrux.hub.people.credentials import (
    hash_password,
    new_totp_key,
    otpauth,
    password_matches,
    password_problem,
    setup_code_matches,
    totp_step,
)
from omnikrux.hub.people.gate import SESSION_COOKIE, SIGNIN_COOKIE, cookie_of
from omnikrux.hub.people.oidc import FLOW_SECONDS, OidcError, person_of
from omnikrux.hub.people.store import (
    MAX_TIMEOUTS,
    MAX_TOKEN_DAYS,
    STRICT_TOKEN_DAYS,
    People,
    identity_of_user,
)
from omnikrux.security.identity import (
    APP_TITLES,
    HUB_APP,
    ROLES,
    Grant,
    Identity,
    can,
    identity_of,
    require,
)

log = logging.getLogger(__name__)
router = APIRouter()

CALLBACK = "/api/hub/signin/callback"
USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
GRANT_APPS = (HUB_APP, *KNOWN_APPS)
PROVIDERS = {
    "entra": "Microsoft Entra ID",
    "google": "Google Workspace",
    "okta": "Okta",
    "keycloak": "Keycloak",
    "authentik": "Authentik",
    "oidc": "single sign-on",
}
FAILURES_KEPT = 15 * 60
MAX_FAILURES = 5  # per address (and user name, for break-glass) in 15 minutes
MAX_ADDRESS_FAILURES = 20  # break-glass per address over every user name it tries


def _people(request: Request) -> People:
    return request.app.state.people


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


class Failures:
    """Wrong passwords, codes and setup codes per address, to slow guessing."""

    def __init__(self) -> None:
        self._seen: dict[str, deque[float]] = {}
        self._reported: dict[str, float] = {}  # lockouts already recorded, by key
        # One password check at a time: each scrypt check takes 32 MB, and one at a time keeps
        # the try count exact under a burst. Break-glass is rare, so the wait never matters.
        self.one_at_a_time = asyncio.Lock()

    def _recent(self, key: str) -> deque[float]:
        seen = self._seen.get(key, deque())
        while seen and time.monotonic() - seen[0] > FAILURES_KEPT:
            seen.popleft()
        return seen

    def under(self, key: str, limit: int = MAX_FAILURES) -> bool:
        return len(self._recent(key)) < limit

    def check(self, key: str, limit: int = MAX_FAILURES) -> None:
        if not self.under(key, limit):
            raise _fail(
                429, "too_many_tries", "Too many wrong tries. Wait 15 minutes and try again."
            )

    def first_refusal(self, key: str) -> bool:
        """True once per lockout window: the refusal worth one audit record and one notice."""
        now = time.monotonic()
        self._reported = {k: t for k, t in self._reported.items() if now - t <= FAILURES_KEPT}
        if key in self._reported:
            return False
        self._reported[key] = now
        return True

    def add(self, *keys: str) -> None:
        now = time.monotonic()
        # Forget keys with no recent failure, so a new user name per try cannot grow this.
        for old in [
            k for k, seen in self._seen.items() if not seen or now - seen[-1] > FAILURES_KEPT
        ]:
            del self._seen[old]
        for key in keys:
            self._seen.setdefault(key, deque()).append(now)


def _address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _secure(request: Request) -> bool:
    """Secure cookies whenever the browser came over HTTPS: here, or at a proxy in front listed
    in OMNIKRUX_TRUSTED_PROXIES (its X-Forwarded-Proto has already set the scheme)."""
    return request.url.scheme == "https"


async def _lockout(
    request: Request, key: str, limit: int, method: str, username: str | None = None
) -> None:
    """Once the try limit is reached: one audit record and one notice per lockout window.
    Called right after a failure is counted, so a guesser who stops at the limit still shows."""
    failures: Failures = request.app.state.failures
    if failures.under(key, limit):
        return
    if failures.first_refusal(key):
        address = _address(request)
        who = f"{username} (break-glass)" if username else address
        await _event(
            request,
            who,
            "sign_in",
            username,
            "failed",
            "Locked out for 15 minutes after too many wrong tries.",
            {"method": method, "address": address, "lockout": True},
        )
        # One notice per window for all lockouts: many addresses can't bury the other warnings.
        if failures.first_refusal("notice"):
            await security_event(
                request.app.state,
                f"Sign-in locked for 15 minutes after too many wrong tries from {address}",
            )


async def _check_failures(
    request: Request, key: str, limit: int, method: str, username: str | None = None
) -> None:
    """429 past the try limit."""
    await _lockout(request, key, limit, method, username)
    request.app.state.failures.check(key, limit)


def _set_session(response: Response, request: Request, secret: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, secret, httponly=True, samesite="lax", secure=_secure(request), path="/"
    )


@asynccontextmanager
async def _recorded(request: Request, actor: str, action: Action, name: str):
    """An audited change made by someone not signed in yet: 503 before it when the log can't be
    written, failed when it raises."""
    audit = request.app.state.audit
    try:
        record = await audit.begin_app(
            AppAuditEntry(actor=actor, app="hub", action=action, kind="Sign-in", name=name)
        )
    except AuditUnavailable as exc:
        raise _fail(503, "audit_unavailable", no_audit_message(exc)) from None
    try:
        yield
    except Exception as exc:
        await audit.finish(record, "failed", f"Couldn't save it ({type(exc).__name__}).")
        raise
    await audit.finish(record, "succeeded")


async def _event(
    request: Request,
    actor: str,
    action: Action,
    name: str | None,
    outcome: Literal["succeeded", "failed"],
    message: str | None = None,
    details: dict | None = None,
) -> None:
    """One audit record for something that already happened (a sign-in, a refused one)."""
    audit = request.app.state.audit
    try:
        record = await audit.begin_app(
            AppAuditEntry(
                actor=actor,
                app="hub",
                action=action,
                kind="Sign-in",
                name=name,
                details=details,
            )
        )
    except AuditUnavailable as exc:
        raise _fail(503, "audit_unavailable", no_audit_message(exc)) from None
    await audit.finish(record, outcome, message)


def _sso_out(config: dict[str, Any] | None) -> dict[str, Any]:
    if not config:
        return {"configured": False, "provider": None, "label": None}
    provider = config.get("provider", "oidc")
    return {
        "configured": True,
        "provider": provider,
        "label": config.get("label") or PROVIDERS.get(provider, PROVIDERS["oidc"]),
    }


# Who am I


@router.get("/api/hub/me")
async def me(request: Request) -> dict[str, Any]:
    """Always 200: the sign-in screens read the setup state and the provider from here."""
    people = _people(request)
    identity = identity_of(request)
    admin = await people.break_glass() if identity and identity.method == "break_glass" else None
    return {
        "setup": "done" if await people.claimed() else "needed",
        "user": None
        if identity is None
        else {
            "id": identity.id,
            "kind": identity.kind,
            "name": identity.name,
            "email": identity.email,
            "method": identity.method,
            "actor": identity.actor,
            "totp": bool(admin and admin.totp_enc),
        },
        "grants": [] if identity is None else [g.out() for g in identity.grants],
        "sso": _sso_out(await people.sso()),
    }


# First setup


class SetupCheckIn(BaseModel):
    code: str = Field(max_length=40)


class SetupIn(SetupCheckIn):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)
    totp_key: str | None = Field(default=None, max_length=64)  # an authenticator is optional
    totp_code: str | None = Field(default=None, max_length=10)


async def _check_code(request: Request, code: str) -> None:
    state = request.app.state
    if await _people(request).claimed():
        raise _fail(409, "already_set_up", "OmniKrux is already set up. Sign in instead.")
    await _check_failures(request, _address(request), MAX_FAILURES, "setup_code")
    if not setup_code_matches(code, state.setup_code):
        state.failures.add(_address(request))
        await _lockout(request, _address(request), MAX_FAILURES, "setup_code")
        raise _fail(
            403,
            "bad_setup_code",
            "That setup code is wrong or was already used. "
            "Take the newest one from the container log.",
        )


@router.post("/api/hub/setup/check")
async def setup_check(body: SetupCheckIn, request: Request) -> dict[str, Any]:
    """The code is right: here is a new authenticator key for the administrator."""
    await _check_code(request, body.code)
    return _new_key()


def _valid_key(key: str) -> bool:
    try:
        return len(base64.b32decode(key.upper() + "=" * (-len(key) % 8))) >= 16
    except (binascii.Error, ValueError):
        return False


def _enrolment_step(key: str, code: str) -> int:
    """The step of the first code from a new authenticator, or 422."""
    if not _valid_key(key):
        raise _fail(422, "bad_totp_key", "Start again: the authenticator key is not valid.")
    step = totp_step(key, code)
    if step is None:
        raise _fail(
            422,
            "bad_totp_code",
            "That code doesn't match. Check the time on your phone and try the next code.",
        )
    return step


def _new_key() -> dict[str, str]:
    key = new_totp_key()
    return {"totp_key": key, "otpauth": otpauth(key, "break-glass")}


@router.post("/api/hub/setup")
async def setup(body: SetupIn, request: Request, response: Response) -> dict[str, Any]:
    """Create the break-glass administrator with the setup code, which is then used up."""
    state = request.app.state
    username = body.username.strip().lower()
    async with state.setup_lock:
        await _check_code(request, body.code)
        if not USERNAME.fullmatch(username):
            raise _fail(
                422,
                "bad_username",
                "Use up to 64 lowercase letters, digits, dots, dashes or underscores.",
            )
        if problem := password_problem(body.password, username):
            raise _fail(422, "weak_password", problem)
        step = 0
        if body.totp_key is not None or body.totp_code is not None:
            step = _enrolment_step(body.totp_key or "", body.totp_code or "")
        people = _people(request)
        password = await asyncio.to_thread(hash_password, body.password)
        async with _recorded(request, f"{username} (break-glass)", "setup_claim", username):
            user = await people.create_break_glass(username, password, body.totp_key, step)
        state.setup_code = None
    _set_session(response, request, await people.start_session(user.id, "break_glass"))
    log.warning("OmniKrux was set up; the setup code is used up.")
    return {"ok": True}


# The break-glass authenticator, enrolled later from Settings


class TotpIn(BaseModel):
    totp_key: str = Field(max_length=64)
    code: str = Field(max_length=10)


def _break_glass_caller(request: Request) -> Identity:
    who = require(request, HUB_APP, "viewer")
    if who.method != "break_glass":
        raise _fail(403, "forbidden", "Only the break-glass administrator has an authenticator.")
    return who


@router.post("/api/hub/me/totp/new")
async def new_totp(request: Request) -> dict[str, str]:
    _break_glass_caller(request)
    return _new_key()


@router.put("/api/hub/me/totp")
async def enrol_totp(body: TotpIn, request: Request) -> dict[str, bool]:
    who = _break_glass_caller(request)
    people = _people(request)
    user = await people.break_glass()
    if user is None or user.totp_enc is not None:
        raise _fail(409, "totp_enrolled", "An authenticator is already enrolled.")
    step = _enrolment_step(body.totp_key, body.code)
    async with _recorded(request, who.actor, "totp_enrol", user.subject):
        if not await people.set_totp(user.id, body.totp_key, step):
            raise _fail(409, "totp_enrolled", "An authenticator is already enrolled.")
    return {"ok": True}


# Signing in and out


class BreakGlassIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)
    code: str = Field(default="", max_length=10)  # none while no authenticator is enrolled
    totp_key: str | None = Field(default=None, max_length=64)  # enrolling one at sign-in


@router.post("/api/hub/signin/break-glass")
async def sign_in_break_glass(
    body: BreakGlassIn, request: Request, response: Response
) -> dict[str, Any]:
    state = request.app.state
    people = _people(request)
    if not await people.claimed():
        raise _fail(503, "setup_needed", "OmniKrux is not set up yet.")
    address = _address(request)
    username = body.username.strip().lower()
    key = f"{address}|{username}"
    user = await people.break_glass()
    known = user is not None and user.subject == username
    # Checked before the line forms, so one guesser cannot keep the real admin waiting, and
    # again inside the lock, so a parallel burst cannot pass it all at once.
    await _check_failures(request, address, MAX_ADDRESS_FAILURES, "break_glass")
    await _check_failures(request, key, MAX_FAILURES, "break_glass", username)
    async with state.failures.one_at_a_time:
        await _check_failures(request, address, MAX_ADDRESS_FAILURES, "break_glass")
        await _check_failures(request, key, MAX_FAILURES, "break_glass", username)
        ok = await asyncio.to_thread(
            password_matches, body.password, user.password_hash if known and user else None
        )
        enrolled = people.totp_key(user) if ok and user else None
        # Compliance mode on: an account without an authenticator enrols one before it signs in.
        enrolling = ok and user is not None and enrolled is None and await people.strict()
        step = None
        if not ok or user is None:
            failed = True
        elif enrolled is not None:
            step = totp_step(enrolled, body.code)
            failed = step is None or not await people.use_step(user.id, step)
        elif enrolling and body.totp_key is not None:
            step = totp_step(body.totp_key, body.code) if _valid_key(body.totp_key) else None
            failed = step is None
        else:
            failed = False  # the password is enough: off, or on and a key is offered next
        if failed:
            state.failures.add(key, address)
    if failed:
        await _event(
            request,
            f"{username} (break-glass)",
            "sign_in",
            username,
            "failed",
            "Wrong username, password or code.",
            {"method": "break_glass", "address": address},
        )
        await _lockout(request, address, MAX_ADDRESS_FAILURES, "break_glass")
        await _lockout(request, key, MAX_FAILURES, "break_glass", username)
        raise _fail(401, "bad_sign_in", "The username, password or code is wrong.")
    if enrolling and body.totp_key is None:
        return {"enrol": _new_key()}  # no session yet: the next try sends the key and a code
    if enrolling:
        async with _recorded(request, f"{username} (break-glass)", "totp_enrol", username):
            if not await people.set_totp(user.id, body.totp_key, step):
                raise _fail(409, "totp_enrolled", "An authenticator is already enrolled.")
    identity = identity_of_user(user, "break_glass", (), None)
    await _event(
        request,
        identity.actor,
        "sign_in",
        username,
        "succeeded",
        details={"method": "break_glass", "address": address},
    )
    await security_event(state, f"Break-glass sign-in by {username} from {address}")
    _set_session(response, request, await people.start_session(user.id, "break_glass"))
    return {"ok": True}


async def _redirect_uri(request: Request) -> str:
    return (await public_address(request.app.state, request)) + CALLBACK


def _test_page(title: str, lines: list[str]) -> HTMLResponse:
    """The answer of a test sign-in, in the tab it opened in. Provider text is escaped."""
    body = "".join(f"<p>{escape(line)}</p>" for line in lines)
    response = HTMLResponse(
        f'<!doctype html><meta charset="utf-8"><meta name="color-scheme" content="dark light">'
        f"<title>{escape(title)}</title><h1>{escape(title)}</h1>{body}"
        "<p>You can close this tab.</p>"
    )
    response.delete_cookie(SIGNIN_COOKIE, path="/api/hub/signin/")
    return response


@router.get("/api/hub/signin/sso")
async def sign_in_sso(request: Request, next: str | None = None, test: bool = False) -> Response:
    if test:  # open like all of sign-in, so the test checks its caller itself
        require(request, HUB_APP, "admin")
    remember_origin(request)
    people = _people(request)
    config = await people.sso()
    if config is None:
        return _back_to_sign_in("Single sign-on is not set up. Use break-glass sign-in.")
    try:
        url, state = await request.app.state.oidc.begin(
            config["issuer"], config["client_id"], await _redirect_uri(request), next, test=test
        )
    except OidcError as exc:
        return _back_to_sign_in(exc.message)
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(
        SIGNIN_COOKIE,
        state,
        max_age=FLOW_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_secure(request),
        path="/api/hub/signin/",
    )
    return response


def _back_to_sign_in(message: str) -> RedirectResponse:
    return RedirectResponse(f"/#/signin?error={quote(message)}", status_code=303)


@router.get(CALLBACK)
async def sign_in_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
) -> Response:
    people = _people(request)
    oidc = request.app.state.oidc
    try:
        flow = oidc.take(state or "", cookie_of(request.scope, SIGNIN_COOKIE))
    except OidcError as exc:
        # No flow of ours (a stale or forged link): nothing to audit.
        log.info("A single sign-on attempt failed: %s", exc.message)
        response = _back_to_sign_in(exc.message)
        response.delete_cookie(SIGNIN_COOKIE, path="/api/hub/signin/")
        return response
    try:
        if error or not code:
            raise OidcError(
                f"The sign-in provider refused: {(error_description or error or 'no code')[:200]}"
            )
        config = await people.sso()
        if config is None:
            raise OidcError("Single sign-on is not set up any more.")
        claims = await oidc.finish(
            config["issuer"],
            config["client_id"],
            await people.sso_secret(),
            code,
            await _redirect_uri(request),
            flow,
        )
        person = person_of(claims, config.get("allowed_domain"), config["provider"])
    except OidcError as exc:
        log.info("A single sign-on attempt failed: %s", exc.message)
        if flow.test:
            return _test_page("The test sign-in failed", [exc.message])
        # Recorded up to the try limit per address, so a script cannot flood the audit trail.
        flood_key = f"sso|{_address(request)}"
        if request.app.state.failures.under(flood_key):
            await _event(
                request, "single sign-on", "sign_in", None, "failed", exc.message, {"method": "sso"}
            )
        request.app.state.failures.add(flood_key)
        response = _back_to_sign_in(exc.message)
        response.delete_cookie(SIGNIN_COOKIE, path="/api/hub/signin/")
        return response
    if flow.test:
        return _test_page(
            "Single sign-on works",
            [
                f"Name: {person.name}",
                f"Email: {person.email or 'none sent'}",
                f"Groups: {', '.join(person.groups) or 'none sent'}",
                "Nothing changed: you are still signed in as before.",
            ],
        )
    user = await people.sso_user(
        config["issuer"],
        person.subject,
        person.email,
        person.name,
        person.groups,
        person.directory_id,
    )
    identity = identity_of_user(user, "sso", (), None)
    await _event(
        request, identity.actor, "sign_in", identity.name, "succeeded", None, {"method": "sso"}
    )
    response = RedirectResponse("/" + flow.next, status_code=303)
    response.delete_cookie(SIGNIN_COOKIE, path="/api/hub/signin/")
    _set_session(response, request, await people.start_session(user.id, "sso"))
    return response


@router.post("/api/hub/signout", status_code=204)
async def sign_out(request: Request) -> Response:
    identity = identity_of(request)
    if identity is not None and identity.credential and identity.credential[0] == "session":
        await _people(request).end_session(identity.credential[1])
        request.app.state.streams.check_soon()
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE, path="/")
    return response


# Single sign-on and session settings (Admin on OmniKrux to change, by the gate)


class SsoIn(BaseModel):
    provider: Literal["entra", "google", "okta", "keycloak", "authentik", "oidc"]
    issuer: str = Field(min_length=8, max_length=300)
    client_id: str = Field(min_length=1, max_length=300)
    client_secret: str | None = Field(default=None, max_length=1000)
    allowed_domain: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=60)


@router.get("/api/hub/sso")
async def get_sso(request: Request) -> dict[str, Any]:
    config = await _people(request).sso()
    return {
        **_sso_out(config),
        "settings": config,
        "redirect_uri": await _redirect_uri(request),
    }


@router.put("/api/hub/sso")
async def put_sso(body: SsoIn | None, request: Request) -> dict[str, Any]:
    """Saves the provider after its discovery document answers; an empty body turns it off."""
    people = _people(request)
    config = None
    if body is not None:
        issuer = body.issuer.strip()  # exactly as the provider names itself in its tokens
        if not issuer.startswith("https://"):
            raise _fail(422, "bad_issuer", "The issuer must start with https://.")
        try:
            await request.app.state.oidc.meta(issuer)
        except OidcError as exc:
            raise _fail(422, "issuer_unreachable", exc.message) from None
        old = await people.sso()
        moved = old and (old["provider"], old["issuer"]) != (body.provider, issuer)
        if moved and not body.client_secret and await people.sso_secret():
            # The old secret belongs to the old provider: never send it to the new one.
            raise _fail(422, "secret_needed", "Give the client secret for the new issuer.")
        config = {
            "provider": body.provider,
            "issuer": issuer,
            "client_id": body.client_id.strip(),
            "allowed_domain": (body.allowed_domain or "").strip().lower() or None,
            "label": (body.label or "").strip() or None,
        }
    async with audited_change(
        request, "sso_change", "Setting", "Single sign-on", config and {**config}
    ):
        await people.save_sso(config, body.client_secret if body else None)
    return await get_sso(request)


class SessionSettingsIn(BaseModel):
    idle_minutes: int = Field(ge=5, le=MAX_TIMEOUTS["idle_minutes"])
    absolute_hours: int = Field(ge=1, le=MAX_TIMEOUTS["absolute_hours"])


@router.get("/api/hub/session-settings")
async def get_session_settings(request: Request) -> dict[str, int]:
    people = _people(request)
    top = await people.max_timeouts()
    return await people.timeouts() | {
        "max_idle_minutes": top["idle_minutes"],
        "max_absolute_hours": top["absolute_hours"],
    }


@router.put("/api/hub/session-settings")
async def put_session_settings(body: SessionSettingsIn, request: Request) -> dict[str, int]:
    top = await _people(request).max_timeouts()
    if body.idle_minutes > top["idle_minutes"] or body.absolute_hours > top["absolute_hours"]:
        raise _fail(
            422,
            "over_the_ceiling",
            f"Compliance mode is on: at most {top['idle_minutes']} idle minutes and "
            f"{top['absolute_hours']} hours a session.",
        )
    async with audited_change(
        request, "session_settings_change", "Setting", "Sessions", body.model_dump()
    ):
        return await _people(request).save_timeouts(body.idle_minutes, body.absolute_hours)


# People and grants


class GrantIn(BaseModel):
    role: Literal["admin", "operator", "viewer", "auditor", "member"]
    app: str = Field(max_length=40)
    cluster: str | None = Field(default=None, max_length=200)
    namespace: str | None = Field(default=None, max_length=253)
    environment: str | None = Field(default=None, max_length=200)

    def checked(self) -> Grant:
        if self.app not in GRANT_APPS:
            raise _fail(422, "bad_app", f"Grants are for {', '.join(GRANT_APPS)}.")
        if (self.cluster or self.namespace) and self.app != "kubernetes":
            raise _fail(422, "bad_scope", "Only Kubernetes grants take a cluster or namespace.")
        if self.namespace and not self.cluster:
            raise _fail(422, "bad_scope", "A namespace needs its cluster.")
        if self.environment and self.app != "infra":
            raise _fail(422, "bad_scope", "Only Cloud grants take an environment.")
        if self.role == "member" and self.app != "compliance":
            raise _fail(422, "bad_role", "Member is a Compliance role.")
        assert self.role in ROLES
        return Grant(self.role, self.app, self.cluster, self.namespace, self.environment)


class SubjectGrantIn(GrantIn):
    subject_kind: Literal["user", "group"]
    subject: str = Field(min_length=1, max_length=300)


@router.get("/api/hub/people")
async def list_people(request: Request) -> dict[str, Any]:
    people = _people(request)
    return {"users": await people.users(), "grants": await people.grants()}


@router.delete("/api/hub/people/{user_id}/sessions", status_code=204)
async def end_sessions(user_id: str, request: Request) -> Response:
    people = _people(request)
    who = next((u["name"] for u in await people.users() if u["id"] == user_id), None)
    if who is None:
        raise _fail(404, "not_found", "That person doesn't exist.")
    async with audited_change(request, "sessions_end", "Person", who, {"user": user_id}):
        await people.end_sessions(user_id)
    request.app.state.streams.check_soon()  # their open streams close too
    return Response(status_code=204)


@router.get("/api/hub/grants")
async def list_grants(request: Request) -> list[dict[str, Any]]:
    return await _people(request).grants()


@router.post("/api/hub/grants", status_code=201)
async def add_grant(body: SubjectGrantIn, request: Request) -> dict[str, Any]:
    grant = body.checked()
    if grant.cluster and grant.cluster not in {
        c.id for c in await request.app.state.registry.list()
    }:
        raise _fail(
            400, "unknown_cluster", "That cluster is not known to OmniKrux. Pick one from the list."
        )
    async with audited_change(
        request,
        "grant_add",
        "Grant",
        await _grant_name(request, grant.role, grant.app, body.subject),
        {"subject_kind": body.subject_kind, "subject": body.subject} | grant.out(),
    ):
        out = await _people(request).add_grant(body.subject_kind, body.subject, grant)
    request.app.state.streams.check_soon()
    return out


async def _grant_name(request: Request, role: str, app: str, subject: str) -> str:
    """How the audit names a grant: the role, the app and the person (or group)."""
    who = next((u["name"] for u in await _people(request).users() if u["id"] == subject), subject)
    return f"{role.title()} on {APP_TITLES.get(app, app)} for {who}"


@router.delete("/api/hub/grants/{grant_id}", status_code=204)
async def remove_grant(grant_id: str, request: Request) -> Response:
    people = _people(request)
    grant = next((g for g in await people.grants() if g["id"] == grant_id), None)
    if grant is None:
        raise _fail(404, "not_found", "That grant doesn't exist.")
    name = await _grant_name(request, grant["role"], grant["app"], grant["subject"])
    async with audited_change(request, "grant_remove", "Grant", name, grant):
        removed = await people.remove_grant(grant_id)
        if removed is None:
            raise _fail(404, "not_found", "That grant doesn't exist.")
    request.app.state.streams.check_soon()
    return Response(status_code=204)


# Service tokens


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    expires_in_days: int = Field(ge=1, le=MAX_TOKEN_DAYS)
    grants: list[GrantIn] = Field(min_length=1, max_length=50)


def _within(maker: Identity, grant: Grant) -> bool:
    return can(
        maker,
        grant.app,
        grant.role,
        cluster=grant.cluster,
        namespace=grant.namespace,
        environment=grant.environment,
    )


@router.get("/api/hub/tokens")
async def list_tokens(request: Request) -> list[dict[str, Any]]:
    return await _people(request).tokens()


@router.post("/api/hub/tokens", status_code=201)
async def create_token(body: TokenIn, request: Request) -> dict[str, Any]:
    """The token is in this answer only; it is never shown again."""
    maker = require(request, HUB_APP, "admin")
    if maker.kind == "token":
        raise _fail(403, "forbidden", "A service token can't make other tokens.")
    grants = [g.checked() for g in body.grants]
    if beyond := [g for g in grants if not _within(maker, g)]:
        first = beyond[0]
        raise _fail(
            403,
            "beyond_your_grants",
            f"A token can't have more than you: you don't hold {first.role.title()} on "
            f"{first.cluster or first.environment or APP_TITLES.get(first.app, first.app)}.",
        )
    people = _people(request)
    async with people.switching:  # turning on caps tokens: none made meanwhile may escape it
        strict = await people.strict()
        if strict and body.expires_in_days > STRICT_TOKEN_DAYS:
            raise _fail(
                422,
                "token_too_long",
                f"Compliance mode is on: a token lasts at most {STRICT_TOKEN_DAYS} days.",
            )
        expires = utcnow() + timedelta(days=body.expires_in_days)
        async with audited_change(
            request,
            "token_create",
            "Token",
            body.name,
            {"expires_at": expires.isoformat(), "grants": [g.out() for g in grants]},
        ):
            secret, out = await people.create_token(body.name, maker, expires, grants)
    if strict and any(g.role == "admin" for g in grants):
        await security_event(
            request.app.state, f"Token {body.name} was made with Admin", bell_when_off=False
        )
    return out | {"token": secret}


@router.delete("/api/hub/tokens/{token_id}", status_code=204)
async def revoke_token(token_id: str, request: Request) -> Response:
    people = _people(request)
    token = next((t for t in await people.tokens() if t["id"] == token_id), None)
    if token is None or token["revoked_at"]:
        raise _fail(404, "not_found", "No such token, or it was already revoked.")
    async with audited_change(request, "token_revoke", "Token", token["name"], {"token": token_id}):
        if await people.revoke_token(token_id) is None:
            raise _fail(404, "not_found", "No such token, or it was already revoked.")
    request.app.state.streams.check_soon()
    return Response(status_code=204)
