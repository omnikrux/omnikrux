"""Syslog over TLS: RFC 5424 messages framed with octet counting (RFC 5425). config {host, port,
ca_pem?}, secret {client_cert, client_key} (both or none)."""

import asyncio
import json
import os
import ssl
import tempfile
from datetime import datetime

from omnikrux.secops.siem.senders import Dest, SendError, refuse_blocked, tls

SEVERITY = {"critical": 2, "high": 3, "medium": 4, "low": 5}  # audit and the rest: 6 (info)
FACILITY = 13  # log audit


def frame(e: dict) -> bytes:
    pri = FACILITY * 8 + SEVERITY.get(e.get("severity"), 6)
    at = datetime.fromisoformat(e["at"]).isoformat()
    msg = f"<{pri}>1 {at} omnikrux security - {e['type']} - {json.dumps(e, separators=(',', ':'))}".encode()
    return str(len(msg)).encode() + b" " + msg


def context(dest: Dest) -> ssl.SSLContext:
    ctx = tls(dest.config.get("ca_pem"))
    cert, key = dest.secret.get("client_cert"), dest.secret.get("client_key")
    if cert and key:
        files = []
        try:
            for text in (cert, key):  # load_cert_chain wants files: kept for an instant, 0600
                fd, path = tempfile.mkstemp()
                files.append(path)
                with os.fdopen(fd, "w") as f:
                    f.write(text)
            ctx.load_cert_chain(files[0], files[1], password=lambda: b"")  # never ask on a terminal
        except (ssl.SSLError, OSError):
            raise SendError(
                "The client certificate and key could not be read. Paste both as PEM text."
            ) from None
        finally:
            for path in files:
                os.unlink(path)
    return ctx


async def send(dest: Dest, events: list[dict]) -> None:
    host, port = dest.config["host"], int(dest.config["port"])
    await refuse_blocked(host)
    ctx = context(dest)
    try:
        async with asyncio.timeout(10):
            _, w = await asyncio.open_connection(host, port, ssl=ctx, server_hostname=host)
            try:
                w.write(b"".join(frame(e) for e in events))
                await w.drain()
            finally:
                w.close()
                await w.wait_closed()
    except TimeoutError:
        raise SendError("The syslog server did not answer in 10 seconds.") from None
    except ssl.SSLCertVerificationError:
        raise SendError(
            "The syslog server's certificate is not trusted. Give the CA it was signed by."
        ) from None
    except (OSError, ssl.SSLError):
        raise SendError("The syslog server could not be reached at that address.") from None
