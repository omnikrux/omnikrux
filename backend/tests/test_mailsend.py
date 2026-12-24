"""Sending one mail through a lent account: Graph, Gmail, SMTP."""

import base64
import json
import smtplib
from email.message import EmailMessage
from email.utils import make_msgid

import httpx
import pytest

from omnikrux.mailsend import MailEndpoints, MailSendError, SentMail, refused, send_mail
from tests.monitoring.fake_receivers import serve_fake_smtp

ENDPOINTS = MailEndpoints(graph="https://graph.test/v1.0", gmail="https://gmail.test/gmail/v1")


def _message() -> EmailMessage:
    message = EmailMessage()
    message["From"] = "ana@example.com"
    message["To"] = "bob@example.com"
    message["Subject"] = "Hello"
    message["Message-ID"] = make_msgid(domain="example.com")
    message.set_content("Hi Bob")
    return message


def _oauth(provider: str) -> dict:
    return {
        "kind": "oauth",
        "provider": provider,
        "access_token": "at-1",
        "expires_at": "2026-12-02T14:32:10Z",
        "address": "ana@example.com",
    }


def _client(answer) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer(request)

    return httpx.AsyncClient(transport=httpx.MockTransport(handle)), seen


async def test_microsoft_graph():
    http, seen = _client(lambda request: httpx.Response(202))
    message = _message()
    sent = await send_mail(_oauth("microsoft"), message, http=http, endpoints=ENDPOINTS)
    assert sent == SentMail(None)
    (request,) = seen
    assert str(request.url) == "https://graph.test/v1.0/me/sendMail"
    assert request.headers["content-type"] == "text/plain"
    assert request.headers["authorization"] == "Bearer at-1"
    mime = base64.b64decode(request.content)
    assert message["Message-ID"].encode() in mime and b"Hi Bob" in mime


async def test_gmail():
    http, seen = _client(lambda request: httpx.Response(200, json={"id": "18c1", "threadId": "t"}))
    sent = await send_mail(_oauth("google"), _message(), http=http, endpoints=ENDPOINTS)
    assert sent == SentMail("18c1")
    (request,) = seen
    assert str(request.url) == "https://gmail.test/gmail/v1/users/me/messages/send"
    raw = json.loads(request.content)["raw"]
    assert b"Subject: Hello" in base64.urlsafe_b64decode(raw)


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (401, "auth_failed"),
        (403, "auth_failed"),
        (413, "too_large"),
        (500, "unreachable"),
        (503, "unreachable"),
        (502, "unsure"),
        (504, "unsure"),
    ],
)
async def test_api_errors(status, code):
    http, _ = _client(lambda request: httpx.Response(status))
    with pytest.raises(MailSendError) as caught:
        await send_mail(_oauth("microsoft"), _message(), http=http, endpoints=ENDPOINTS)
    assert caught.value.code == code


async def test_api_rejection_scrubbed():
    body = {"error": {"code": "ErrorInvalidRecipients", "message": "Bad recipient bob@x.com."}}
    http, _ = _client(lambda request: httpx.Response(400, json=body))
    with pytest.raises(MailSendError) as caught:
        await send_mail(_oauth("microsoft"), _message(), http=http, endpoints=ENDPOINTS)
    assert caught.value.code == "rejected"
    assert "bob@x.com" not in caught.value.message
    assert caught.value.message == "Microsoft refused the mail (400: Bad recipient (address))."


def _password(port: int) -> dict:
    return {
        "kind": "password",
        "provider": "imap",
        "address": "ana@example.com",
        "username": "user",
        "password": "password",
        "imap": {"host": "127.0.0.1", "port": 1, "security": "none"},
        "smtp": {"host": "127.0.0.1", "port": port, "security": "none"},
    }


async def test_smtp_sends_with_login():
    async with serve_fake_smtp() as smtp:
        smtp.require_auth = True
        message = _message()
        sent = await send_mail(_password(smtp.port), message)
    assert sent.provider_id == message["Message-ID"]
    (mail,) = smtp.messages
    assert mail.recipients == ["bob@example.com"]
    assert message["Message-ID"].encode() in mail.data


async def test_smtp_without_sign_in_sends_without_login():
    async with serve_fake_smtp() as smtp:
        smtp.offer_auth = False
        await send_mail(_password(smtp.port), _message())
    assert len(smtp.messages) == 1


async def test_smtp_wrong_password():
    async with serve_fake_smtp() as smtp:
        smtp.reject_auth = True
        with pytest.raises(MailSendError) as caught:
            await send_mail(_password(smtp.port), _message())
    assert caught.value.code == "auth_failed"
    assert caught.value.message == "The mail server refused the user name or password."


async def test_smtp_rejection_scrubbed():
    async with serve_fake_smtp() as smtp:
        smtp.reject_rcpt = "unknown"
        message = _message()
        message.replace_header("To", "bob@x.com")
        with pytest.raises(MailSendError) as caught:
            await send_mail(_password(smtp.port), message)
    assert caught.value.code == "rejected"
    assert "bob@x.com" not in caught.value.message
    assert caught.value.message.startswith("The mail server refused the mail: 550 5.1.1")


def test_smtp_too_large():
    assert refused(552, b"5.3.4 Message size exceeds fixed limit").code == "too_large"
    error = smtplib.SMTPDataError(552, b"too big")
    assert refused(error.smtp_code, error.smtp_error).code == "too_large"


async def test_smtp_unreachable():
    with pytest.raises(MailSendError) as caught:
        await send_mail(_password(1), _message())
    assert caught.value.code == "unreachable"
    assert caught.value.message == "Couldn't reach the mail server at 127.0.0.1:1."


async def test_smtp_connects_to_the_address_that_was_checked(monkeypatch):
    from omnikrux import blocked_hosts

    calls = []

    async def lookup(
        host,
    ):  # a second lookup through here would get metadata; a real one, the guard
        calls.append(host)
        return ["127.0.0.1"] if len(calls) == 1 else ["169.254.169.254"]

    monkeypatch.setattr(blocked_hosts, "_addresses", lookup)
    async with serve_fake_smtp() as smtp:
        creds = _password(smtp.port)
        creds["smtp"]["host"] = "smtp.rebind.test"  # the test network guard refuses a real lookup
        await send_mail(creds, _message())
    assert len(smtp.messages) == 1
    assert calls == ["smtp.rebind.test"]


async def test_smtp_refuses_a_host_that_now_resolves_to_a_blocked_address(monkeypatch):
    from omnikrux import blocked_hosts

    async def moved(host):
        return ["169.254.169.254"]

    monkeypatch.setattr(blocked_hosts, "_addresses", moved)
    with pytest.raises(MailSendError) as caught:
        await send_mail(_password(1), _message())
    assert (caught.value.code, caught.value.message) == ("rejected", blocked_hosts.REFUSED)


async def test_smtp_keeps_the_name_for_tls():
    from omnikrux.mailsend import _SMTP

    async with serve_fake_smtp() as smtp:

        def opened():
            conn = _SMTP(["::1", "127.0.0.1"], "smtp.rebind.test", smtp.port, timeout=5)
            with conn:
                return conn._host, conn.sock.getpeername()[0]

        import asyncio

        name, peer = await asyncio.to_thread(opened)
    assert (name, peer) == ("smtp.rebind.test", "127.0.0.1")  # starttls checks `_host`


async def test_smtp_that_takes_the_mail_and_goes_quiet_is_unsure(monkeypatch):
    monkeypatch.setattr("omnikrux.mailsend.SEND_SECONDS", 0.5)
    async with serve_fake_smtp() as smtp:
        smtp.never_confirm_data = True
        with pytest.raises(MailSendError) as caught:
            await send_mail(_password(smtp.port), _message())
    assert caught.value.code == "unsure"
    assert "Check Sent" in caught.value.message
    assert len(smtp.messages) == 1


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (httpx.ReadTimeout("slow"), "unsure"),
        (httpx.RemoteProtocolError("cut"), "unsure"),
        (httpx.ConnectError("no route"), "unreachable"),
        (httpx.ConnectTimeout("no route"), "unreachable"),
    ],
)
async def test_api_that_breaks_after_the_request_is_unsure(error, code):
    def broken(request):
        raise error

    http, _ = _client(broken)
    with pytest.raises(MailSendError) as caught:
        await send_mail(_oauth("microsoft"), _message(), http=http, endpoints=ENDPOINTS)
    assert caught.value.code == code


async def test_smtp_that_drops_at_rcpt_is_unreachable_not_unsure(monkeypatch):
    monkeypatch.setattr("omnikrux.mailsend.SEND_SECONDS", 0.3)
    async with serve_fake_smtp() as smtp:
        smtp.stall_rcpt_seconds = 2
        with pytest.raises(MailSendError) as caught:
            await send_mail(_password(smtp.port), _message())
    assert caught.value.code == "unreachable"
    assert not smtp.messages
