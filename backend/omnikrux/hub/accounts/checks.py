"""Checking a password account before it is stored: the hub signs in once and signs out."""

import asyncio
import imaplib
import re
import smtplib
import socket
import ssl
from contextlib import suppress

import httpx

from omnikrux import blocked_hosts, tlspin

CHECK_SECONDS = 10
MICROSOFT_DOMAINS = ("outlook.com", "office365.com", "hotmail.com", "live.com")
_PROPFIND = (
    '<?xml version="1.0"?><propfind xmlns="DAV:"><prop><current-user-principal/></prop></propfind>'
)


class CheckFailed(Exception):
    """`code` is `auth_failed`, `unreachable`, `tls_failed`, `cert_changed` or `bad_server`."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


AUTH_FAILED = "The server refused the user name or password."


def is_microsoft(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in MICROSOFT_DOMAINS)


def _reason(raw: object) -> str:
    """The server's short reason for a refusal: no addresses, one short line."""
    text = raw.decode(errors="replace") if isinstance(raw, bytes) else str(raw)
    text = re.sub(r"\S+@\S+", "", text).strip().strip("[]")
    return text.splitlines()[0][:100] if text else ""


def _refused(reason: object) -> CheckFailed:
    short = _reason(reason)
    return CheckFailed(
        "auth_failed", f"{AUTH_FAILED} The server said: {short}" if short else AUTH_FAILED
    )


def _connection_failed(exc: BaseException, host: str, port: int) -> CheckFailed:
    if isinstance(exc, ssl.SSLCertVerificationError):
        return CheckFailed(
            "tls_failed", f"The certificate of {host} could not be verified, so OmniKrux stopped."
        )
    if isinstance(exc, ssl.SSLError):  # before OSError: it is one
        return CheckFailed(
            "tls_failed",
            f"Couldn't make a secure connection to {host}:{port}. Check the security setting.",
        )
    if isinstance(exc, socket.gaierror):
        return CheckFailed(
            "unreachable", f"Couldn't find a server named {host}. Check the spelling."
        )
    # One answer for a closed port, a timeout and anything else: the check is no port scanner.
    return CheckFailed(
        "unreachable",
        f"Couldn't connect to {host}:{port}. Check the address and the port."
        + blocked_hosts.loopback_hint(host),
    )


async def _allowed(host: str) -> None:
    if await blocked_hosts.is_blocked(host):
        raise CheckFailed("bad_server", blocked_hosts.REFUSED)


def _imap(server: dict, username: str, password: str, pin: str | None = None) -> None:
    host, port, security = server["host"], server["port"], server["security"]
    context = tlspin.context(pin)
    try:
        if security == "tls":
            conn = imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=CHECK_SECONDS)
        else:
            conn = imaplib.IMAP4(host, port, timeout=CHECK_SECONDS)
            if security == "starttls":
                try:
                    conn.starttls(ssl_context=context)
                except BaseException:
                    with suppress(Exception):
                        conn.shutdown()  # a failed STARTTLS must not leave the socket open
                    raise
        try:
            if security != "none":
                tlspin.check(conn.sock, pin)
            conn.login(username, password)
        except imaplib.IMAP4.error as exc:
            raise _refused(exc.args[0] if exc.args else "") from None
        finally:
            try:
                conn.logout()
            except (OSError, imaplib.IMAP4.error):
                pass
    except CheckFailed:
        raise
    except tlspin.CertChanged:
        raise CheckFailed("cert_changed", tlspin.CHANGED) from None
    except (OSError, imaplib.IMAP4.error) as exc:
        raise _connection_failed(exc, host, port) from None


NO_SIGN_IN = "This server sends without sign-in."


def _smtp(server: dict, username: str, password: str, pin: str | None = None) -> bool:
    """True when the server signed us in, False when it offers no sign-in at all (then none is
    needed, the way a local relay works)."""
    host, port, security = server["host"], server["port"], server["security"]
    context = tlspin.context(pin)
    try:
        if security == "tls":
            conn = smtplib.SMTP_SSL(host, port, timeout=CHECK_SECONDS, context=context)
        else:
            conn = smtplib.SMTP(host, port, timeout=CHECK_SECONDS)
            if security == "starttls":
                try:
                    conn.starttls(context=context)
                except BaseException:
                    with suppress(Exception):
                        conn.close()  # a failed STARTTLS must not leave the socket open
                    raise
        try:
            if security != "none":
                tlspin.check(conn.sock, pin)
            conn.ehlo_or_helo_if_needed()
            if not conn.has_extn("auth"):
                return False
            conn.login(username, password)
            return True
        except smtplib.SMTPAuthenticationError as exc:
            raise _refused(exc.smtp_error) from None
        except smtplib.SMTPNotSupportedError:
            raise CheckFailed(
                "auth_failed",
                f"{host}:{port} doesn't accept a sign-in on this connection. "
                "Check the security setting.",
            ) from None
        finally:
            try:
                conn.quit()
            except (OSError, smtplib.SMTPException):
                pass
    except CheckFailed:
        raise
    except tlspin.CertChanged:
        raise CheckFailed("cert_changed", tlspin.CHANGED) from None
    except (OSError, smtplib.SMTPException) as exc:
        raise _connection_failed(exc, host, port) from None


async def check_imap(server: dict, username: str, password: str, pin: str | None = None) -> None:
    await _allowed(server["host"])
    await asyncio.to_thread(_imap, server, username, password, pin)


async def check_smtp(server: dict, username: str, password: str, pin: str | None = None) -> bool:
    await _allowed(server["host"])
    return await asyncio.to_thread(_smtp, server, username, password, pin)


async def fetch_fingerprint(protocol: str, server: dict) -> str:
    host, port = server["host"], server["port"]
    await _allowed(host)
    try:
        return await asyncio.to_thread(
            tlspin.fetch, protocol, host, port, server["security"], CHECK_SECONDS
        )
    except (OSError, imaplib.IMAP4.error, smtplib.SMTPException) as exc:
        raise _connection_failed(exc, host, port) from None


async def check_caldav(http: httpx.AsyncClient, url: str, username: str, password: str) -> None:
    host = httpx.URL(url).host
    await _allowed(host)
    try:
        answer = await http.request(
            "PROPFIND",
            url,
            auth=(username, password),
            headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
            content=_PROPFIND,
            timeout=CHECK_SECONDS,
            follow_redirects=False,  # a redirect could lead past the https rule
        )
    except httpx.ConnectError as exc:
        if "SSL" in str(exc) or "CERTIFICATE" in str(exc).upper():
            raise CheckFailed(
                "tls_failed", f"Couldn't make a secure connection to {host}."
            ) from None
        raise CheckFailed(
            "unreachable", f"Couldn't reach {host}." + blocked_hosts.loopback_hint(host)
        ) from None
    except httpx.HTTPError:
        raise CheckFailed(
            "unreachable", f"Couldn't reach {host}." + blocked_hosts.loopback_hint(host)
        ) from None
    if answer.status_code in (401, 403):
        raise CheckFailed("auth_failed", AUTH_FAILED)
    if answer.is_redirect:
        raise CheckFailed(
            "bad_server", f"{host} sends this address elsewhere. Use the address it points to."
        )
    if answer.status_code not in (200, 207):
        raise CheckFailed(
            "bad_server",
            f"{host} doesn't answer as a CalDAV server ({answer.status_code}). Check the address.",
        )
