"""A failed STARTTLS in a connection check closes the socket it opened (CA-63)."""

import imaplib
import smtplib
import ssl

import pytest

from omnikrux.hub.accounts import checks

SERVER = {"host": "mail.example.org", "port": 587, "security": "starttls"}


def test_smtp_starttls_failure_closes_the_connection(monkeypatch):
    closed = []

    class Conn:
        def __init__(self, *args, **kwargs):
            pass

        def starttls(self, **kwargs):
            raise ssl.SSLError("bad")

        def close(self):
            closed.append(1)

    monkeypatch.setattr(smtplib, "SMTP", Conn)
    with pytest.raises(checks.CheckFailed):
        checks._smtp(SERVER, "a", "b")
    assert closed


def test_imap_starttls_failure_closes_the_connection(monkeypatch):
    closed = []

    class Conn:
        def __init__(self, *args, **kwargs):
            pass

        def starttls(self, **kwargs):
            raise imaplib.IMAP4.error("bad")

        def shutdown(self):
            closed.append(1)

    monkeypatch.setattr(imaplib, "IMAP4", type("IMAP4", (Conn,), {"error": imaplib.IMAP4.error}))
    with pytest.raises(checks.CheckFailed):
        checks._imap(SERVER, "a", "b")
    assert closed
