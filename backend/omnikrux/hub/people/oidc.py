"""OpenID Connect single sign-on with one provider: authorization code flow with PKCE, the ID token
checked against the provider's published keys (signature, issuer, audience, expiry, nonce)."""

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import google.auth.exceptions
import google.auth.jwt
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

FLOW_SECONDS = 600  # a sign-in started and not finished in 10 minutes starts over
MAX_FLOWS = 1000
META_SECONDS = 3600
SKEW_SECONDS = 60
SCOPES = "openid email profile"


class OidcError(Exception):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Flow:
    nonce: str
    verifier: str
    next: str
    started: float
    test: bool = False  # "Test sign-in": report who it would be, start no session


@dataclass(frozen=True)
class Person:
    subject: str
    email: str | None
    name: str
    groups: list[str]
    directory_id: str | None = None  # how the provider's directory names them


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _pem(jwk: dict[str, Any]) -> bytes | None:
    """A JWK as a PEM public key, or None for a key type ID tokens don't use here."""
    if jwk.get("kty") == "RSA":
        key: Any = rsa.RSAPublicNumbers(
            int.from_bytes(_unb64(jwk["e"])), int.from_bytes(_unb64(jwk["n"]))
        ).public_key()
    elif jwk.get("kty") == "EC" and jwk.get("crv") == "P-256":
        key = ec.EllipticCurvePublicNumbers(
            int.from_bytes(_unb64(jwk["x"])), int.from_bytes(_unb64(jwk["y"])), ec.SECP256R1()
        ).public_key()
    else:
        return None
    return key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def safe_next(value: str | None) -> str:
    """Where to go after signing in: a shell route only ("#/..."), never another site."""
    if value and value.startswith("#/") and len(value) <= 500 and "\\" not in value:
        return value
    return "#/"


class Oidc:
    def __init__(self, http: httpx.AsyncClient, clock: Callable[[], float] = time.time) -> None:
        self._http = http
        self._clock = clock
        self._meta: dict[str, tuple[float, dict[str, Any]]] = {}
        self._keys: dict[str, dict[str, bytes]] = {}
        self._flows: dict[str, Flow] = {}

    async def _json(self, method: str, url: str, **options: Any) -> dict[str, Any]:
        try:
            answer = await self._http.request(method, url, **options)
        except httpx.HTTPError as exc:
            raise OidcError(f"The sign-in provider didn't answer ({type(exc).__name__}).") from None
        if answer.status_code != 200:
            raise OidcError(f"The sign-in provider answered {answer.status_code}.")
        try:
            body = answer.json()
        except ValueError:
            raise OidcError("The sign-in provider's answer isn't JSON.") from None
        if not isinstance(body, dict):
            raise OidcError("The sign-in provider's answer isn't what OpenID Connect sends.")
        return body

    async def meta(self, issuer: str) -> dict[str, Any]:
        """The provider's discovery document, kept for an hour."""
        cached = self._meta.get(issuer)
        if cached and self._clock() - cached[0] < META_SECONDS:
            return cached[1]
        doc = await self._json("GET", issuer.rstrip("/") + "/.well-known/openid-configuration")
        if doc.get("issuer") != issuer:
            raise OidcError(
                f"The provider calls itself {doc.get('issuer')!r}, not {issuer!r}. "
                "Use the issuer exactly as its discovery document gives it."
            )
        for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not isinstance(doc.get(field), str):
                raise OidcError(f"The provider's discovery document has no {field}.")
        self._meta[issuer] = (self._clock(), doc)
        return doc

    async def _jwks(self, uri: str, *, refresh: bool) -> dict[str, bytes]:
        if refresh or uri not in self._keys:
            body = await self._json("GET", uri)
            keys = {}
            for i, jwk in enumerate(body.get("keys") or []):
                if isinstance(jwk, dict) and jwk.get("use", "sig") == "sig":
                    try:
                        pem = _pem(jwk)
                    except (KeyError, ValueError, TypeError):
                        continue
                    if pem:
                        keys[str(jwk.get("kid") or f"#{i}")] = pem
            self._keys[uri] = keys
        return self._keys[uri]

    async def begin(
        self,
        issuer: str,
        client_id: str,
        redirect_uri: str,
        next_route: str | None,
        *,
        test: bool = False,
    ) -> tuple[str, str]:
        """The provider's sign-in address and the state the browser keeps in a cookie."""
        meta = await self.meta(issuer)
        now = self._clock()
        for state in [s for s, f in self._flows.items() if now - f.started > FLOW_SECONDS]:
            del self._flows[state]
        while len(self._flows) >= MAX_FLOWS:  # many abandoned sign-ins: forget the oldest
            del self._flows[next(iter(self._flows))]
        state, nonce, verifier = (secrets.token_urlsafe(24) for _ in range(3))
        self._flows[state] = Flow(nonce, verifier, safe_next(next_route), now, test)
        query = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": SCOPES,
            "state": state,
            "nonce": nonce,
            "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
        }
        return f"{meta['authorization_endpoint']}?{urlencode(query)}", state

    def take(self, state: str, kept: str | None) -> Flow:
        """The flow this browser started: `kept` is the state from its cookie (no one else's
        sign-in lands in this browser)."""
        flow = self._flows.pop(state, None) if state else None
        if (
            flow is None
            or not kept
            or not hmac.compare_digest(state.encode(), kept.encode())
            or self._clock() - flow.started > FLOW_SECONDS
        ):
            raise OidcError("This sign-in expired or was started in another browser. Try again.")
        return flow

    async def finish(
        self,
        issuer: str,
        client_id: str,
        client_secret: str | None,
        code: str,
        redirect_uri: str,
        flow: Flow,
    ) -> dict[str, Any]:
        """Trade the code for an ID token and return its checked claims."""
        meta = await self.meta(issuer)
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": redirect_uri,
            "code_verifier": flow.verifier,
            "client_id": client_id,
        }
        auth = None
        methods = meta.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
        if client_secret and "client_secret_basic" in methods:
            auth = httpx.BasicAuth(client_id, client_secret)
        elif client_secret:
            form["client_secret"] = client_secret
        body = await self._json(
            "POST",
            meta["token_endpoint"],
            data=form,
            auth=auth,
            headers={"Accept": "application/json"},
        )
        token = body.get("id_token")
        if not isinstance(token, str):
            raise OidcError("The sign-in provider sent no ID token.")
        return await self.verify(meta, client_id, token, flow.nonce)

    async def verify(
        self, meta: dict[str, Any], client_id: str, token: str, nonce: str
    ) -> dict[str, Any]:
        bad = OidcError("The sign-in provider's answer couldn't be verified.")
        try:
            header = json.loads(_unb64(token.split(".")[0]))
        except (ValueError, IndexError):
            raise bad from None
        keys = await self._jwks(meta["jwks_uri"], refresh=False)
        if not isinstance(header, dict) or (header.get("kid") and header["kid"] not in keys):
            keys = await self._jwks(meta["jwks_uri"], refresh=True)  # the provider rotated keys
        try:
            claims = google.auth.jwt.decode(
                token, certs=keys, audience=client_id, clock_skew_in_seconds=SKEW_SECONDS
            )
        except (google.auth.exceptions.GoogleAuthError, ValueError, TypeError):
            raise bad from None
        audience = claims.get("aud")
        if (
            claims.get("iss") != meta["issuer"]
            or not isinstance(claims.get("nonce"), str)
            or not hmac.compare_digest(claims["nonce"].encode(), nonce.encode())
            or (isinstance(audience, list) and len(audience) > 1 and claims.get("azp") != client_id)
            or not isinstance(claims.get("sub"), str)
        ):
            raise bad
        return claims


def person_of(claims: dict[str, Any], allowed_domain: str | None, provider: str = "oidc") -> Person:
    """Who the ID token names; refused when the install takes only one domain and this isn't it.
    An email the provider marks unverified is dropped: it would name the person in the audit log."""
    email = claims.get("email") if claims.get("email_verified") is not False else None
    if not email and provider == "entra":
        # Entra's preferred_username is the tenant-managed sign-in name; elsewhere it is free text.
        email = claims.get("preferred_username")
    email = email if isinstance(email, str) and "@" in email else None
    if allowed_domain:
        domain = claims.get("hd") or (email.rsplit("@", 1)[1] if email else None)
        if not isinstance(domain, str) or domain.lower() != allowed_domain.lower():
            raise OidcError(f"Only {allowed_domain} accounts may sign in to OmniKrux.")
    # shortcut: Entra sends no groups claim past 200 groups (an overage link), so those people
    # get only their own grants; read the overage from Graph when a customer hits it.
    groups = claims.get("groups")
    name = claims.get("name")
    # Entra's sub is per app; its directory (Graph) knows people by oid. Elsewhere sub is the id.
    oid = claims.get("oid") if provider == "entra" else None
    return Person(
        subject=claims["sub"],
        email=email,
        name=next(
            (
                n
                for n in (name, email, claims.get("preferred_username"))
                if isinstance(n, str) and n
            ),
            claims["sub"],
        ),
        groups=[g for g in groups if isinstance(g, str)] if isinstance(groups, list) else [],
        directory_id=oid if isinstance(oid, str) and oid else claims["sub"],
    )
