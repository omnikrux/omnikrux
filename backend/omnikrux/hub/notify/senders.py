"""What each kind of channel sends, and how. Only the title, the time and the link leave the hub;
a failure is said in plain words that never carry a secret (no address, no answer body)."""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime
from email.header import Header
from email.message import EmailMessage
from email.utils import make_msgid
from urllib.parse import quote
from uuid import uuid4

import httpx

from omnikrux import blocked_hosts
from omnikrux.mailsend import SEND_SECONDS as MAIL_SEND_SECONDS
from omnikrux.mailsend import MailSendError, send_mail

# httpx logs every request line at INFO; a Telegram address holds the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
SEND_SECONDS = 10.0
MAIL_SECONDS = MAIL_SEND_SECONDS + 5  # a mail still going out is not reported failed


class DeliveryFailed(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Outgoing:
    app: str
    title: str  # already with " (late)" when late
    when: datetime | None
    link: str | None  # absolute, built from the public address
    level: str
    late: bool
    sent_at: datetime

    @property
    def when_text(self) -> str | None:
        # shortcut: UTC in outside messages, use the user's zone when logins bring a profile
        if self.when is None:
            return None
        return f"{self.when:%a} {self.when.day} {self.when:%b}, {self.when:%H:%M} UTC"


def _iso(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def slack_text(text: str) -> str:
    """Slack reads & < > in mrkdwn (a mention or a link); a title from outside can't use them."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def teams_text(text: str) -> str:
    """Teams, Discord and Mattermost read markdown: a title can't make links, images, bold or mentions."""

    def esc(part: str) -> str:
        return re.sub(r"[\\`*_{}\[\]()<>#+!|~@-]", lambda m: "\\" + m.group(), part)

    # Monitoring ends a title with its rule's instructions link: kept whole, an escaped link would not open
    m = re.search(r" Instructions: (https?://[\w./:?=&%#~+,;-]+)((?: \(late\))?)\Z", text)
    if m:
        return esc(text[: m.start()]) + " Instructions: " + m.group(1) + esc(m.group(2))
    return esc(text)


def slack_payload(out: Outgoing) -> dict:
    title = slack_text(out.title)
    text = f"{title}, {out.when_text}" if out.when_text else title
    lines = f"*{title}*" + (f"\n{out.when_text}" if out.when_text else "")
    blocks: list[dict] = [{"type": "section", "text": {"type": "mrkdwn", "text": lines}}]
    if out.link:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "Open in OmniKrux"},
                        "url": out.link,
                    }
                ],
            }
        )
    return {"text": text, "blocks": blocks}


def teams_payload(out: Outgoing) -> dict:
    body = [
        {
            "type": "TextBlock",
            "text": teams_text(out.title),
            "weight": "Bolder",
            "size": "Medium",
            "wrap": True,
        }
    ]
    if out.when_text:
        body.append({"type": "TextBlock", "text": out.when_text, "wrap": True})
    card: dict = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
    }
    if out.link:
        card["actions"] = [{"type": "Action.OpenUrl", "title": "Open in OmniKrux", "url": out.link}]
    return {
        "type": "message",
        "attachments": [
            {"contentType": "application/vnd.microsoft.card.adaptive", "content": card}
        ],
    }


def webhook_payload(out: Outgoing) -> dict:
    return {
        "app": out.app,
        "title": out.title,
        "when": _iso(out.when),
        "link": out.link,
        "level": out.level,
        "late": out.late,
        "sent_at": _iso(out.sent_at),
    }


def _header(text: str) -> str:
    """HTTP headers are latin-1; ntfy reads RFC 2047 for anything else."""
    text = " ".join(text.split())  # a header holds one line
    return (
        text if text.isascii() else Header(text, "utf-8").encode(maxlinelen=0)
    )  # one line: a header never folds


def ntfy_request(
    server: str, topic: str, token: str | None, out: Outgoing
) -> tuple[str, dict, str]:
    headers = {"Title": _header(out.title)}
    if out.link:
        headers["Click"] = out.link
    if out.level in ("warning", "critical"):
        headers["Priority"] = "high"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return f"{server}/{topic}", headers, out.when_text or out.title


def email_message(sender: str, to: str, out: Outgoing) -> EmailMessage:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = out.title
    message["Message-ID"] = make_msgid(domain=sender.rsplit("@", 1)[-1])
    message.set_content("\n".join(line for line in (out.when_text, out.link) if line) + "\n")
    return message


async def _post(http: httpx.AsyncClient, url: str, method: str = "POST", **options) -> None:
    if await blocked_hosts.is_blocked(httpx.URL(url).host):
        raise DeliveryFailed(blocked_hosts.REFUSED)
    try:  # redirects are never followed; no reason below ever carries the url (a token is in it)
        answer = await http.request(
            method, url, timeout=SEND_SECONDS, follow_redirects=False, **options
        )
    except httpx.TimeoutException:
        raise DeliveryFailed("Timed out") from None
    except httpx.HTTPError:
        raise DeliveryFailed("The receiver could not be reached.") from None
    if not 200 <= answer.status_code < 300:
        raise DeliveryFailed(f"The receiver answered {answer.status_code}.")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def chat_text(out: Outgoing, limit: int = 4096) -> str:
    """Title, time and link in one text of at most `limit`: the title is cut, the link never."""
    text = f"{out.title}, {out.when_text}" if out.when_text else out.title
    if not out.link:
        return _cut(text, limit)
    return _cut(text, limit - len(out.link) - 1) + "\n" + out.link


def matrix_request(settings: dict, token: str, out: Outgoing) -> tuple[str, dict, dict]:
    room = quote(settings["room"], safe="")
    url = f"{settings['server']}/_matrix/client/v3/rooms/{room}/send/m.room.message/{uuid4().hex}"
    body = {"msgtype": "m.text", "body": chat_text(out), "m.mentions": {}}  # no @room ping
    return url, {"Authorization": f"Bearer {token}"}, body


Lend = Callable[[str], Awaitable[dict]]


async def deliver(
    kind: str, settings: dict, secret: dict, out: Outgoing, http: httpx.AsyncClient, lend: Lend
) -> None:
    """Deliver once, within SEND_SECONDS (a mail: MAIL_SECONDS); DeliveryFailed with a plain
    reason otherwise."""
    seconds = MAIL_SECONDS if kind == "email" else SEND_SECONDS
    try:
        await asyncio.wait_for(_deliver(kind, settings, secret, out, http, lend), seconds)
    except TimeoutError:
        raise DeliveryFailed("Timed out") from None


async def _deliver(
    kind: str, settings: dict, secret: dict, out: Outgoing, http: httpx.AsyncClient, lend: Lend
) -> None:
    if kind == "slack":
        await _post(http, secret["webhook_url"], json=slack_payload(out))
    elif kind == "teams":
        await _post(http, secret["webhook_url"], json=teams_payload(out))
    elif kind == "webhook":
        headers = (
            {"Authorization": f"Bearer {secret['bearer_token']}"}
            if secret.get("bearer_token")
            else {}
        )
        await _post(http, secret["url"], json=webhook_payload(out), headers=headers)
    elif kind == "discord":  # no mention is ever parsed: a title can't ping a server
        safe = replace(out, title=teams_text(out.title))
        body = {"content": chat_text(safe, 2000), "allowed_mentions": {"parse": []}}
        await _post(http, secret["webhook_url"], json=body)
    elif kind == "mattermost":
        safe = replace(out, title=teams_text(out.title).replace("@", "@\u200b"))  # no @channel ping
        text = chat_text(safe)
        await _post(http, secret["webhook_url"], json={"text": text})
    elif kind == "telegram":
        url = f"https://api.telegram.org/bot{secret['token']}/sendMessage"
        body = {"chat_id": settings["chat_id"], "text": chat_text(out, 4096)}
        await _post(http, url, json=body)
    elif kind == "matrix":
        url, headers, body = matrix_request(settings, secret["token"], out)
        await _post(http, url, "PUT", headers=headers, json=body)
    elif kind == "ntfy":
        url, headers, body = ntfy_request(
            settings["server"], settings["topic"], secret.get("token"), out
        )
        await _post(http, url, content=body.encode(), headers=headers)
    elif kind == "email":
        creds = await lend(settings["account_id"])
        try:
            await send_mail(creds, email_message(creds["address"], settings["to"], out), http=http)
        except MailSendError as exc:
            raise DeliveryFailed(exc.message) from None
