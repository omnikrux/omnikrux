"""Sign in with ChatGPT (X164): the assistant answers on a person's own ChatGPT plan.

OpenAI's documented flow for open source and locally hosted apps (a public client: PKCE, no secret).
A person signs in at OpenAI in their own browser, OpenAI sends the browser back to
`http://127.0.0.1:<port>/auth/callback` on the hub, the hub hands the values to the Settings page,
and the page gives them to `/api/assistant/chatgpt/finish`. Here: the pending sign-ins, the code
exchange, the ID token check, the token bundle (one JSON value encrypted in `key_enc`) and the one
function that gives the current access token, refreshing it first when it is about to end.

Never in an answer, a log line, an error text or an audit record: a code, a verifier, a token."""

import asyncio
import hashlib
import hmac
import json
import secrets
import time
from base64 import urlsafe_b64decode, urlsafe_b64encode
from dataclasses import dataclass
from urllib.parse import urlencode

import google.auth.exceptions
import google.auth.jwt

from omnikrux.assistant.egress import READ_LIMIT, Egress, EgressRefused
from omnikrux.asyncutil import finish_even_if_cancelled
from omnikrux.security.jwk import pem
from omnikrux.security.secrets import SecretError

ISSUER = "https://auth.openai.com"
API = "https://api.openai.com/v1"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
NEEDED = "chatgpt.tokens.use.direct"
DYNAMIC = "dynamic_agent_client"
PENDING_SECONDS = 600
MAX_PENDING = 100
MAX_PER_PERSON = 5
MARGIN = 60  # refresh this many seconds before the access token ends
SKEW = 60
REVOKE_SECONDS = 5
# 127.0.0.1 or localhost decides where the page returns to: one letter, never a host from a request
PREFIX = {"127.0.0.1": "i", "localhost": "l"}
SIGN_IN_AGAIN = "Your ChatGPT sign-in has ended. Sign in with ChatGPT again."
# OpenAI's own words for "this refresh token is no good any more"
UNUSABLE = {"invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
            "refresh_token_invalidated", "refresh_token_reused"}  # fmt: skip


class ProviderDown(Exception):
    """The provider could not be used; `args[0]` is the sentence to show. `action` tells the
    window what to offer: usage (Manage usage), signin (Sign in again), retry, or None."""

    def __init__(self, message: str, action: str | None = None) -> None:
        super().__init__(message)
        self.action = action


class SignInError(Exception):
    """A sign-in that did not work; `args[0]` is a plain sentence."""


@dataclass(frozen=True)
class Wire:
    """Where OpenAI is. Tests point it at a fake; `on_network` lets the egress reach a loopback one."""

    auth: str = ISSUER
    api: str = API
    on_network: bool = False


LIMIT = "You have reached the usage limit of your ChatGPT plan. Manage your usage in ChatGPT, then ask again."
LATER = "OpenAI can't answer right now. Try again in a moment."
CODES = {
    "subscription_sharing_usage_limit_exceeded": (LIMIT, "usage"),
    "subscription_sharing_user_not_eligible": (
        "Your ChatGPT plan or workspace does not allow this here. Use another provider.", None),
    "subscription_sharing_unsupported_capability": (
        "ChatGPT can't do part of this request. Ask it another way, or use another provider.", None),
    "subscription_sharing_usage_unavailable": (LATER, "retry"),
    "subscription_sharing_user_unavailable": (LATER, "retry"),
    "subscription_sharing_invalid_user": (SIGN_IN_AGAIN, "signin"),
}  # fmt: skip


def explain(code: object, status: int | None = None) -> ProviderDown:
    """The sentence and the action for an OpenAI error code, or for a bare status."""
    if isinstance(code, str) and code in CODES:
        return ProviderDown(*CODES[code])
    if status == 401:
        return ProviderDown(SIGN_IN_AGAIN, "signin")
    if status in (429, 500, 502, 503, 504):
        return ProviderDown("OpenAI can't answer right now. Try again in a moment.", "retry")
    if status == 403:
        return ProviderDown(
            "OpenAI refused this request for your ChatGPT plan. Use another provider."
        )
    return ProviderDown(f"OpenAI answered with an error{f' (HTTP {status})' if status else ''}.")


def error_code(answer: object) -> object:
    """`error.code` of an OpenAI error body; an early error may be only {"detail": ...}."""
    err = answer.get("error") if isinstance(answer, dict) else None
    return (
        err.get("code")
        if isinstance(err, dict)
        else (answer.get("code") if isinstance(answer, dict) else None)
    )


def slugs(answer: object) -> list[str]:
    """The models to offer from `GET /v1/models`: `visibility` "list" only, by `slug`."""
    rows = answer.get("models") if isinstance(answer, dict) else None
    out = [r["slug"] for r in rows or [] if isinstance(r, dict) and r.get("visibility") == "list"
           and isinstance(r.get("slug"), str) and r["slug"]]  # fmt: skip
    return list(dict.fromkeys(out))


# --- pending sign-ins ----------------------------------------------------------------------


@dataclass
class Pending:
    person: str
    verifier: str
    nonce: str
    client_id: str
    redirect: str
    provider_id: str | None  # "Sign in again" on this row
    started: float


def _challenge(verifier: str) -> str:
    return urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


class SignIns:
    """Sign-ins waiting for OpenAI's redirect, in memory: a restart drops them and the person
    starts again. A state works once, only for the person who started it, for 10 minutes."""

    def __init__(self, clock=time.monotonic) -> None:
        self._clock = clock
        self._pending: dict[str, Pending] = {}

    def start(self, wire: Wire, person: str, host: str, port: int, client_id: str, host_id: str,
              provider_id: str | None) -> str:  # fmt: skip
        now = self._clock()
        self._pending = {
            s: p for s, p in self._pending.items() if now - p.started < PENDING_SECONDS
        }
        mine = [s for s, p in self._pending.items() if p.person == person]
        if len(mine) >= MAX_PER_PERSON:  # one person cannot push out the others
            del self._pending[mine[0]]
        while len(self._pending) >= MAX_PENDING:
            self._pending.pop(next(iter(self._pending)))
        state = PREFIX[host] + secrets.token_urlsafe(32)
        redirect = f"http://127.0.0.1:{port}/auth/callback"
        pending = Pending(person, secrets.token_urlsafe(64), secrets.token_urlsafe(32), client_id,
                          redirect, provider_id, now)  # fmt: skip
        self._pending[state] = pending
        params = {
            "client_id": client_id, "response_type": "code", "redirect_uri": redirect,
            "scope": SCOPE, "resource": wire.api, "state": state, "nonce": pending.nonce,
            "code_challenge": _challenge(pending.verifier), "code_challenge_method": "S256",
            "ext_agent_host_id": host_id,
        }  # fmt: skip
        if client_id == DYNAMIC:
            params["agent_name_hint"] = "OmniKrux"
        return f"{wire.auth}/api/accounts/authorize?{urlencode(params)}"

    def take(self, state: str, person: str) -> Pending | None:
        p = self._pending.get(state)
        if p is None or p.person != person:
            return None  # someone else's state is left for its owner
        del self._pending[state]
        return p if self._clock() - p.started < PENDING_SECONDS else None


# --- OpenAI calls ---------------------------------------------------------------------------


async def _answer(r) -> dict:
    data = b""
    async for chunk in r.content.iter_any():
        data += chunk
        if len(data) > READ_LIMIT:
            return {}
    try:
        parsed = json.loads(data)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


async def post_form(egress: Egress, wire: Wire, url: str, form: dict[str, str]) -> tuple[int, dict]:
    """(status, JSON body) of a form POST; `EgressRefused` when OpenAI can't be reached."""
    async with egress.open("POST", url, on_network=wire.on_network, form=form,
                           headers={"Accept": "application/json"}, seconds=20) as r:  # fmt: skip
        return r.status, await _answer(r)


def _b64json(part: str) -> dict:
    try:
        out = json.loads(urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except ValueError:
        return {}
    return out if isinstance(out, dict) else {}


async def verify(egress: Egress, wire: Wire, token: str, client_id: str, nonce: str) -> dict:
    """The ID token's claims once its signature, issuer, audience, expiry and nonce check out."""
    bad = SignInError("OpenAI's sign-in answer could not be verified. Start again.")
    header = _b64json(token.split(".")[0])
    if header.get("alg") != "RS256":
        raise bad
    try:
        jwks = await egress.get_json(
            f"{wire.auth}/.well-known/jwks.json", on_network=wire.on_network
        )
    except EgressRefused:
        raise SignInError("OpenAI could not be reached. Try again in a moment.") from None
    keys = {}
    for jwk in jwks.get("keys") or [] if isinstance(jwks, dict) else []:
        try:
            if isinstance(jwk, dict) and jwk.get("use", "sig") == "sig" and (pk := pem(jwk)):
                keys[str(jwk.get("kid") or "")] = pk
        except (KeyError, ValueError, TypeError):
            continue
    try:
        claims = google.auth.jwt.decode(token, certs=keys, clock_skew_in_seconds=SKEW)
    except (google.auth.exceptions.GoogleAuthError, ValueError, TypeError):
        raise bad from None
    aud = claims.get("aud")
    if (
        claims.get("iss") != wire.auth
        or not isinstance(claims.get("nonce"), str)
        or not hmac.compare_digest(claims["nonce"].encode(), nonce.encode())
        or client_id not in (aud if isinstance(aud, list) else [aud])
        or (isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != client_id)
        or not isinstance(claims.get("sub"), str)
        or not claims["sub"]
    ):
        raise bad
    return claims


async def sign_in(state, p: Pending, code: str, client_id: str) -> dict:
    """Exchange the code and return the token bundle; `SignInError` says why not."""
    egress, wire = state.egress, state.wire
    try:
        status, tok = await post_form(egress, wire, f"{wire.auth}/api/accounts/oauth/token", {
            "grant_type": "authorization_code", "client_id": client_id, "code": code,
            "code_verifier": p.verifier, "redirect_uri": p.redirect, "resource": wire.api,
        })  # fmt: skip
    except EgressRefused:
        raise SignInError("OpenAI could not be reached. Try again in a moment.") from None
    if status >= 400 or not all(isinstance(tok.get(k), str) and tok[k] for k in
                                ("access_token", "refresh_token", "id_token")):  # fmt: skip
        raise SignInError("OpenAI did not accept this sign-in. Start again.")
    if NEEDED not in str(tok.get("scope") or "").replace("+", " ").split():
        raise SignInError(
            "ChatGPT did not allow OmniKrux to use your plan. Start again and allow it."
        )
    claims = await verify(egress, wire, tok["id_token"], client_id, p.nonce)
    email = claims.get("email")
    expires = tok.get("expires_in")
    return {
        "access": tok["access_token"], "refresh": tok["refresh_token"],
        "expires_at": state.clock().timestamp() + (expires if isinstance(expires, int) else 3600),
        "client_id": client_id, "sub": claims["sub"],
        "email": email if isinstance(email, str) else None,
    }  # fmt: skip


# --- the token bundle ------------------------------------------------------------------------


def seal(state, bundle: dict) -> bytes:
    return state.box.encrypt(json.dumps(bundle).encode())


def bundle_of(state, blob: bytes | None) -> dict | None:
    """A stored sign-in, or None when it cannot be read."""
    try:
        return unseal(state, blob)
    except ProviderDown:
        return None


def sub_of(state, blob: bytes | None) -> str | None:
    """The account a stored sign-in belongs to, or None when it cannot be read."""
    return (bundle_of(state, blob) or {}).get("sub")


def unseal(state, blob: bytes | None) -> dict:
    try:
        bundle = json.loads(state.box.decrypt(blob)) if blob else None
    except (ValueError, SecretError):
        bundle = None
    if not isinstance(bundle, dict) or not bundle.get("refresh"):
        raise ProviderDown(SIGN_IN_AGAIN, "signin")
    return bundle


async def _load(state, provider_id: str) -> dict:
    from omnikrux.assistant.models import Provider

    async with state.sessionmaker() as session:
        row = await session.get(Provider, provider_id)
        if row is None or row.kind != "chatgpt":
            raise ProviderDown("This provider is gone.")
        return unseal(state, row.key_enc)


def _same(state, row, old: dict) -> bool:
    """The row still holds the sign-in this refresh started from."""
    try:
        return unseal(state, row.key_enc).get("refresh") == old["refresh"]
    except ProviderDown:
        return False


async def _refresh(state, provider_id: str, old: dict) -> dict:
    """Ask for a new access token and save the rotated refresh token before anyone uses it."""
    from omnikrux.assistant.models import Provider

    wire = state.wire
    try:
        status, tok = await post_form(state.egress, wire, f"{wire.auth}/api/accounts/oauth/token", {
            "grant_type": "refresh_token", "client_id": old["client_id"],
            "refresh_token": old["refresh"], "resource": wire.api,
        })  # fmt: skip
    except EgressRefused:
        raise ProviderDown(
            "OpenAI can't be reached right now. Try again in a moment.", "retry"
        ) from None
    if status >= 400 or not isinstance(tok.get("access_token"), str):
        err = tok.get("error")
        code = err if isinstance(err, str) else error_code(tok)
        if isinstance(code, str) and code in UNUSABLE:
            async with state.writing, state.sessionmaker() as session:
                row = await session.get(Provider, provider_id)
                # a newer sign-in saved meanwhile is not the one that ended
                if row is not None and _same(state, row, old):
                    row.check_error = SIGN_IN_AGAIN
                    await session.commit()
            raise ProviderDown(SIGN_IN_AGAIN, "signin")
        raise ProviderDown(
            "OpenAI can't renew your sign-in right now. Try again in a moment.", "retry"
        )
    expires = tok.get("expires_in")
    new = {**old, "access": tok["access_token"],
           "refresh": tok["refresh_token"] if isinstance(tok.get("refresh_token"), str) and tok["refresh_token"] else old["refresh"],
           "expires_at": state.clock().timestamp() + (expires if isinstance(expires, int) else 3600)}  # fmt: skip
    async with state.writing, state.sessionmaker() as session:
        row = await session.get(Provider, provider_id)
        gone = row is None
        if row is not None:
            if not _same(state, row, old):
                return unseal(state, row.key_enc)  # a new sign-in was saved meanwhile: keep it
            row.key_enc = seal(state, new)
            if row.check_error == SIGN_IN_AGAIN:
                row.check_error = None
            await session.commit()
    if gone:  # removed during the refresh: end the renewed sign-in too, and stop the answer
        await revoke(state, new)
        raise ProviderDown("This provider is gone.")
    return new


async def access_token(state, provider_id: str) -> str:
    """The current access token. One refresh at a time per provider; it runs to the end even when
    the person stops the answer, so the rotated refresh token is never lost."""
    bundle = await _load(state, provider_id)
    if bundle["expires_at"] - state.clock().timestamp() > MARGIN:
        return bundle["access"]
    async with state.refreshing.setdefault(provider_id, asyncio.Lock()):
        bundle = await _load(state, provider_id)  # a question ahead of us may have renewed it
        if bundle["expires_at"] - state.clock().timestamp() > MARGIN:
            return bundle["access"]
        done: dict = {}

        async def work() -> None:
            done["bundle"] = await _refresh(state, provider_id, bundle)

        await finish_even_if_cancelled(work())
        return done["bundle"]["access"]


async def revoke(state, bundle: dict) -> bool:
    """Ask OpenAI to end the sign-in; False when it could not (the row is removed anyway)."""
    wire = state.wire
    try:
        async with asyncio.timeout(REVOKE_SECONDS):
            meta = await state.egress.get_json(
                f"{wire.auth}/.well-known/openid-configuration", on_network=wire.on_network
            )
            url = meta.get("revocation_endpoint") if isinstance(meta, dict) else None
            if not isinstance(url, str) or not url.startswith(f"{wire.auth}/"):
                return False
            status, _ = await post_form(state.egress, wire, url, {
                "token": bundle["refresh"], "token_type_hint": "refresh_token",
                "client_id": bundle["client_id"]})  # fmt: skip
            return status < 400
    except (EgressRefused, TimeoutError, KeyError):
        return False
