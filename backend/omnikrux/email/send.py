"""Sending a saved draft: audit first, then the hub's credentials, then `omnikrux.mailsend`."""

import logging
import re
from email.utils import getaddresses

from omnikrux.email import audit, senders
from omnikrux.email.mail import parse
from omnikrux.mailsend import MailSendError, send_mail

log = logging.getLogger(__name__)


def for_people(message: str, address: str) -> str:
    """The server's host and port stay in the log: a person reads the mailbox instead."""
    return re.sub(r"\s(at|to)\s[^\s:]+:\d+", f" for {address}", message)


class NoRecipient(Exception):
    pass


class SendBusy(Exception):
    """This draft is being sent by another call right now."""


_sending: set[tuple[str, str]] = set()  # (account, draft) being sent: a second call is refused


async def send_draft(
    state, account_id: str, draft_id: str, *, actor: str, thread_id: str | None = None
) -> bool:
    key = (account_id, draft_id)
    if key in _sending:
        raise SendBusy
    _sending.add(key)
    try:
        return await _send(state, account_id, draft_id, actor, thread_id)
    finally:
        _sending.discard(key)


async def _send(state, account_id: str, draft_id: str, actor: str, thread_id) -> bool:
    """Sends the draft exactly as saved (the scheduler uses this too). Raises `NoRecipient`,
    `audit.AuditUnavailable`, `MailSendError`, `ProviderError` or `AccountProblem`; on any of
    them nothing went out and the draft is still on the provider. Returns False when the mail
    went out but no copy could be filed in the account's Sent folder. The sent mail shows in its
    conversation at once (`thread_id`: the conversation it answers, for a stand-in)."""
    creds = await state.accounts.creds(account_id, "mail.read")
    raw = await state.sync.use(account_id, lambda p: p.draft(draft_id))
    message = parse(raw)
    heads = [str(message[h]) for h in ("To", "Cc", "Bcc") if message[h]]
    count = sum(1 for _, address in getaddresses(heads) if address)
    if count == 0:
        raise NoRecipient
    # every address the mail says it is from (From and Sender, even a draft made elsewhere) must
    # be one of the account's right now: the list may have changed since the draft was saved
    said = [
        a for h in ("From", "Sender") for _, a in getaddresses(message.get_all(h, [])) if a
    ] or [creds["address"]]
    if len(message.get_all("From", [])) > 1 or len(said) > 2:
        raise senders.SenderNotYours
    used = said[0].lower()
    for one in said:
        await senders.check(
            state, account_id, creds["provider"], creds["address"], creds.get("name", ""), one
        )
    record = await audit.record(
        state,
        actor,
        "mail_send",
        "mail",
        None,
        {"account": creds["address"], "recipients": count, "from": used},
    )
    try:
        for attempt in (1, 2):
            send_creds = await state.accounts.creds(account_id, "mail.send")
            try:
                await send_mail(send_creds, message, endpoints=state.endpoints.mail)
                break
            except MailSendError as error:
                if error.code == "auth_failed" and send_creds["kind"] == "oauth" and attempt == 1:
                    state.accounts.reject(account_id)
                    continue
                log.warning("A mail could not be sent from %s: %s", creds["address"], error.message)
                message = for_people(error.message, creds["address"])
                raise MailSendError(error.code, message) from None
    except BaseException as error:
        await audit.finish_state(state, record, False, getattr(error, "message", None))
        raise
    try:
        await audit.finish_state(state, record, True)
    except Exception:  # noqa: BLE001 (the mail is out; nothing after it may fail the send)
        log.warning("The mail went out but its audit record could not be closed")
    kept = True
    filed = None
    if send_creds["kind"] == "password":
        # an SMTP send leaves no copy behind; Microsoft and Google keep their own
        try:
            filed = await state.sync.use(account_id, lambda p: p.save_sent(message))
        except Exception:  # noqa: BLE001 (the mail is already out; nothing here may fail the send)
            kept = False
            log.warning("The mail went out but could not be filed in Sent")
    try:
        await state.sync.show_sent(account_id, raw, filed, stand_in=draft_id, thread_id=thread_id)
    except Exception:  # noqa: BLE001 (only the early view; the next sync shows the copy)
        log.warning("The sent mail could not be shown before the next sync")
    try:
        await state.sync.use(account_id, lambda p: p.delete_draft(draft_id))
    except Exception:  # noqa: BLE001 (a leftover draft is better than a second send)
        log.warning("The mail went out but its draft could not be removed")
    try:
        state.sync.refresh(account_id)
    except Exception:  # noqa: BLE001
        log.warning("The mail went out but the account could not be refreshed")
    return kept
