"""Trusting exactly one certificate (Proton Mail Bridge's own self-signed one) by its SHA-256
fingerprint. Without a fingerprint, TLS is checked normally; checks are never turned off."""

import hashlib
import hmac
import imaplib
import re
import smtplib
import socket
import ssl

CHANGED = "Proton Mail Bridge's certificate changed. Check it and confirm again in Settings."
_HEX = re.compile(r"[0-9a-f]{64}")


class CertChanged(Exception):
    """The server's certificate is not the one the account pinned."""


def normalize(text: str) -> str | None:
    """64 lowercase hex characters from `AB:CD:...` or plain hex; None when it is not one."""
    flat = text.replace(":", "").replace(" ", "").lower()
    return flat if _HEX.fullmatch(flat) else None


def context(pin: str | None) -> ssl.SSLContext:
    """Normal verification, or (with a pin) no chain check here and `check` after the handshake."""
    if pin is None:
        return ssl.create_default_context()
    pinned = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    pinned.check_hostname = False
    pinned.verify_mode = ssl.CERT_NONE
    return pinned


def fingerprint(sock: ssl.SSLSocket) -> str:
    return hashlib.sha256(sock.getpeercert(binary_form=True) or b"").hexdigest()


def check(sock: socket.socket, pin: str | None) -> None:
    """Call after the handshake and before any password goes out."""
    if pin is not None and not hmac.compare_digest(fingerprint(sock), pin):  # type: ignore[arg-type]
        raise CertChanged(CHANGED)


def fetch(protocol: str, host: str, port: int, security: str, seconds: float) -> str:
    """The fingerprint of the certificate a server presents. No credentials are sent."""
    context_ = context("any")  # unverified on purpose: the user confirms the fingerprint
    if security == "tls":
        with (
            socket.create_connection((host, port), seconds) as raw,
            context_.wrap_socket(raw, server_hostname=host) as tls,
        ):
            return fingerprint(tls)
    if security != "starttls":
        raise ValueError("a plain connection has no certificate")
    if protocol == "imap":
        conn = imaplib.IMAP4(host, port, timeout=seconds)
        try:
            conn.starttls(ssl_context=context_)
            return fingerprint(conn.sock)
        finally:
            _quiet(conn.logout)
    smtp = smtplib.SMTP(host, port, timeout=seconds)
    try:
        smtp.starttls(context=context_)
        return fingerprint(smtp.sock)
    finally:
        _quiet(smtp.close)


def _quiet(call) -> None:
    try:
        call()
    except (OSError, imaplib.IMAP4.error, smtplib.SMTPException):
        pass
