"""Email's IMAP connection honours the pinned certificate the hub lends (Proton Mail Bridge)."""

import ssl

import pytest

from omnikrux.email.providers.imapclient import ImapConnection, ImapError
from tests.hub.test_password_accounts import PIN, TLS, fake_imap
from tests.monitoring.fakes import _server_ssl


async def _open(port: int, pin: str | None) -> None:
    conn = ImapConnection("127.0.0.1", port, "starttls", pin)
    try:
        await conn.open("ana", "right-pass")
    finally:
        await conn.close()


async def test_the_confirmed_certificate_connects_and_another_is_refused():
    with _server_ssl(TLS, require_client_cert=False) as context, fake_imap(context) as imap:
        port = imap.server_address[1]
        await _open(port, PIN)
        with pytest.raises(ImapError) as refused:
            await _open(port, "0" * 64)
        assert refused.value.text == "certificate"
        assert imap.logins == ["ana"]  # the wrong pin never got as far as the password
        with pytest.raises(ssl.SSLError):
            await _open(port, None)  # no pin: normal verification, a self-signed cert fails
