"""Trusting one certificate by its SHA-256 fingerprint (Proton Mail Bridge)."""

import hashlib
import ssl
from email.message import EmailMessage

import pytest

from omnikrux import tlspin
from omnikrux.hub.accounts.checks import CheckFailed, check_smtp, fetch_fingerprint
from omnikrux.mailsend import MailSendError, send_mail
from tests.monitoring.fake_receivers import serve_fake_smtp
from tests.monitoring.fakes import make_tls_material

TLS = make_tls_material()
PIN = hashlib.sha256(ssl.PEM_cert_to_DER_cert(TLS.server_cert_pem)).hexdigest()
OTHER = "0" * 64


def _mail() -> EmailMessage:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = "a@b.test", "c@d.test", "Hi"
    message.set_content("Hi")
    return message


def _creds(port: int, pin: str | None) -> dict:
    creds = {
        "kind": "password",
        "username": "ana",
        "password": "pw",
        "smtp": {"host": "127.0.0.1", "port": port, "security": "starttls"}
        | ({"fingerprint": pin} if pin else {}),
    }
    return creds


async def _server():
    manager = serve_fake_smtp(TLS)
    smtp = await manager.__aenter__()
    smtp.user, smtp.password = "ana", "pw"
    return manager, smtp


async def test_confirmed_certificate_connects_for_check_and_send():
    manager, smtp = await _server()
    try:
        await check_smtp(_creds(smtp.port, PIN)["smtp"], "ana", "pw", PIN)
        await send_mail(_creds(smtp.port, PIN), _mail())
        assert len(smtp.messages) == 1
    finally:
        await manager.__aexit__(None, None, None)


async def test_a_different_certificate_is_refused_before_the_password_goes_out():
    manager, smtp = await _server()
    try:
        with pytest.raises(CheckFailed) as failed:
            await check_smtp(_creds(smtp.port, OTHER)["smtp"], "ana", "pw", OTHER)
        assert failed.value.code == "cert_changed" and failed.value.message == tlspin.CHANGED
        with pytest.raises(MailSendError) as sent:
            await send_mail(_creds(smtp.port, OTHER), _mail())
        assert sent.value.message == tlspin.CHANGED
        assert smtp.messages == []
    finally:
        await manager.__aexit__(None, None, None)


async def test_no_fingerprint_means_normal_verification():
    manager, smtp = await _server()
    try:
        with pytest.raises(CheckFailed) as failed:
            await check_smtp(_creds(smtp.port, None)["smtp"], "ana", "pw")
        assert failed.value.code == "tls_failed"
        with pytest.raises(MailSendError):
            await send_mail(_creds(smtp.port, None), _mail())
    finally:
        await manager.__aexit__(None, None, None)


async def test_the_presented_fingerprint_can_be_read_without_credentials():
    manager, smtp = await _server()
    try:
        server = {"host": "127.0.0.1", "port": smtp.port, "security": "starttls"}
        assert await fetch_fingerprint("smtp", server) == PIN
    finally:
        await manager.__aexit__(None, None, None)


def test_fingerprints_are_normalized():
    colons = ":".join(PIN[i : i + 2].upper() for i in range(0, 64, 2))
    assert tlspin.normalize(colons) == PIN
    assert tlspin.normalize("abc") is None
