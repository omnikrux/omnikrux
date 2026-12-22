"""Passwords, authenticator codes (RFC 6238), the setup code and the secrets in cookies and tokens.

Standard library only: scrypt for passwords, HMAC-SHA1 for TOTP, `secrets` for everything random."""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

MIN_PASSWORD = 14
# scrypt's cost: about 0.1 s and 32 MB per check, so a stolen database is slow to guess.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
TOTP_SECONDS = 30
TOTP_DIGITS = 6
TOKEN_PREFIX = "okx_"
# Setup codes: no 0/O or 1/I/L, so a code read off a log is typed right.
CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_LENGTH = 12


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return "$".join(
        ("scrypt", str(SCRYPT_N), str(SCRYPT_R), str(SCRYPT_P), salt.hex(), digest.hex())
    )


def password_matches(password: str, stored: str | None) -> bool:
    """Always does the work, even with nothing stored, so timing says nothing about the name."""
    try:
        kind, n, r, p, salt, digest = (stored or DUMMY_HASH).split("$")
        if kind != "scrypt":
            return False
        ok = hmac.compare_digest(
            _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p)), bytes.fromhex(digest)
        )
    except ValueError:
        return False
    return ok and stored is not None


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)


DUMMY_HASH = "scrypt$32768$8$1$" + "00" * 16 + "$" + "00" * 32


def password_problem(password: str, username: str) -> str | None:
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if username and username.lower() in password.lower():
        return "The password can't contain your username or the part of your email before the @."
    return None


def new_totp_key() -> str:
    """20 random bytes in base32, as authenticator apps take it."""
    return base64.b32encode(secrets.token_bytes(20)).decode()


def _code(key: str, step: int) -> str:
    secret = base64.b32decode(key.upper() + "=" * (-len(key) % 8))
    mac = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = struct.unpack(">I", mac[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**TOTP_DIGITS).zfill(TOTP_DIGITS)


def totp_now(key: str, now: float | None = None) -> str:
    return _code(key, int((time.time() if now is None else now) // TOTP_SECONDS))


def totp_step(key: str, code: str, now: float | None = None) -> int | None:
    """The time step `code` belongs to (now, or one step either side for clock drift), else
    None. The caller refuses a step not after the last one used, so a code works once."""
    code = code.strip().replace(" ", "")
    if len(code) != TOTP_DIGITS or not code.isdigit():
        return None
    current = int((time.time() if now is None else now) // TOTP_SECONDS)
    found = None
    for step in (current - 1, current, current + 1):
        if hmac.compare_digest(_code(key, step), code):
            found = step
    return found


def otpauth(key: str, account: str) -> str:
    """The link an authenticator app reads from a QR code."""
    query = urlencode({"secret": key, "issuer": "OmniKrux", "digits": TOTP_DIGITS})
    return f"otpauth://totp/{quote('OmniKrux:' + account)}?{query}"


def new_setup_code() -> str:
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    return "-".join(code[i : i + 4] for i in range(0, CODE_LENGTH, 4))


def setup_code_matches(given: str, code: str | None) -> bool:
    if code is None:
        return False
    norm = given.upper().replace("-", "").replace(" ", "")
    return hmac.compare_digest(norm.encode(), code.replace("-", "").encode())


def new_secret() -> str:
    """A cookie or token secret: 32 random bytes."""
    return secrets.token_urlsafe(32)


def new_token() -> str:
    return TOKEN_PREFIX + new_secret()


def digest(secret: str) -> str:
    """What is stored for a cookie or token: its SHA-256 (they are random, so no salt needed)."""
    return hashlib.sha256(secret.encode()).hexdigest()
