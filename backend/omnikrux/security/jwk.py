"""A JWK as a PEM public key, shared by every sign-in that checks an ID token (hub SSO, ChatGPT)."""

import base64
from typing import Any

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa


def unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def pem(jwk: dict[str, Any]) -> bytes | None:
    """A JWK as a PEM public key, or None for a key type ID tokens don't use here."""
    if jwk.get("kty") == "RSA":
        key: Any = rsa.RSAPublicNumbers(
            int.from_bytes(unb64(jwk["e"])), int.from_bytes(unb64(jwk["n"]))
        ).public_key()
    elif jwk.get("kty") == "EC" and jwk.get("crv") == "P-256":
        key = ec.EllipticCurvePublicNumbers(
            int.from_bytes(unb64(jwk["x"])), int.from_bytes(unb64(jwk["y"])), ec.SECP256R1()
        ).public_key()
    else:
        return None
    return key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
