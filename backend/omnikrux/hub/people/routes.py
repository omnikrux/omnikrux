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
from dataclasses import replace
from datetime import datetime, timedelta
from html import escape
from typing import Any, Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from omnikrux.audit.store import Action, AppAuditEntry, AuditUnavailable, no_audit_message
from omnikrux.hub import ADMIN_APPS, KNOWN_APPS
from omnikrux.hub.accounts.routes import FORGET_SECONDS, _takers
from omnikrux.hub.address import public_address, remember_origin
from omnikrux.hub.api import audited_change
from omnikrux.hub.apps import utcnow
from omnikrux.hub.compliance import security_event
from omnikrux.hub.models import UserRecord
from omnikrux.hub.people.credentials import (
    hash_password,
    new_totp_key,
    otpauth,
    password_matches,
    password_problem,
    setup_code_matches,
    totp_step,
)
from omnikrux.hub.people.gate import READ_APPS, SESSION_COOKIE, SIGNIN_COOKIE, cookie_of
from omnikrux.hub.people.oidc import FLOW_SECONDS, OidcError, person_of
from omnikrux.hub.people.store import (
    LOCAL_ISSUER,
    MAX_TIMEOUTS,
    MAX_TOKEN_DAYS,
    STRICT_TOKEN_DAYS,
    People,
    Person,
    actor_of_user,
    aware,
    identity_of_user,
)
from omnikrux.security.identity import (
    APP_TITLES,
    HUB_APP,
    ROLES,
    SATISFIES,
    Grant,
    Identity,
    can,
    identity_of,
    require,
    signed_out,
)
from omnikrux.stamp import check, guard, stamp
from omnikrux.team import shown

log = logging.getLogger(__name__)
router = APIRouter()

CALLBACK = "/api/hub/signin/callback"
USERNAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
GRANT_APPS = (HUB_APP, *(a for a in KNOWN_APPS if a not in ADMIN_APPS))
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
EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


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
        who = _password_actor(username) if username else address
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


def _password_actor(username: str) -> str:
    """Who a password sign-in claims to be: an invited person's email or the break-glass name."""
    return f"{username} (password)" if "@" in username else f"{username} (break-glass)"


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
    user = await people.user(identity.id) if identity and identity.kind == "user" else None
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
            "totp": bool(user and user.totp_enc),
            "password": user is not None and user.issuer == LOCAL_ISSUER,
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


def _new_key(account: str = "break-glass") -> dict[str, str]:
    key = new_totp_key()
    return {"totp_key": key, "otpauth": otpauth(key, account)}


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


# Their own password, authenticator and sessions (break-glass and invited people)


class TotpIn(BaseModel):
    totp_key: str = Field(max_length=64)
    code: str = Field(max_length=10)
    password: str = Field(default="", max_length=200)  # needed to replace an authenticator


class PasswordIn(BaseModel):
    current: str = Field(max_length=200)
    password: str = Field(max_length=200)


def _session_caller(request: Request) -> tuple[Identity, str]:
    """A person in their own browser session (never a token), and that session's key."""
    who = identity_of(request)
    if who is None or who.kind != "user" or not who.credential or who.credential[0] != "session":
        raise _fail(403, "forbidden", "Only a person signed in here can change this.")
    return who, who.credential[1]


async def _password_caller(request: Request) -> tuple[Identity, str, UserRecord]:
    who, key = _session_caller(request)
    user = await _people(request).user(who.id)
    if user is None or user.issuer != LOCAL_ISSUER:
        raise _fail(
            403,
            "sso_account",
            "You sign in with single sign-on: change your password and authenticator there.",
        )
    return who, key, user


def _login_name(user: UserRecord) -> str:
    """What may not appear in their password: the username, or the part of the email before @."""
    return user.subject.split("@", 1)[0]


async def _check_password(
    request: Request, user: UserRecord, password: str, *, action: Action = "password_change"
) -> None:
    """Their current password again, with the sign-in try limit, or 401."""
    state = request.app.state
    key = f"pw|{user.id}"
    await _check_failures(request, key, MAX_FAILURES, "password")
    async with state.failures.one_at_a_time:
        await _check_failures(request, key, MAX_FAILURES, "password")
        ok = await asyncio.to_thread(password_matches, password, user.password_hash)
        if not ok:
            state.failures.add(key)
    if not ok:
        await _event(
            request,
            actor_of_user(user),
            action,
            user.subject,
            "failed",
            "Wrong current password.",
        )
        await _lockout(request, key, MAX_FAILURES, "password")
        raise _fail(401, "bad_password", "Your current password is wrong.")


async def check_code(request: Request, user: UserRecord, code: str, action: Action) -> None:
    """Their authenticator's code, when one is enrolled, counted with the password's tries."""
    people = _people(request)
    enrolled = people.totp_key(user)
    if enrolled is None:
        return
    step = totp_step(enrolled, code)
    if step is None or not await people.use_step(user.id, step):
        key = f"pw|{user.id}"
        request.app.state.failures.add(key)
        await _event(request, actor_of_user(user), action, user.subject, "failed", "Wrong code.")
        await _lockout(request, key, MAX_FAILURES, "password")
        raise _fail(401, "bad_code", "The code from your authenticator is wrong.")


@router.post("/api/hub/me/totp/new")
async def new_totp(request: Request) -> dict[str, str]:
    _, _, user = await _password_caller(request)
    return _new_key(user.subject if user.kind == "local" else "break-glass")


@router.put("/api/hub/me/totp")
async def enrol_totp(body: TotpIn, request: Request) -> dict[str, bool]:
    """A first authenticator for the break-glass administrator, or a new one for anyone with a
    password, which takes the password again."""
    who, key, user = await _password_caller(request)
    people = _people(request)
    if user.totp_enc is None:
        step = _enrolment_step(body.totp_key, body.code)
        async with _recorded(request, who.actor, "totp_enrol", user.subject):
            if not await people.set_totp(user.id, body.totp_key, step):
                raise _fail(409, "totp_enrolled", "An authenticator is already enrolled.")
        return {"ok": True}
    await _check_password(request, user, body.password)
    step = _enrolment_step(body.totp_key, body.code)
    async with audited_change(request, "totp_replace", "Person", who.name, {"user": user.id}):
        await people.replace_totp(user.id, body.totp_key, step, key)
    request.app.state.streams.check_soon()
    return {"ok": True}


@router.put("/api/hub/me/password")
async def change_password(body: PasswordIn, request: Request) -> dict[str, bool]:
    """A new password after the current one; every other session of theirs ends."""
    who, key, user = await _password_caller(request)
    await _check_password(request, user, body.current)
    if problem := password_problem(body.password, _login_name(user)):
        raise _fail(422, "weak_password", problem)
    if body.password == body.current:
        raise _fail(422, "same_password", "Pick a password you haven't used here.")
    password = await asyncio.to_thread(hash_password, body.password)
    async with audited_change(request, "password_change", "Person", who.name, {"user": user.id}):
        await _people(request).set_password(user.id, password, key)
    request.app.state.streams.check_soon()
    return {"ok": True}


@router.get("/api/hub/me/sessions")
async def my_sessions(request: Request) -> list[dict[str, Any]]:
    """Where they are signed in; never the session keys themselves."""
    who, key = _session_caller(request)
    return [
        {
            "method": s.method,
            "created_at": aware(s.created_at).isoformat(),
            "last_seen_at": aware(s.last_seen_at).isoformat(),
            "current": s.id == key,
        }
        for s in await _people(request).sessions_of(who.id)
    ]


@router.delete("/api/hub/me/sessions", status_code=204)
async def end_my_other_sessions(request: Request) -> Response:
    who, key = _session_caller(request)
    async with audited_change(
        request, "sessions_end", "Person", who.name, {"user": who.id, "others": True}
    ):
        await _people(request).end_other_sessions(who.id, key)
    request.app.state.streams.check_soon()
    return Response(status_code=204)


# Signing in and out


class BreakGlassIn(BaseModel):
    username: str = Field(max_length=254)  # an invited person's email, or the break-glass name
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
    user = await people.password_user(username)
    known = user is not None
    glass = user is None or user.kind == "break_glass"
    method = "break_glass" if glass else "password"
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
        # Compliance mode on: break-glass without an authenticator enrols one before it signs in.
        enrolling = ok and glass and user is not None and enrolled is None and await people.strict()
        step = None
        if not ok or user is None:
            failed = True
        elif enrolled is not None:
            step = totp_step(enrolled, body.code)
            failed = step is None or not await people.use_step(user.id, step)
        elif not glass:
            failed = True  # an invited person without an authenticator: reset, no access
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
            _password_actor(username),
            "sign_in",
            username,
            "failed",
            "Wrong username, password or code.",
            {"method": method, "address": address},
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
    identity = identity_of_user(user, method, (), None)
    await _event(
        request,
        identity.actor,
        "sign_in",
        username,
        "succeeded",
        details={"method": method, "address": address},
    )
    if glass:
        await security_event(state, f"Break-glass sign-in by {username} from {address}")
    _set_session(response, request, await people.start_session(user.id, method))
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
    """Separate values: send only what was changed, the rest stays as saved. `version` is sent
    with the connection fields (provider, issuer, client ID, secret): they only work together."""

    provider: Literal["entra", "google", "okta", "keycloak", "authentik", "oidc"] | None = None
    issuer: str | None = Field(default=None, min_length=8, max_length=300)
    client_id: str | None = Field(default=None, min_length=1, max_length=300)
    client_secret: str | None = Field(default=None, max_length=1000)
    allowed_domain: str | None = Field(default=None, max_length=200)
    label: str | None = Field(default=None, max_length=60)
    version: str | None = None


def _sso_version(config: dict[str, Any] | None) -> str:
    """The saved provider without its secret (the secret never goes into a stamp)."""
    return stamp(config or {})


@router.get("/api/hub/sso")
async def get_sso(request: Request) -> dict[str, Any]:
    config = await _people(request).sso()
    return {
        **_sso_out(config),
        "settings": config,
        "redirect_uri": await _redirect_uri(request),
        "version": _sso_version(config),
    }


@router.put("/api/hub/sso")
async def put_sso(body: SsoIn | None, request: Request) -> dict[str, Any]:
    """Saves the provider after its discovery document answers; an empty body turns it off.
    Everything is checked on the merged result before anything is written."""
    people = _people(request)
    async with guard("sso"):
        config = None
        old = await people.sso()
        if body is not None:
            check(body.version, _sso_version(old))
            sent = body.model_dump(exclude_none=True, exclude={"version", "client_secret"})
            merged = {**(old or {}), **sent}
            missing = [k for k in ("provider", "issuer", "client_id") if not merged.get(k)]
            if missing:
                raise _fail(422, "incomplete", "Give the provider, the issuer and the client ID.")
            issuer = merged["issuer"].strip()  # exactly as the provider names itself in its tokens
            if not issuer.startswith("https://"):
                raise _fail(422, "bad_issuer", "The issuer must start with https://.")
            if old is None or issuer != old["issuer"]:
                try:
                    await request.app.state.oidc.meta(issuer)
                except OidcError as exc:
                    raise _fail(422, "issuer_unreachable", exc.message) from None
            if old is None and not body.client_secret:
                raise _fail(422, "secret_needed", "Give the client secret.")
            moved = old and (old["provider"], old["issuer"]) != (merged["provider"], issuer)
            if moved and not body.client_secret and await people.sso_secret():
                # The old secret belongs to the old provider: never send it to the new one.
                raise _fail(422, "secret_needed", "Give the client secret for the new issuer.")
            config = {
                "provider": merged["provider"],
                "issuer": issuer,
                "client_id": merged["client_id"].strip(),
                "allowed_domain": (merged.get("allowed_domain") or "").strip().lower() or None,
                "label": (merged.get("label") or "").strip() or None,
            }
        async with audited_change(
            request, "sso_change", "Setting", "Single sign-on", config and {**config}
        ):
            await people.save_sso(config, body.client_secret if body else None)
        return await get_sso(request)  # inside the guard: the answer is what this save wrote


class SessionSettingsIn(BaseModel):
    # Separate values: send only what was changed, the rest stays as saved.
    idle_minutes: int | None = Field(default=None, ge=5, le=MAX_TIMEOUTS["idle_minutes"])
    absolute_hours: int | None = Field(default=None, ge=1, le=MAX_TIMEOUTS["absolute_hours"])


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
    people = _people(request)
    async with guard("session_settings"):
        sent = body.model_dump(exclude_none=True)
        top = await people.max_timeouts()
        if any(value > top[field] for field, value in sent.items()):
            raise _fail(
                422,
                "over_the_ceiling",
                f"Compliance mode is on: at most {top['idle_minutes']} idle minutes and "
                f"{top['absolute_hours']} hours a session.",
            )
        async with audited_change(
            request,
            "session_settings_change",
            "Setting",
            "Sessions",
            sent,
        ):
            # Over the saved values, not the capped ones: a limit nobody sent stays as it was chosen.
            merged = await people.saved_timeouts() | sent
            await people.save_timeouts(merged["idle_minutes"], merged["absolute_hours"])
            return await people.timeouts()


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


async def _known_cluster(request: Request, grant: Grant) -> None:
    if grant.cluster and grant.cluster not in {
        c.id for c in await request.app.state.registry.list()
    }:
        raise _fail(
            400, "unknown_cluster", "That cluster is not known to OmniKrux. Pick one from the list."
        )


@router.get("/api/hub/people")
async def list_people(request: Request) -> dict[str, Any]:
    """Everyone not removed; only an administrator sees their emails."""
    people = _people(request)
    admin = can(identity_of(request), HUB_APP, "admin")
    users = [
        u if admin else u | {"email": None} for u in await people.users() if u["kind"] != "removed"
    ]
    return {"users": users, "grants": await people.grants()}


@router.get("/api/hub/team")
async def team(request: Request) -> dict[str, Any]:
    """Who a task or a finding can be given to: id and name of everyone not removed, for any
    signed-in person. A name that is an address shows as the part before the "@"."""
    return {"people": [
        {"id": u["id"], "name": shown(u["name"], u["email"])}
        for u in await _people(request).users() if u["kind"] != "removed"
    ]}  # fmt: skip


def _admins(users: list[dict[str, Any]], grants: list[dict[str, Any]]) -> set[str]:
    """Who signs in as Admin on OmniKrux, through their own grant or a group's."""
    held = [g for g in grants if g["app"] == HUB_APP and g["role"] == "admin"]
    return {
        u["id"]
        for u in users
        if u["kind"] not in ("removed", "break_glass")
        and any(
            (g["subject_kind"] == "user" and g["subject"] == u["id"])
            or (g["subject_kind"] == "group" and g["subject"] in u["groups"])
            for g in held
        )
    }


@router.delete("/api/hub/people/{user_id}", status_code=204)
async def remove_person(user_id: str, request: Request) -> Response:
    """Takes a person out of OmniKrux: they can't sign in, and their sessions, tokens, invites
    (theirs and the ones they made), grants, sign-in secrets and personal accounts go, and other
    accounts stop being shared with them. An account they shared goes to someone who can already
    use it and open Accounts (the remover first), so nobody gains a mailbox they couldn't open;
    with nobody like that, it goes too. The audit history keeps their name."""
    people = _people(request)
    async with people.switching:  # two administrators can't remove each other at once
        users = await people.users()
        user = next((u for u in users if u["id"] == user_id and u["kind"] != "removed"), None)
        if user is None:
            raise _fail(404, "not_found", "That person doesn't exist.")
        if user["kind"] == "break_glass":
            raise _fail(409, "break_glass", "The break-glass administrator can't be removed.")
        who = identity_of(request)
        if who is not None and who.person == user_id:  # also through their own token
            raise _fail(409, "own_account", "Ask another administrator to remove you.")
        admins = _admins(users, await people.grants())
        if admins == {user_id}:
            raise _fail(
                409, "last_admin", "They are the last administrator. Make someone else Admin first."
            )
        accounts = request.app.state.accounts
        remover = await people.person_of(who)
        takers, _ = await _takers(accounts)
        hours = (await people.timeouts())["absolute_hours"]

        def groups(u: dict) -> frozenset[str]:
            """Stored SSO groups count only while fresh, as for a token's maker: someone who left
            a group but hasn't signed in since must not inherit that group's mailbox."""
            seen = u["last_seen_at"] and datetime.fromisoformat(u["last_seen_at"])
            return (
                frozenset(u["groups"])
                if seen and utcnow() - seen <= timedelta(hours=hours)
                else frozenset()
            )

        heirs = [
            (Person(u["id"], groups(u), u["kind"] == "break_glass"), u["name"])
            for u in takers
            if u["id"] != user_id
        ]
        heirs.sort(key=lambda h: remover is None or h[0].id != remover.id)  # the remover first
        everyone = await accounts.store.list()
        personal, handed = [], []
        for account in (a for a in everyone if a.owner_id == user_id):
            heir = next((h for h in heirs if account.usable_by(h[0])), None)
            if heir is None:
                personal.append(account)
            else:
                handed.append((account, heir))
        me = {"kind": "user", "id": user_id}
        unshare = [
            a
            for a in everyone
            if a.owner_id != user_id and (me in a.shared_with or me in a.busy_with)
        ]
        details = {
            "user": user_id,
            "accounts": [a.address for a in personal],
            "handed_over": [
                {"account": a.address, "to": name, "to_id": heir.id} for a, (heir, name) in handed
            ],
        }
        gone: list[str] = []
        try:
            async with audited_change(request, "person_remove", "Person", user["name"], details):
                # Accounts first: a failure leaves the person in place, so a retry finishes it.
                for account in personal:
                    await accounts.store.remove(account.id)
                    accounts.drop(account.id)
                    gone.append(account.id)
                for account, (heir, _) in handed:
                    await accounts.store.set_people(account.id, heir.id, owner_id=heir.owner_key)
                for account in unshare:
                    fresh = await accounts.store.get(account.id)  # a share changed meanwhile stays
                    if fresh is not None:
                        await accounts.store.set_people(
                            account.id,
                            shared_with=[s for s in fresh.shared_with if s != me],
                            busy_with=[s for s in fresh.busy_with if s != me],
                        )
                await people.remove_person(user_id)
        finally:  # a retry no longer sees the accounts already removed, so forget them now
            await _forget_accounts(accounts.directory, gone)
    request.app.state.streams.check_soon()  # their open streams close too
    return Response(status_code=204)


async def _forget_accounts(directory, account_ids: list[str]) -> None:
    """Tells each app to drop what it kept of these accounts; best effort, like account removal.
    shortcut: the provider is not asked to revoke the token (Remove account in Accounts does);
    add that if a removed person's Google or Nextcloud grant must end at the provider too."""
    apps = [app for app in directory.reachable() if app.needs]

    async def forget(app, account_id: str) -> None:
        try:
            await directory.call(
                app, "POST", f"/internal/accounts/{account_id}/forget", timeout=FORGET_SECONDS
            )
        except Exception as exc:  # noqa: BLE001 (best effort, logged)
            log.info("%s didn't forget an account (%s)", app.title, type(exc).__name__)

    await asyncio.gather(*(forget(app, a) for app in apps for a in account_ids))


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
    await _known_cluster(request, grant)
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


class MyTokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    expires_in_days: int = Field(ge=1, le=MAX_TOKEN_DAYS)
    # Given: a read token on these apps (X230); empty: an agent token for the Assistant.
    apps: list[Literal[READ_APPS]] = Field(default=[], max_length=len(READ_APPS))


def _within(maker: Identity, grant: Grant) -> bool:
    return can(
        maker,
        grant.app,
        grant.role,
        cluster=grant.cluster,
        namespace=grant.namespace,
        environment=grant.environment,
    )


MY_TOKEN_LIMIT = 10


async def _issue(
    request: Request,
    maker: Identity,
    name: str,
    days: int,
    grants: list[Grant],
    *,
    limit: int = 0,
    read_only: bool = False,
) -> dict[str, Any]:
    """Makes and audits a token (`limit` caps the maker's own live ones, agent and read tokens
    together); the answer holds the secret once."""
    people = _people(request)
    async with people.switching:  # turning on caps tokens: none made meanwhile may escape it
        strict = await people.strict()
        if strict and days > STRICT_TOKEN_DAYS:
            raise _fail(
                422,
                "token_too_long",
                f"Compliance mode is on: a token lasts at most {STRICT_TOKEN_DAYS} days.",
            )
        if limit and len(await _my_tokens(people, maker)) >= limit:
            raise _fail(
                409,
                "too_many_tokens",
                f"You have {limit} tokens and connected agents. Remove one first.",
            )
        expires = utcnow() + timedelta(days=days)
        async with audited_change(
            request,
            "token_create",
            "Token",
            name,
            {
                "expires_at": expires.isoformat(),
                "grants": [g.out() for g in grants],
                "read_only": read_only,
            },
        ):
            secret, out = await people.create_token(
                name, maker, expires, grants, read_only=read_only
            )
    if strict and any(g.role == "admin" for g in grants):
        await security_event(
            request.app.state, f"Token {name} was made with Admin", bell_when_off=False
        )
    return out | {"token": secret}


async def _revoke(request: Request, token: dict[str, Any] | None) -> Response:
    if token is None or token["revoked_at"]:
        raise _fail(404, "not_found", "No such token, or it was already revoked.")
    async with audited_change(
        request, "token_revoke", "Token", token["name"], {"token": token["id"]}
    ):
        if await _people(request).revoke_token(token["id"]) is None:
            raise _fail(404, "not_found", "No such token, or it was already revoked.")
    request.app.state.streams.check_soon()
    return Response(status_code=204)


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
    return await _issue(request, maker, body.name, body.expires_in_days, grants)


@router.delete("/api/hub/tokens/{token_id}", status_code=204)
async def revoke_token(token_id: str, request: Request) -> Response:
    token = next((t for t in await _people(request).tokens() if t["id"] == token_id), None)
    return await _revoke(request, token)


# A person's own agent tokens (Assistant, MCP): never more than they hold there


def _person(request: Request) -> Identity:
    """The caller when a signed-in person: a service token never makes tokens."""
    who = identity_of(request)
    if who is None:
        raise signed_out()
    if who.kind == "token":
        raise _fail(403, "forbidden", "A service token can't make other tokens.")
    return who


async def _my_tokens(people: People, who: Identity) -> list[dict[str, Any]]:
    """Their own live agent tokens and read tokens (an administrator's service tokens are not)."""
    now = utcnow()
    return [
        t
        for t in await people.tokens(who.id)
        if t["grants"]
        and (t["read_only"] or all(g["app"] == "assistant" for g in t["grants"]))
        and not t["revoked_at"]
        and datetime.fromisoformat(t["expires_at"]) > now
    ]


@router.get("/api/hub/my-tokens")
async def list_my_tokens(request: Request) -> list[dict[str, Any]]:
    return await _my_tokens(_people(request), _person(request))


@router.post("/api/hub/my-tokens", status_code=201)
async def create_my_token(body: MyTokenIn, request: Request) -> dict[str, Any]:
    maker = _person(request)
    if body.apps:
        return await _issue_read(request, maker, body)
    if not can(maker, "assistant", "viewer"):
        raise _fail(
            403, "no_assistant", "You need access to the OmniKrux assistant to connect an agent."
        )
    role = "operator" if can(maker, "assistant", "operator") else "viewer"
    return await _issue(
        request, maker, body.name, body.expires_in_days, [Grant(role, "assistant")],
        limit=MY_TOKEN_LIMIT,
    )  # fmt: skip


async def _issue_read(request: Request, maker: Identity, body: MyTokenIn) -> dict[str, Any]:
    """A read token: Viewer on each app picked, inside the maker's own limits (clusters,
    environments); the gate holds it to reads, and each use cuts it to what the maker holds."""
    grants = list(
        dict.fromkeys(
            replace(g, role="viewer")
            for g in maker.grants
            if g.app in body.apps and "viewer" in SATISFIES[g.role]
        )
    )
    if missing := [a for a in body.apps if not any(g.app == a for g in grants)]:
        raise _fail(
            403,
            "beyond_your_grants",
            f"You can't read {APP_TITLES.get(missing[0], missing[0])}, so a token can't either.",
        )
    return await _issue(
        request, maker, body.name, body.expires_in_days, grants,
        limit=MY_TOKEN_LIMIT, read_only=True,
    )  # fmt: skip


@router.delete("/api/hub/my-tokens/{token_id}", status_code=204)
async def revoke_my_token(token_id: str, request: Request) -> Response:
    mine = await _my_tokens(_people(request), _person(request))
    return await _revoke(request, next((t for t in mine if t["id"] == token_id), None))


class AsksIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    apply: bool
    delete: bool


@router.put("/api/hub/my-tokens/{token_id}/asks")
async def set_my_token_asks(token_id: str, body: AsksIn, request: Request) -> dict[str, Any]:
    """Whether the person's own agent asks before it applies a change (X172): only the person, in
    their own browser session, never a token or the Assistant; every turn is audited."""
    who, _ = _session_caller(request)
    people = _people(request)
    mine = await _my_tokens(people, who)
    token = next((t for t in mine if t["id"] == token_id and not t["read_only"]), None)
    if token is None:
        raise _fail(404, "not_found", "No such agent connection.")
    details = {"token": token_id, "asks_apply": body.apply, "asks_delete": body.delete}
    async with audited_change(request, "token_asks_change", "Token", token["name"], details):
        await people.set_agent_switches(token_id, body.apply, body.delete)
    return next(t for t in await _my_tokens(people, who) if t["id"] == token_id)


# Invites: with single sign-on off, an administrator invites a person with a one-time link


class InviteIn(BaseModel):
    email: str = Field(max_length=254)
    name: str = Field(min_length=1, max_length=120)
    grants: list[GrantIn] = Field(min_length=1, max_length=40)


class InviteTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=200)


class InviteAcceptIn(InviteTokenIn):
    password: str = Field(max_length=200)
    totp_key: str = Field(max_length=64)
    code: str = Field(max_length=10)


async def _invite_link(request: Request, secret: str) -> str:
    return (await public_address(request.app.state, request)) + "/#/invite/" + secret


@router.get("/api/hub/invites")
async def list_invites(request: Request) -> list[dict[str, Any]]:
    invites = await _people(request).invites()
    if can(identity_of(request), HUB_APP, "admin"):
        return invites
    # Only an administrator sees emails; who made an invite is an email for invited people too.
    return [i | {"email": None, "created_by": None} for i in invites]


@router.post("/api/hub/invites", status_code=201)
async def create_invite(body: InviteIn, request: Request) -> dict[str, Any]:
    """A link that works once, for 48 hours: the person sets a password and an authenticator."""
    people = _people(request)
    email = body.email.strip().lower()
    name = body.name.strip()
    if not EMAIL.fullmatch(email):
        raise _fail(422, "bad_email", "Give an email address, like name@example.com.")
    if not name:
        raise _fail(422, "bad_name", "Give their name.")
    if await people.sso():
        raise _fail(
            409,
            "sso_on",
            "Single sign-on is on: give their company account or group a grant instead.",
        )
    if await people.local_user(email):
        raise _fail(
            409,
            "already_a_person",
            "They already have an account. Use Reset sign-in on their row for a new link.",
        )
    grants = [g.checked() for g in body.grants]
    for grant in grants:
        await _known_cluster(request, grant)
    who = identity_of(request)
    async with audited_change(
        request,
        "invite_create",
        "Person",
        email,
        {"name": name, "grants": [g.out() for g in grants]},
    ):
        secret, invite = await people.create_invite(email, name, grants, who.actor)
    return {"invite": invite, "link": await _invite_link(request, secret)}


@router.delete("/api/hub/invites/{invite_id}", status_code=204)
async def revoke_invite(invite_id: str, request: Request) -> Response:
    people = _people(request)
    found = next((i for i in await people.invites() if i["id"] == invite_id), None)
    if found is None:
        raise _fail(404, "not_found", "That invite was already used, cancelled or expired.")
    async with audited_change(
        request, "invite_revoke", "Person", found["email"], {"invite": invite_id}
    ):
        await people.revoke_invite(invite_id)
    return Response(status_code=204)


@router.post("/api/hub/people/{user_id}/reset", status_code=201)
async def reset_sign_in(user_id: str, request: Request) -> dict[str, Any]:
    """An invited person lost their password or authenticator: their sign-in stops now, and a
    new one-time link lets them set both again. Their grants stay."""
    people = _people(request)
    user = await people.user(user_id)
    if user is None or user.kind != "local":
        raise _fail(404, "not_found", "Only people invited with a link can get a new one.")
    who = identity_of(request)
    if who is not None and who.id == user.id:
        raise _fail(409, "own_account", "Ask another administrator to reset your sign-in.")
    async with audited_change(request, "sign_in_reset", "Person", user.email, {"user": user.id}):
        await people.lock_local(user.id)
        secret, invite = await people.create_invite(
            user.subject, user.name or user.subject, [], who.actor if who else "", user.id
        )
    request.app.state.streams.check_soon()
    return {"invite": invite, "link": await _invite_link(request, secret)}


async def _open_invite(request: Request, token: str):
    """The invite behind a link, with the try limit per address, or 410."""
    address = _address(request)
    key = f"invite|{address}"
    await _check_failures(request, key, MAX_FAILURES, "invite")
    invite = await _people(request).invite(token)
    if invite is None:
        request.app.state.failures.add(key)
        await _lockout(request, key, MAX_FAILURES, "invite")
        raise _fail(
            410,
            "invite_gone",
            "This invite link has expired or was already used. Ask for a new one.",
        )
    if invite.user_id is None and await _people(request).sso():
        raise _fail(
            409,
            "sso_on",
            "Single sign-on is on now. Sign in with your company account instead.",
        )
    return invite


@router.post("/api/hub/signin/invite/check")
async def check_invite(body: InviteTokenIn, request: Request) -> dict[str, Any]:
    """Who the link is for, and a new authenticator key to set up."""
    invite = await _open_invite(request, body.token)
    return {
        "email": invite.email,
        "name": invite.name,
        "reset": invite.user_id is not None,
        **_new_key(invite.email),
    }


@router.post("/api/hub/signin/invite")
async def accept_invite(
    body: InviteAcceptIn, request: Request, response: Response
) -> dict[str, bool]:
    """Sets their password and authenticator, uses the link up, and signs them in."""
    state = request.app.state
    people = _people(request)
    invite = await _open_invite(request, body.token)
    if problem := password_problem(body.password, invite.email.split("@", 1)[0]):
        raise _fail(422, "weak_password", problem)
    step = _enrolment_step(body.totp_key, body.code)
    async with state.failures.one_at_a_time:  # one scrypt at a time, as at sign-in
        password = await asyncio.to_thread(hash_password, body.password)
    actor = _password_actor(invite.email)
    async with _recorded(request, actor, "invite_accept", invite.email):
        user = await people.accept_invite(body.token, password, body.totp_key, step)
        if user is None:
            raise _fail(
                410,
                "invite_gone",
                "This invite link has expired or was already used. Ask for a new one.",
            )
    old = identity_of(request)  # a direct call over a signed-in browser: that session ends too
    if old is not None and old.credential and old.credential[0] == "session":
        await people.end_session(old.credential[1])
    await _event(
        request,
        actor,
        "sign_in",
        invite.email,
        "succeeded",
        details={"method": "password", "address": _address(request)},
    )
    _set_session(response, request, await people.start_session(user.id, "password"))
    return {"ok": True}
