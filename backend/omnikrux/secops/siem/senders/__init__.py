"""Senders: each takes one batch of events and delivers it or raises `SendError` with a plain
sentence of ours (never a response body, an address or a secret).

An address is checked with `blocked_hosts` at each connection, redirects are off, a call times
out after 10 seconds, and TLS uses the CA given or the system's (no switch to skip the check)."""

from __future__ import annotations

import json
import ssl
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from omnikrux.blocked_hosts import REFUSED, is_blocked

TIMEOUT = httpx.Timeout(10.0)
MAX_ANSWER = 1_000_000


class SendError(Exception):
    """Our own plain sentence."""


@dataclass
class Dest:
    kind: str
    config: dict
    secret: dict  # the decrypted secret fields, empty ones left out
    link: dict | None = None  # Wazuh only: the stored link (logins decrypted) and the hub client
    hub: Any = None


def tls(ca_pem: str | None) -> ssl.SSLContext:
    try:
        return ssl.create_default_context(cadata=ca_pem) if ca_pem else ssl.create_default_context()
    except ssl.SSLError:
        raise SendError("The CA certificate could not be read. Paste it as PEM text.") from None


async def refuse_blocked(host: str) -> None:
    if await is_blocked(host):
        raise SendError(REFUSED)


async def post(url: str, *, headers: dict, ca_pem: str | None = None, part: str = "destination",
               content: bytes | None = None, data: dict | None = None) -> bytes:  # fmt: skip
    """One POST; the answer's bytes (cut at 1 MB) for a 2xx, else a plain sentence."""
    await refuse_blocked(urlsplit(url).hostname or "")
    try:
        async with httpx.AsyncClient(
            verify=tls(ca_pem), timeout=TIMEOUT, follow_redirects=False
        ) as c:
            r = await c.post(url, headers=headers, content=content, data=data)
    except SendError:
        raise
    except httpx.ConnectError as exc:
        if "CERTIFICATE" in str(exc).upper() or isinstance(exc.__cause__, ssl.SSLError):
            raise SendError(
                f"The {part}'s certificate is not trusted. Give the CA it was signed by."
            ) from None
        raise SendError(f"The {part} could not be reached at that address.") from None
    except httpx.TimeoutException:
        raise SendError(f"The {part} did not answer in 10 seconds.") from None
    except httpx.HTTPError:
        raise SendError(f"The {part} could not be reached.") from None
    if r.status_code in (401, 403):
        raise SendError(f"The {part} refused the login.")
    if r.status_code >= 300:
        raise SendError(f"The {part} answered with an error (status {r.status_code}).")
    return r.content[:MAX_ANSWER]


def jsonl(rows: list[Any]) -> bytes:
    return ("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n").encode()
