"""Sending a saved draft: audit first, then the hub's credentials, then `omnikrux.mailsend`."""

import logging
from email.utils import getaddresses

from omnikrux.email import audit
from omnikrux.email.accounts import AccountProblem
from omnikrux.email.mail import parse
from omnikrux.email.providers import ProviderError
from omnikrux.mailsend import MailSendError, send_mail

log = logging.getLogger(__name__)


class NoRecipient(Exception):
    pass


async def send_draft(
    state, account_id: str, draft_id: str, *, actor: str, thread_id: str | None = None
) -> bool:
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
    record = await audit.record(
        state,
        actor,
        "mail_send",
        "mail",
        None,
        {"account": creds["address"], "recipients": count},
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
                raise
    except BaseException as error:
        await audit.finish_state(state, record, False, getattr(error, "message", None))
        raise
    await audit.finish_state(state, record, True)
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
    except (ProviderError, AccountProblem):
        log.warning("The mail went out but its draft could not be removed")
    state.sync.refresh(account_id)
    return kept
