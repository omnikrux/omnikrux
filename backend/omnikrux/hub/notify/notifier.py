"""Delivery for apps: every notification lands in the bell, and goes out to the channels it names
(or the default) in parallel, once, within SEND_SECONDS each. Each outside delivery is audited."""

import asyncio
import logging
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial

import httpx

from omnikrux.audit.store import AppAuditEntry, AuditLog, AuditUnavailable, no_audit_message
from omnikrux.hub.accounts.service import AccountService, LendError
from omnikrux.hub.notify.channels import BUILTIN, KIND_TITLES, Channel, ChannelStore
from omnikrux.hub.notify.notices import Notices, iso
from omnikrux.hub.notify.senders import DeliveryFailed, Outgoing, deliver

log = logging.getLogger(__name__)
CHANNELS_LINK = "/#/settings/channels"
NOT_SHARED = (
    "The mail account is no longer shared with the person who set up this channel. "
    "Pick another account for it."
)


@dataclass
class NotifyRequest:
    app: str
    title: str
    when: datetime | None = None
    link: str | None = None
    level: str = "info"
    channels: list[str] | None = None
    late: bool = False
    bell_only: bool = False  # stored in the bell, sent to no channel (not even the default)
    account: str | None = None  # about this personal account: in the bell of its people only
    cluster: str | None = None  # where it happened: in the bell of the people whose grant covers it
    namespace: str | None = None
    environment: str | None = None


class Notifier:
    def __init__(
        self,
        channels: ChannelStore,
        notices: Notices,
        accounts: AccountService,
        audit: AuditLog,
        http: httpx.AsyncClient,
    ) -> None:
        self.channels, self.notices = channels, notices
        self._accounts, self._audit, self._http = accounts, audit, http

    async def notify(
        self, req: NotifyRequest, *, base: str, actor: str, to: str | None = None
    ) -> dict:
        """`base` is the public address links are made absolute with; `actor` goes in the log;
        `to` is the address an email channel mails instead of its own (the person on call)."""
        title = f"{req.title} (late)" if req.late else req.title
        notice_id = await self.notices.add(
            req.app,
            title,
            iso(req.when),
            req.link,
            req.level,
            req.account,
            req.cluster,
            req.namespace,
            req.environment,
        )
        if req.bell_only:
            return {"notice_id": notice_id, "results": []}
        ids = list(dict.fromkeys(req.channels or [await self.channels.default_id()]))
        out = Outgoing(
            app=req.app,
            title=title,
            when=req.when.astimezone(UTC) if req.when else None,
            link=f"{base.rstrip('/')}{req.link}" if req.link else None,
            level=req.level,
            late=req.late,
            sent_at=datetime.now(UTC),
        )
        results = await asyncio.gather(*(self._one(cid, out, actor, to) for cid in ids))
        return {"notice_id": notice_id, "results": results}

    async def send(
        self, channel: Channel, secret: dict, out: Outgoing, actor: str, hide: str | None = None
    ) -> str | None:
        """Deliver to one channel, audited; the plain reason it failed, or None.
        `hide` is an address no reason may show (the person on call), not in the audit either."""
        if channel.kind == "omnikrux":
            return None
        try:
            record = await self._audit.begin_app(
                AppAuditEntry(
                    actor=actor,
                    app="hub",
                    action="notify_send",
                    kind="Channel",
                    name=channel.name,
                    details={"app": out.app, "channel_kind": channel.kind},
                )
            )
        except AuditUnavailable as exc:
            return f"Not sent: {no_audit_message(exc)}"
        try:
            lend = partial(self._lend, channel.created_by)
            await deliver(channel.kind, channel.settings, secret, out, self._http, lend)
        except DeliveryFailed as exc:
            reason = exc.reason
            if hide:  # a mail server's reason may quote the person's address
                reason = re.sub(
                    re.escape(hide), "the person's address", reason, flags=re.IGNORECASE
                )
            await self._audit.finish(record, "failed", reason)
            return reason
        except Exception as exc:  # noqa: BLE001 (one channel never breaks the others)
            log.warning("%s channel failed: %s", channel.kind, type(exc).__name__)
            await self._audit.finish(record, "failed", "Something went wrong.")
            return "Something went wrong."
        await self._audit.finish(record, "succeeded")
        return None

    async def _lend(self, created_by: str | None, account_id: str) -> dict:
        """Lends for the person who set the channel up, only while they may use the account."""
        person = await self._accounts.people.person_by_id(created_by)
        if person is None:  # fail closed: a channel nobody answers for sends nothing
            raise DeliveryFailed(NOT_SHARED)
        try:
            return await self._accounts.lend(account_id, "hub", "mail.send", person)
        except LendError as exc:
            if exc.code == "account_not_found" and await self._accounts.store.get(account_id):
                raise DeliveryFailed(NOT_SHARED) from None
            raise DeliveryFailed(exc.message) from None

    async def _one(self, channel_id: str, out: Outgoing, actor: str, to: str | None) -> dict:
        try:
            return await self._deliver_one(channel_id, out, actor, to)
        except Exception as exc:  # noqa: BLE001 (one channel never fails the others or the call)
            log.warning("Channel %s failed: %s", channel_id, type(exc).__name__)
            return {
                "channel_id": channel_id,
                "kind": None,
                "ok": False,
                "message": "Something went wrong.",
            }

    async def _deliver_one(
        self, channel_id: str, out: Outgoing, actor: str, to: str | None = None
    ) -> dict:
        found = await self.channels.get(channel_id)
        if found is None:
            return {
                "channel_id": channel_id,
                "kind": None,
                "ok": False,
                "message": "Channel was removed",
            }
        channel, secret = found
        if to is not None and channel.kind == "email":
            channel = replace(channel, settings={**channel.settings, "to": to})
        reason = await self.send(channel, secret, out, actor, hide=to)
        failing_before = False
        if channel.id != BUILTIN:
            _, before = await self.channels.record(channel.id, reason is None, reason)
            failing_before = before is False
        if reason is not None and not failing_before:  # one warning until it works again
            await self.notices.add(
                "hub",
                f"{KIND_TITLES[channel.kind]} channel {channel.name} could not deliver: {reason}",
                None,
                CHANNELS_LINK,
                "warning",
            )
        return {
            "channel_id": channel.id,
            "kind": channel.kind,
            "ok": reason is None,
            "message": reason,
        }
