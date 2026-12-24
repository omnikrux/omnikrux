"""Sending one mail through an account the hub lent: Microsoft Graph, the Gmail API, or SMTP.
Shared by the hub (the Email channel) and the Email app; `creds` is exactly a credentials answer
of `POST /internal/accounts/{id}/credentials`. Errors never carry an address or a secret."""

import asyncio
import base64
import contextlib
import re
import smtplib
import ssl
from dataclasses import dataclass
from email import policy
from email.message import EmailMessage

import httpx

from omnikrux import blocked_hosts, tlspin

SEND_SECONDS = 30
_ADDRESS = re.compile(r"[^\s<>@,;:\"']+@[^\s<>@,;:\"']+")
_TITLES = {"microsoft": "Microsoft", "google": "Google"}


@dataclass(frozen=True)
class MailEndpoints:
    graph: str = "https://graph.microsoft.com/v1.0"
    gmail: str = "https://gmail.googleapis.com/gmail/v1"


DEFAULT = MailEndpoints()


@dataclass(frozen=True)
class SentMail:
    provider_id: str | None
    refused: tuple[str, ...] = ()  # SMTP only: recipients the server refused while others got it


class MailSendError(Exception):
    """`code` is `auth_failed`, `rejected`, `unreachable`, `too_large` or `unsure` (the mail may be
    out: the server did not say, so it is never sent again on its own)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def scrubbed(text: str) -> str:
    """A server's short reason, on one line, with every mail address taken out."""
    return _ADDRESS.sub("(address)", " ".join(text.split()))[:200]


async def send_mail(
    creds: dict,
    message: EmailMessage,
    *,
    http: httpx.AsyncClient | None = None,
    endpoints: MailEndpoints = DEFAULT,
) -> SentMail:
    if creds.get("kind") == "oauth":
        client = http or httpx.AsyncClient(trust_env=False)
        try:
            return await _api(client, creds, message, endpoints)
        finally:
            if http is None:
                await client.aclose()
    if creds.get("kind") == "password" and "smtp" in creds:
        host, port = creds["smtp"]["host"], creds["smtp"]["port"]
        try:  # checked again and pinned at send time: the name may have moved
            addresses = await blocked_hosts.pinned(host)
        except blocked_hosts.Blocked:
            raise MailSendError("rejected", blocked_hosts.REFUSED) from None
        except OSError:
            raise MailSendError(
                "unreachable", f"Couldn't reach the mail server at {host}:{port}."
            ) from None
        return await asyncio.to_thread(_smtp, creds, message, addresses)
    raise ValueError("these credentials can't send mail")


async def _api(
    http: httpx.AsyncClient, creds: dict, message: EmailMessage, endpoints: MailEndpoints
) -> SentMail:
    provider = creds["provider"]
    title = _TITLES.get(provider, provider)
    raw = message.as_bytes(policy=policy.SMTP)
    headers = {"Authorization": f"Bearer {creds['access_token']}"}
    try:
        if provider == "microsoft":
            answer = await http.post(
                f"{endpoints.graph}/me/sendMail",
                content=base64.b64encode(raw),
                headers=headers | {"Content-Type": "text/plain"},
                timeout=SEND_SECONDS,
            )
        else:
            answer = await http.post(
                f"{endpoints.gmail}/users/me/messages/send",
                json={"raw": base64.urlsafe_b64encode(raw).decode()},
                headers=headers,
                timeout=SEND_SECONDS,
            )
    except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
        raise MailSendError("unreachable", f"Couldn't reach {title} to send the mail.") from None
    except httpx.HTTPError:  # the mail may have been taken before the answer broke
        raise _unsure(title) from None
    status = answer.status_code
    if status in (401, 403):
        raise MailSendError("auth_failed", f"{title} refused the sign-in for sending mail.")
    if status == 413:
        raise MailSendError("too_large", f"The mail is too large for {title}.")
    if status in (502, 504):  # a gateway that did not hear back: the send may have happened
        raise _unsure(title)
    if status >= 500:
        raise MailSendError("unreachable", f"{title} couldn't send the mail just now ({status}).")
    if status >= 300:
        raise MailSendError("rejected", f"{title} refused the mail ({status}{_reason(answer)}).")
    if provider == "microsoft":
        return SentMail(None)
    try:
        sent_id = answer.json().get("id")
    except (ValueError, AttributeError):
        sent_id = None
    return SentMail(sent_id if isinstance(sent_id, str) else None)


def _unsure(title: str) -> MailSendError:
    return MailSendError(
        "unsure",
        f"The mail may have gone out, but {title} did not confirm it. "
        "Check Sent before you send it again.",
    )


def _reason(answer: httpx.Response) -> str:
    try:
        error = answer.json().get("error")
        text = error.get("message") if isinstance(error, dict) else error
    except (ValueError, AttributeError):
        return ""
    return f": {scrubbed(text)}" if isinstance(text, str) and text else ""


def refused(code: int, text: bytes | str) -> MailSendError:
    """What an SMTP refusal means; 552 (and 5.3.4) is a mail too large."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    if code == 552 or "5.3.4" in text:
        return MailSendError("too_large", "The mail is too large for the mail server.")
    return MailSendError("rejected", f"The mail server refused the mail: {code} {scrubbed(text)}")


class _Pinned:
    """Connects to the addresses checked before the call, in turn; smtplib keeps the name for TLS."""

    def __init__(self, addresses: list[str], *args, **kwargs) -> None:
        self._addresses = addresses
        super().__init__(*args, **kwargs)

    def _get_socket(self, host, port, timeout):
        for address in self._addresses[:-1]:
            try:
                return super()._get_socket(address, port, timeout)
            except OSError:
                pass
        return super()._get_socket(self._addresses[-1], port, timeout)

    handed = False  # DATA was sent: from here the server may have the whole mail

    def data(self, msg):
        self.handed = True
        return super().data(msg)


class _SMTP(_Pinned, smtplib.SMTP):
    pass


class _SMTPSSL(_Pinned, smtplib.SMTP_SSL):
    pass


def _smtp(creds: dict, message: EmailMessage, addresses: list[str]) -> SentMail:
    server = creds["smtp"]
    host, port, security = server["host"], server["port"], server["security"]
    pin = server.get("fingerprint")
    context = tlspin.context(pin)
    conn = None
    try:
        if security == "tls":
            conn = _SMTPSSL(addresses, host, port, timeout=SEND_SECONDS, context=context)
        else:
            conn = _SMTP(addresses, host, port, timeout=SEND_SECONDS)
        try:
            if security == "starttls":
                conn.starttls(context=context)
            if security != "none":
                tlspin.check(conn.sock, pin)
            conn.ehlo_or_helo_if_needed()
            if conn.has_extn("auth"):  # a relay with no sign-in takes the mail as it is
                conn.login(creds["username"], creds["password"])
            refused_some = conn.send_message(message)
        finally:  # a bad answer to QUIT must not change what the send itself said
            with contextlib.suppress(OSError, smtplib.SMTPException):
                conn.quit()
            conn.close()
    except smtplib.SMTPAuthenticationError:
        raise MailSendError(
            "auth_failed", "The mail server refused the user name or password."
        ) from None
    except smtplib.SMTPRecipientsRefused as exc:
        code, text = next(iter(exc.recipients.values()))
        raise refused(code, text) from None
    except (smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as exc:
        raise refused(exc.smtp_code, exc.smtp_error) from None
    except tlspin.CertChanged:
        raise MailSendError("unreachable", tlspin.CHANGED) from None
    except ssl.SSLError:
        if getattr(conn, "handed", False):
            raise _unsure("the mail server") from None
        raise MailSendError(
            "unreachable", f"Couldn't make a secure connection to {host}:{port}."
        ) from None
    except smtplib.SMTPNotSupportedError:
        raise MailSendError(
            "rejected", "The mail server can't take an address with these letters."
        ) from None
    except (OSError, smtplib.SMTPException):
        if getattr(conn, "handed", False):
            raise _unsure("the mail server") from None
        raise MailSendError(
            "unreachable", f"Couldn't reach the mail server at {host}:{port}."
        ) from None
    return SentMail(message.get("Message-ID"), tuple(refused_some))
