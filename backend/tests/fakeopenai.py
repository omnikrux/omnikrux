"""A fake OpenAI on loopback for the ChatGPT plan sign-in: the token and revoke endpoints, the
OpenID configuration and JWKS (a real RS256 key signs the ID tokens), `/v1/models` and a streamed
`/v1/responses`. It never leaves the machine; `netguard` would stop anything that tried."""

import base64
import hashlib
import json
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qs

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from google.auth import crypt, jwt

SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def make_key():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())  # fmt: skip
    n = key.public_key().public_numbers()
    ints = lambda v: b64(v.to_bytes((v.bit_length() + 7) // 8, "big"))
    return pem, {
        "kty": "RSA",
        "kid": "k1",
        "use": "sig",
        "alg": "RS256",
        "n": ints(n.n),
        "e": ints(n.e),
    }


SIGNING_PEM, PUBLIC_JWK = make_key()
SIGNER = crypt.RSASigner.from_string(SIGNING_PEM, key_id="k1")


@dataclass
class FakeOpenAI:
    base: str = ""  # "http://127.0.0.1:<port>", set once it is served
    sub: str = "acct-1"
    email: str | None = "ada@example.com"
    scope: str = SCOPE
    issued: str = "oaiapp_fake"
    expires_in: int = 3600
    models: list[dict] = field(default_factory=lambda: [
        {"slug": "gpt-fake", "display_name": "Fake", "visibility": "list"},
        {"slug": "gpt-hidden", "display_name": "Hidden", "visibility": "hide"}])  # fmt: skip
    id_claims: dict = field(default_factory=dict)  # overrides: iss, aud, nonce, exp
    error_object: bool = False  # the refresh error comes as {"error": {"code": ...}}
    refresh_error: str | None = None  # the token endpoint answers 400 with this error
    refresh_delay: float = 0
    # one answer per round: {"text", "calls": [{"name", "arguments"}], "error": {...}, "status"}
    script: list[dict] = field(default_factory=list)
    codes: dict = field(default_factory=dict)  # code -> (nonce, challenge, client_id)
    tamper: bool = False  # the ID token's signature is spoiled
    refresh_token: str = ""
    refreshes: int = 0
    revoked: list[str] = field(default_factory=list)
    seen: list[dict] = field(default_factory=list)
    tokens: int = 0

    def authorize(self, url: str, code: str = "the-code") -> dict:
        """What the browser does at OpenAI: take the query, give back a code for it."""
        q = {k: v[0] for k, v in parse_qs(url.split("?", 1)[1]).items()}
        self.codes[code] = (q["nonce"], q["code_challenge"], q["client_id"])
        return q

    def id_token(self, nonce: str, aud: str) -> str:
        now = int(time.time())
        body = {"iss": self.base, "aud": aud, "sub": self.sub, "nonce": nonce, "iat": now,
                "exp": now + 300, **({"email": self.email} if self.email else {})}  # fmt: skip
        text = jwt.encode(SIGNER, body | self.id_claims).decode()
        return text[:-4] + ("AAAA" if self.tamper else text[-4:])

    def app(self) -> FastAPI:
        api, fake = FastAPI(), self

        @api.get("/.well-known/jwks.json")
        async def jwks():
            return {"keys": [PUBLIC_JWK]}

        @api.get("/.well-known/openid-configuration")
        async def meta():
            return {
                "issuer": fake.base,
                "revocation_endpoint": f"{fake.base}/api/accounts/oauth/revoke",
            }

        @api.post("/api/accounts/oauth/revoke")
        async def revoke(request: Request):
            form = parse_qs((await request.body()).decode())
            fake.revoked.append(form["token"][0])
            return {}

        @api.post("/api/accounts/oauth/token")
        async def token(request: Request):
            form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
            fake.seen.append({"path": "token", "form": form})
            if form.get("grant_type") == "authorization_code":
                nonce, challenge, _ = fake.codes.pop(form["code"], (None, None, None))
                verifier = hashlib.sha256(form["code_verifier"].encode()).digest()
                if (
                    nonce is None
                    or b64(verifier) != challenge
                    or form["client_id"].startswith("dynamic")
                ):
                    return JSONResponse({"error": "invalid_grant"}, 400)
                fake.refresh_token = f"refresh-{int(time.time() * 1000)}-0"
                return {"access_token": "access-0", "refresh_token": fake.refresh_token,
                        "id_token": fake.id_token(nonce, form["client_id"]), "scope": fake.scope,
                        "expires_in": fake.expires_in}  # fmt: skip
            if fake.refresh_delay:
                import asyncio

                await asyncio.sleep(fake.refresh_delay)
            if fake.refresh_error or form.get("refresh_token") != fake.refresh_token:
                err = fake.refresh_error or "refresh_token_reused"
                return JSONResponse({"error": {"code": err} if fake.error_object else err}, 400)
            fake.refreshes += 1
            fake.refresh_token = f"refresh-{fake.refreshes}"
            return {"access_token": f"access-{fake.refreshes}", "refresh_token": fake.refresh_token,
                    "expires_in": fake.expires_in}  # fmt: skip

        @api.get("/v1/models")
        async def models(request: Request):
            fake.seen.append({"path": "models", "auth": request.headers.get("authorization")})
            return {"models": fake.models}

        @api.post("/v1/responses")
        async def responses(request: Request):
            body = await request.json()
            fake.seen.append({"path": "responses", "auth": request.headers.get("authorization"),
                              "body": body})  # fmt: skip
            step = fake.script.pop(0) if fake.script else {"text": "Hello from ChatGPT."}
            if step.get("status"):
                return JSONResponse(step["body"], step["status"])

            def sse(kind: str, data: dict) -> str:
                return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"

            async def stream():
                n = len(fake.seen)
                yield sse("response.output_item.done", {"item": {
                    "type": "reasoning", "id": f"rs{n}", "encrypted_content": "blob"}})  # fmt: skip
                for word in (step.get("text") or "").split(" "):
                    yield sse("response.output_text.delta", {"delta": word + " "})
                for i, c in enumerate(step.get("calls", [])):
                    yield sse("response.output_item.done", {"item": {
                        "type": "function_call", "call_id": f"c{n}{i}", "namespace": "omnikrux",
                        "name": c["name"], "arguments": json.dumps(c["arguments"])}})  # fmt: skip
                if step.get("error"):
                    yield sse("response.failed", {"response": {"error": step["error"]}})
                    return
                yield sse("response.completed", {"response": {"usage": {"input_tokens": 10,
                                                                          "output_tokens": 5}}})  # fmt: skip

            return StreamingResponse(stream(), media_type="text/event-stream")

        return api
