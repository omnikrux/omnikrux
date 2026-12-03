"""Snooze and send later: jobs kept in the database, run by one timer, claimed so that only one
caller acts on a job."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, update

from omnikrux.audit.store import LOCAL_ACTOR, AuditUnavailable
from omnikrux.email.accounts import AccountProblem
from omnikrux.email.mail import parse, update_cache
from omnikrux.email.models import FolderRow, HeaderRow, JobRow, utc
from omnikrux.email.providers import Folder, ProviderError
from omnikrux.email.send import NoRecipient, send_draft
from omnikrux.mailsend import MailSendError

log = logging.getLogger(__name__)

LATE_LIMIT = timedelta(hours=1)
NOTICE_AFTER = timedelta(seconds=60)
SCHEDULED_LINK = "/#/email/scheduled"
GIVE_UP = ("sign_in_expired", "need_not_granted", "account_not_found")


class TimeInPast(Exception):
    pass


def zone_of(tz: str) -> tuple[tzinfo, str]:
    """The zone and the text to append to a time shown in it (an unknown zone becomes UTC)."""
    try:
        return ZoneInfo(tz), ""
    except (ZoneInfoNotFoundError, ValueError):
        return UTC, " UTC"


def clock_text(due: datetime, tz: str) -> str:
    zone, suffix = zone_of(tz)
    return utc(due).astimezone(zone).strftime("%H:%M") + suffix


class Jobs:
    def __init__(self, state, *, tick: float = 15.0) -> None:
        self.state = state
        self.tick = tick
        self._task: asyncio.Task | None = None

    @property
    def sessions(self):
        return self.state.sessionmaker

    async def start(self) -> None:
        async with self.sessions() as session, session.begin():  # a crash left these running
            await session.execute(
                update(JobRow).where(JobRow.state == "running").values(state="pending")
            )
        await self.run_due()
        self._task = asyncio.create_task(self._loop())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.tick)
            try:
                await self.run_due()
            except Exception:
                log.exception("The scheduler pass failed")

    def _due(self, at: datetime, tz: str) -> datetime:
        if at.tzinfo is None:
            at = at.replace(tzinfo=zone_of(tz)[0])
        at = at.astimezone(UTC)
        if at <= self.state.now():
            raise TimeInPast
        return at.replace(tzinfo=None)

    async def _add(self, kind, account_id, message_id, folder_id, due, tz, note=None) -> int:
        row = JobRow(
            kind=kind,
            account_id=account_id,
            message_id=message_id,
            folder_id=folder_id,
            due_at=due,
            tz=tz,
            state="pending",
            note=note,
            created_at=self.state.now(),
        )
        async with self.sessions() as session, session.begin():
            session.add(row)
        return row.id

    async def _claim(self, job_id: int, states=("pending", "missed")) -> JobRow | None:
        async with self.sessions() as session, session.begin():
            result = await session.execute(
                update(JobRow)
                .where(JobRow.id == job_id, JobRow.state.in_(states))
                .values(state="running")
            )
            if result.rowcount != 1:
                return None
            return await session.get(JobRow, job_id)

    async def _set(self, job_id: int, state: str) -> None:
        async with self.sessions() as session, session.begin():
            await session.execute(update(JobRow).where(JobRow.id == job_id).values(state=state))

    async def _drop(self, job_id: int) -> None:
        async with self.sessions() as session, session.begin():
            row = await session.get(JobRow, job_id)
            if row:
                await session.delete(row)

    async def _address(self, account_id: str) -> str:
        return (await self.state.accounts.creds(account_id, "mail.read"))["address"]

    async def _say(self, title: str, **kw) -> None:
        await self.state.accounts.notify(title, **kw)

    # snooze

    async def snooze(self, account_id: str, message_ids: list[str], until: datetime, tz: str):
        due = self._due(until, tz)
        ids = list(dict.fromkeys(message_ids))

        async def move(provider) -> tuple[Folder, list[str]]:
            folder = await provider.ensure_folder("snoozed")
            return folder, await provider.move(ids, folder)

        folder, moved = await self.state.sync.use(account_id, move)
        for new_id in moved:
            await self._add("snooze", account_id, new_id, folder.folder_id, due, tz)
        await update_cache(self.sessions, account_id, ids)
        self.state.sync.refresh(account_id)
        return len(moved)

    async def unsnooze(self, job_id: int) -> None:
        job = await self._claim(job_id, ("pending",))
        if job is None:
            return
        if job.kind != "snooze":
            await self._set(job_id, "pending")
            return
        try:
            await self._bring_back(job)
        except BaseException:
            await self._set(job_id, "pending")
            raise
        await self._drop(job_id)

    async def _bring_back(self, job: JobRow) -> None:
        async with self.sessions() as session:
            inbox = (
                await session.scalars(
                    select(FolderRow).where(
                        FolderRow.account_id == job.account_id, FolderRow.role == "inbox"
                    )
                )
            ).first()
        if inbox is None:
            raise ProviderError("not_found", "This account has no Inbox folder.")
        target = Folder(inbox.folder_id, inbox.name, inbox.role, inbox.parent)

        async def back(provider) -> list[str]:
            moved = await provider.move([job.message_id], target)
            await provider.set_flags(moved, unread=True)
            return moved

        moved = await self.state.sync.use(job.account_id, back)
        await self.state.sync.sync_account(job.account_id)
        async with self.sessions() as session, session.begin():
            await session.execute(
                update(HeaderRow)
                .where(HeaderRow.account_id == job.account_id, HeaderRow.message_id.in_(moved))
                .values(back_at=self.state.now())
            )

    # send later

    async def schedule(self, account_id: str, draft_id: str, due_at: datetime, tz: str) -> int:
        due = self._due(due_at, tz)
        note = None
        try:  # the list shows what is waiting: subject and who it goes to
            head = parse(await self.state.sync.use(account_id, lambda p: p.draft(draft_id)))
            note = json.dumps({"subject": str(head["Subject"] or ""), "to": str(head["To"] or "")})
        except (ProviderError, AccountProblem):
            pass
        return await self._add("send_later", account_id, draft_id, None, due, tz, note)

    async def send_now(self, job_id: int) -> None:
        job = await self._claim(job_id)
        if job is None:
            return
        if job.kind != "send_later":
            await self._set(job_id, "missed" if job.state == "missed" else "pending")
            return
        try:
            await send_draft(self.state, job.account_id, job.message_id, actor=LOCAL_ACTOR)
        except BaseException:
            await self._set(job_id, "missed" if self._late(job) > LATE_LIMIT else "pending")
            raise
        await self._drop(job_id)

    async def discard(self, job_id: int) -> None:
        async with self.sessions() as session:
            job = await session.get(JobRow, job_id)
        if job is None or job.kind != "send_later" or job.state == "running":
            return
        try:
            await self.state.sync.use(job.account_id, lambda p: p.delete_draft(job.message_id))
        except ProviderError as error:
            if error.code != "not_found":
                raise
        await self._drop(job_id)

    def _late(self, job: JobRow) -> timedelta:
        return self.state.now() - utc(job.due_at)

    async def forget(self, account_id: str) -> int:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(JobRow).where(JobRow.account_id == account_id, JobRow.kind == "send_later")
            )
            return len(rows.all())

    async def run_due(self) -> None:
        async with self.sessions() as session:
            rows = await session.scalars(
                select(JobRow).where(JobRow.state == "pending", JobRow.due_at <= self.state.now())
            )
            ids = [(row.id, row.kind) for row in rows]
        for job_id, kind in ids:
            job = await self._claim(job_id, ("pending",))
            if job is None:
                continue
            try:
                await (self._run_send if kind == "send_later" else self._run_snooze)(job)
            except Exception:
                log.exception("A scheduled job failed")
                await self._set(job_id, "pending")

    async def _run_send(self, job: JobRow) -> None:
        late = self._late(job)
        at = clock_text(job.due_at, job.tz)
        if late > LATE_LIMIT:
            await self._set(job.id, "missed")
            await self._say(f"Not sent: it was due at {at}", level="warning", link=SCHEDULED_LINK)
            return
        try:
            await send_draft(self.state, job.account_id, job.message_id, actor=LOCAL_ACTOR)
        except NoRecipient:
            await self._set(job.id, "missed")
            await self._say(
                f"Not sent: the mail due at {at} has no recipient",
                level="warning",
                link=SCHEDULED_LINK,
            )
            return
        except (MailSendError, ProviderError, AccountProblem) as error:
            if getattr(error, "code", "") in ("auth_failed", "rejected", *GIVE_UP):
                await self._set(job.id, "missed")
                await self._say(
                    f"Not sent: it was due at {at}", level="warning", link=SCHEDULED_LINK
                )
            else:  # the hub or the server is down: try again next tick
                await self._set(job.id, "pending")
            return
        except AuditUnavailable:  # no audit, no send: try again next tick
            log.warning("A scheduled mail could not be sent yet")
            await self._set(job.id, "pending")
            return
        await self._drop(job.id)
        if late > NOTICE_AFTER:
            address = await self._address(job.account_id)
            await self._say(
                f"Sent late: a scheduled mail from {address}, due at {at}",
                link=SCHEDULED_LINK,
                late=True,
            )

    async def _run_snooze(self, job: JobRow) -> None:
        try:
            await self._bring_back(job)
        except (ProviderError, AccountProblem) as error:
            if getattr(error, "code", "") in (
                "unreachable",
                "throttled",
                "provider_unreachable",
                "hub_unreachable",
            ):
                await self._set(job.id, "pending")
                return
            await self._set(job.id, "failed")
            await self._say(
                f"Could not bring back a snoozed mail for {await self._address_or(job)}. "
                "Open Email to try again.",
                level="warning",
                link="/email?view=snoozed",
            )
            return
        await self._drop(job.id)

    async def _address_or(self, job: JobRow) -> str:
        try:
            return await self._address(job.account_id)
        except AccountProblem:
            return "an account"
