"""OAuth 2.0 authorization code with PKCE: pending sign-ins, the code exchange and refresh."""

import base64
import binascii
import hashlib
import json
import secrets
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from omnikrux.hub.accounts.providers import ENDPOINTS, TITLES, OAuthEndpoints, scopes_for

PENDING_SECONDS = 600
MAX_PENDING = 100
TOKEN_SECONDS = 15


class OAuthError(Exception):
    """`code` is `invalid_grant` (the grant was revoked or expired), `sign_in_failed` or
    `provider_unreachable`; `message` is plain words, never the provider's answer."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class TokenSet:
    access_token: str
    expires_at: datetime
    refresh_token: str | None
    id_claims: dict = field(default_factory=dict)
    scopes: list[str] | None = None  # what the provider says it granted, when it says


@dataclass
class Pending:
    provider: str
    needs: tuple[str, ...]
    redirect_url: str
    account_id: str | None
    verifier: str
    started: float
    person: str = ""  # who started it: the account becomes theirs


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class SignIns:
    """Sign-ins waiting for the provider's redirect, in memory: a hub restart drops them and the
    user starts again. A state works once, for 10 minutes."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._pending: dict[str, Pending] = {}

    def start(
        self,
        provider: str,
        needs: Iterable[str],
        redirect_url: str,
        account_id: str | None,
        client_id: str,
        person: str = "",
    ) -> str:
        now = self._clock()
        self._pending = {
            state: p for state, p in self._pending.items() if now - p.started < PENDING_SECONDS
        }
        while len(self._pending) >= MAX_PENDING:
            self._pending.pop(next(iter(self._pending)))
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        needs = tuple(needs)
        self._pending[state] = Pending(
            provider, needs, redirect_url, account_id, verifier, now, person
        )
        params = {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_url,
            "scope": " ".join(scopes_for(provider, needs)),
            "state": state,
            "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256",
        }
        if provider == "google":
            params |= {
                "access_type": "offline",
                "prompt": "consent",
                "include_granted_scopes": "true",
            }
        return f"{ENDPOINTS[provider].authorize}?{urlencode(params)}"

    def take(self, state: str) -> Pending | None:
        pending = self._pending.pop(state, None)
        if pending is None or self._clock() - pending.started >= PENDING_SECONDS:
            return None
        return pending


def _claims(id_token: str | None) -> dict:
    # Read without a signature check: it came straight from the token endpoint over TLS.
    if not id_token or id_token.count(".") != 2:
        return {}
    payload = id_token.split(".")[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, binascii.Error):
        return {}
    return claims if isinstance(claims, dict) else {}


async def _token_call(
    http: httpx.AsyncClient, endpoints: OAuthEndpoints, provider: str, form: dict[str, str]
) -> TokenSet:
    title = TITLES.get(provider, provider)
    try:
        answer = await http.post(endpoints.token, data=form, timeout=TOKEN_SECONDS)
    except httpx.HTTPError:
        raise OAuthError("provider_unreachable", f"Couldn't reach {title} to sign in.") from None
    if answer.status_code >= 500:
        raise OAuthError(
            "provider_unreachable", f"{title} couldn't sign in just now ({answer.status_code})."
        )
    try:
        body = answer.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    token = body.get("access_token")
    if answer.status_code != 200 or not isinstance(token, str) or not token:
        if body.get("error") == "invalid_grant":
            raise OAuthError("invalid_grant", f"{title} no longer accepts this sign-in.")
        raise OAuthError("sign_in_failed", f"{title} refused the sign-in.")
    try:
        seconds = int(body.get("expires_in", 3600))
    except (TypeError, ValueError):
        seconds = 3600
    scope = body.get("scope")
    return TokenSet(
        access_token=token,
        expires_at=datetime.now(UTC) + timedelta(seconds=seconds),
        refresh_token=body.get("refresh_token") or None,
        id_claims=_claims(body.get("id_token")),
        scopes=scope.split() if isinstance(scope, str) else None,
    )


async def exchange(
    http: httpx.AsyncClient,
    provider: str,
    client_id: str,
    client_secret: str,
    code: str,
    verifier: str,
    redirect_url: str,
) -> TokenSet:
    form = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": redirect_url,
    }
    return await _token_call(http, ENDPOINTS[provider], provider, form)


async def refresh(
    http: httpx.AsyncClient,
    provider: str,
    client_id: str,
    client_secret: str,
    refresh_token: str,
    needs: Iterable[str],
) -> TokenSet:
    form = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
    }
    if provider == "microsoft":  # Microsoft needs the scopes again; Google keeps the grant's
        form["scope"] = " ".join(scopes_for(provider, needs))
    return await _token_call(http, ENDPOINTS[provider], provider, form)


def address_of(provider: str, claims: dict) -> str | None:
    address = claims.get("email")
    if not address and provider == "microsoft":
        address = claims.get("preferred_username")
    return address.strip() if isinstance(address, str) and "@" in address else None
