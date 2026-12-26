"""Snooze and send later: jobs kept in the database, run by one timer, claimed so that only one
caller acts on a job."""

import asyncio
import json
import logging
from datetime import UTC, datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import delete, select, update

from omnikrux.audit.store import LOCAL_ACTOR, AuditUnavailable
from omnikrux.email import senders
from omnikrux.email.accounts import AccountProblem
from omnikrux.email.mail import parse, update_cache
from omnikrux.email.models import FolderRow, HeaderRow, JobRow, utc
from omnikrux.email.providers import Folder, ProviderError
from omnikrux.email.send import NoRecipient, SendBusy, send_draft
from omnikrux.mailsend import MailSendError

log = logging.getLogger(__name__)

LATE_LIMIT = timedelta(hours=1)
NOTICE_AFTER = timedelta(seconds=60)
SCHEDULED_LINK = "/#/email/scheduled"
MOVED = "moved"  # a snooze job whose mail is already back in the Inbox
GIVE_UP = ("sign_in_expired", "need_not_granted", "account_not_found")
TRIES = 5  # unexpected failures in a row before a job is given up
# sending: may be out already; unsure: a restart or a send the server did not confirm
BUSY = ("running", "sending", "unsure")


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
        self._later: set[asyncio.Task] = set()  # background work after a job, kept alive here
        self._fails: dict[
            int, int
        ] = {}  # shortcut: kept in memory, a restart gives a job 5 new tries

    @property
    def sessions(self):
        return self.state.sessionmaker

    async def start(self) -> None:
        async with self.sessions() as session, session.begin():  # a crash left these running
            await session.execute(
                update(JobRow).where(JobRow.state == "running").values(state="pending")
            )
            rows = (await session.scalars(select(JobRow).where(JobRow.state == "sending"))).all()
            stopped = [(row.due_at, row.tz, row.account_id) for row in rows]
            for row in rows:  # it may have been sent: never risk a second copy
                row.state = "unsure"
        for due, tz, account in stopped:
            try:
                await self._say(
                    f"Not sent for sure: a scheduled mail due at {clock_text(due, tz)} "
                    "was being sent when the console stopped. Check your Sent folder.",
                    level="warning",
                    link=SCHEDULED_LINK,
                    account=account,
                )
            except Exception:  # noqa: BLE001
                log.warning("The notice of an interrupted send could not be given")
        await self.run_due()
        self._task = asyncio.create_task(self._loop())

    async def close(self) -> None:
        tasks = [t for t in (self._task, *self._later) if t]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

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

    async def _claim(
        self, job_id: int, states=("pending", "missed"), *, due_by: datetime | None = None
    ) -> JobRow | None:
        """`due_by` makes the claim fail when the job's time was moved after the caller looked."""
        async with self.sessions() as session, session.begin():
            query = update(JobRow).where(JobRow.id == job_id, JobRow.state.in_(states))
            if due_by is not None:
                query = query.where(JobRow.due_at <= due_by)
            result = await session.execute(query.values(state="running"))
            if result.rowcount != 1:
                return None
            return await session.get(JobRow, job_id)

    async def _set(self, job_id: int, state: str, reason: str | None = None) -> None:
        async with self.sessions() as session, session.begin():
            row = await session.get(JobRow, job_id)
            if row is None:
                return
            row.state = state
            # a reason belongs to one miss: the next state never shows an old one
            if row.kind == "send_later":
                note = {k: v for k, v in json.loads(row.note or "{}").items() if k != "reason"}
                row.note = json.dumps({**note, "reason": reason} if reason else note)

    async def _drop(self, job_id: int) -> None:
        async with self.sessions() as session, session.begin():
            row = await session.get(JobRow, job_id)
            if row:
                await session.delete(row)

    async def _sent(self, job_id: int) -> None:
        """The mail is out: whatever fails now, the job must never run again."""
        try:
            await self._drop(job_id)
        except Exception:
            log.exception("A sent mail's job could not be removed")
            try:
                await self._set(job_id, "sent")
            except Exception:
                log.exception("A sent mail's job could not be closed")

    async def _address(self, account_id: str) -> str:
        return (await self.state.accounts.creds(account_id, "mail.read"))["address"]

    async def _say(self, title: str, **kw) -> None:
        await self.state.accounts.notify(title, **kw)

    # snooze

    async def snooze(
        self, account_id: str, message_ids: list[str], until: datetime, tz: str
    ) -> list[int]:
        due = self._due(until, tz)
        ids = list(dict.fromkeys(message_ids))

        async def move(provider) -> tuple[Folder, list[str]]:
            folder = await provider.ensure_folder("snoozed")
            return folder, await provider.move(ids, folder)

        folder, moved = await self.state.sync.use(account_id, move)
        try:
            jobs = [
                await self._add("snooze", account_id, new_id, folder.folder_id, due, tz)
                for new_id in moved
            ]
        except Exception:
            await self._undo_snooze(account_id, moved)
            raise
        await update_cache(self.sessions, account_id, getattr(moved, "old", ids))
        self.state.sync.refresh(account_id)
        if getattr(moved, "left", 0):
            raise ProviderError(
                "partly_moved",
                f"{moved.left} of {len(ids)} mails could not be snoozed. Try again.",
            )
        return jobs

    async def _undo_snooze(self, account_id: str, moved: list[str]) -> None:
        """No wake-up job could be kept: put the mails back, or they would be hidden for good."""
        try:
            target = await self._inbox(account_id)
            await self.state.sync.use(account_id, lambda p: p.move(moved, target))
        except Exception:
            log.exception("Snoozed mail could not be put back after a failure")
        try:
            async with self.sessions() as session, session.begin():
                await session.execute(
                    delete(JobRow).where(
                        JobRow.account_id == account_id,
                        JobRow.kind == "snooze",
                        JobRow.message_id.in_(moved),
                    )
                )
        except Exception:
            log.exception("The wake-up jobs of mail put back could not be removed")
        self.state.sync.refresh(account_id)

    async def unsnooze(self, job_id: int) -> None:
        job = await self._claim(job_id, ("pending",))
        if job is None:
            return
        if job.kind != "snooze":
            await self._set(job_id, "pending")
            return
        try:
            await self._bring_back(job, due=False)
        except BaseException:
            await self._set(job_id, "pending")
            raise
        await self._drop(job_id)

    async def _inbox(self, account_id: str) -> Folder:
        async with self.sessions() as session:
            inbox = (
                await session.scalars(
                    select(FolderRow).where(
                        FolderRow.account_id == account_id, FolderRow.role == "inbox"
                    )
                )
            ).first()
        if inbox is None:
            raise ProviderError("not_found", "This account has no Inbox folder.")
        return Folder(inbox.folder_id, inbox.name, inbox.role, inbox.parent)

    async def _bring_back(self, job: JobRow, *, due: bool = True) -> None:
        """`due`: the snooze ran out, so the mail shows as new again. Unsnoozing by hand does not."""
        target = await self._inbox(job.account_id)

        async def back(provider) -> list[str]:
            if job.note == MOVED:  # an earlier try moved it and then failed: carry on from there
                moved = [job.message_id]
            else:
                moved = await provider.move([job.message_id], target)
                job.note, job.message_id = MOVED, moved[0]  # a retry carries on from the new id
                async with self.sessions() as session, session.begin():
                    await session.execute(
                        update(JobRow)
                        .where(JobRow.id == job.id)
                        .values(message_id=moved[0], note=MOVED)
                    )
            if due:
                await provider.set_flags(moved, unread=True)
            return moved

        moved = await self.state.sync.use(job.account_id, back)
        # the pass that lists it in the Inbox runs in the background, so other jobs never wait
        task = asyncio.create_task(self._mark_back(job.account_id, moved, due))
        self._later.add(task)
        task.add_done_callback(self._later.discard)

    async def _mark_back(self, account_id: str, moved: list[str], due: bool) -> None:
        try:
            await self.state.sync.sync_account(account_id)
            if not due:
                return
            async with self.sessions() as session, session.begin():
                await session.execute(
                    update(HeaderRow)
                    .where(HeaderRow.account_id == account_id, HeaderRow.message_id.in_(moved))
                    .values(back_at=self.state.now())
                )
        except Exception:  # noqa: BLE001 (the mail is back; only its highlight is missing)
            log.warning("A mail brought back from snooze could not be marked")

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

    async def send_now(self, job_id: int, *, actor) -> str:
        """`sent`, `gone` (no such job) or `running` (it is being sent already)."""
        async with self.sessions() as session:
            before = await session.get(JobRow, job_id)
        # `_claim` hands the row back as running; only a state a person could see is put back
        was = (
            before.state
            if before is not None and before.state in ("missed", "failed")
            else "pending"
        )
        job = await self._claim(job_id, ("pending", "missed", "failed"))
        if job is None:
            async with self.sessions() as session:
                row = await session.get(JobRow, job_id)
            return "running" if row is not None and row.state in BUSY else "gone"
        if job.kind != "send_later":
            await self._set(job_id, was)
            return "gone"
        await self._set(job_id, "sending")
        try:
            await send_draft(self.state, job.account_id, job.message_id, actor=actor)
        except SendBusy:
            await self._set(job_id, was)
            return "running"
        except asyncio.CancelledError:
            raise  # the mail may be out already: it stays `sending`
        except BaseException as error:
            if getattr(error, "code", "") == "unsure":  # the server may have it: never resend
                await self._set(job_id, "unsure")
                raise
            late = self._late(job) > LATE_LIMIT
            await self._set(
                job_id, "failed" if was == "failed" else "missed" if late else "pending"
            )
            raise
        await self._sent(job_id)
        return "sent"

    async def reschedule(self, job_id: int, due_at: datetime, tz: str) -> str:
        """Moves a waiting, missed or failed mail to a new time: `changed`, `gone` or `running`.
        One conditional update, so a tick that claims the job first and this never both win."""
        due = self._due(due_at, tz)
        async with self.sessions() as session, session.begin():
            result = await session.execute(
                update(JobRow)
                .where(
                    JobRow.id == job_id,
                    JobRow.kind == "send_later",
                    JobRow.state.in_(("pending", "missed", "failed")),
                )
                .values(due_at=due, tz=tz, state="pending")
            )
            changed = result.rowcount == 1
            row = await session.get(JobRow, job_id)
            if changed and row is not None:  # a reason belongs to one miss
                kept = {k: v for k, v in json.loads(row.note or "{}").items() if k != "reason"}
                row.note = json.dumps(kept)
        if changed:
            self._fails.pop(job_id, None)
            return "changed"
        return "running" if row is not None and row.kind == "send_later" else "gone"

    async def discard(self, job_id: int) -> str:
        """`discarded`, `gone` (no such job) or `running` (being sent: not discarded)."""
        async with self.sessions() as session:
            job = await session.get(JobRow, job_id)
        if job is None or job.kind != "send_later":
            return "gone"
        # `unsure` may be cleared: discarding sends nothing
        if job.state in ("running", "sending"):
            return "running"
        was = job.state
        # only a pending or missed job can be sent by a tick: claim it first so the tick and this
        # never both win; a failed or unsure one is never sent, so a crash must not revive it
        claimed = was in ("pending", "missed")
        if claimed and await self._claim(job_id, ("pending", "missed")) is None:
            return "running"

        async def put_back() -> None:
            if claimed:
                async with self.sessions() as session, session.begin():
                    await session.execute(
                        update(JobRow)
                        .where(JobRow.id == job_id, JobRow.state == "running")
                        .values(state=was)
                    )

        try:
            await self.state.sync.use(job.account_id, lambda p: p.delete_draft(job.message_id))
        except ProviderError as error:
            if error.code != "not_found":
                await put_back()
                raise
        except BaseException:
            await put_back()
            raise
        await self._drop(job_id)
        return "discarded"

    async def unschedule(self, job_id: int) -> str:
        """Takes a mail off the schedule and keeps its draft: `unscheduled`, `gone` or `running`."""
        async with self.sessions() as session:
            job = await session.get(JobRow, job_id)
        if job is None or job.kind != "send_later":
            return "gone"
        # claimed first, so a tick that is about to send it and this never both win
        if await self._claim(job_id, ("pending", "missed", "failed", "unsure")) is None:
            return "running"
        await self._drop(job_id)
        return "unscheduled"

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
            ids = [(row.id, row.kind, row.account_id) for row in rows]
        for job_id, kind, account in ids:
            job = await self._claim(job_id, ("pending",), due_by=self.state.now())
            if job is None:
                continue
            try:
                await (self._run_send if kind == "send_later" else self._run_snooze)(job)
            except Exception:
                log.exception("A scheduled job failed")
                if kind == "send_later" and await self._maybe_out(job_id):
                    continue  # the mail may be out: never put it back to be sent again
                self._fails[job_id] = self._fails.get(job_id, 0) + 1
                if self._fails[job_id] < TRIES:
                    await self._set(job_id, "pending")
                    continue
                self._fails.pop(job_id)
                await self._set(job_id, "failed")
                await self._say(
                    "Could not send a scheduled mail or bring back a snoozed one. "
                    "Open Email to see it.",
                    level="warning",
                    link=SCHEDULED_LINK,
                    account=account,
                )
                continue
            self._fails.pop(job_id, None)

    async def _maybe_out(self, job_id: int) -> bool:
        async with self.sessions() as session:
            row = await session.get(JobRow, job_id)
        if row is None or row.state not in ("sending", "unsure"):
            return False
        await self._set(job_id, "unsure")
        return True

    async def _run_send(self, job: JobRow) -> None:
        late = self._late(job)
        at = clock_text(job.due_at, job.tz)
        if late > LATE_LIMIT:
            await self._set(job.id, "missed")
            await self._say(
                f"Not sent: it was due at {at}",
                level="warning",
                link=SCHEDULED_LINK,
                account=job.account_id,
            )
            return
        await self._set(job.id, "sending")
        try:
            await send_draft(self.state, job.account_id, job.message_id, actor=LOCAL_ACTOR)
        except SendBusy:  # a manual send of this draft is under way
            await self._set(job.id, "pending")
            return
        except NoRecipient:
            await self._set(job.id, "missed", "It has no recipient.")
            await self._say(
                f"Not sent: the mail due at {at} has no recipient",
                level="warning",
                link=SCHEDULED_LINK,
                account=job.account_id,
            )
            return
        except (MailSendError, ProviderError, AccountProblem) as error:
            if getattr(error, "code", "") == "not_found":  # the draft was deleted elsewhere
                await self._drop(job.id)  # nothing left to show or retry
                await self._say(
                    f"Not sent: the draft of the mail due at {at} is gone",
                    level="warning",
                    link=SCHEDULED_LINK,
                    account=job.account_id,
                )
            elif getattr(error, "code", "") in ("auth_failed", "rejected", *GIVE_UP):
                note = (
                    senders.NOT_YOURS
                    if isinstance(error, senders.SenderNotYours)
                    else "The mail server refused it, or the sign-in has expired."
                )
                await self._set(job.id, "missed", note)
                await self._say(
                    f"Not sent: it was due at {at}",
                    level="warning",
                    link=SCHEDULED_LINK,
                    account=job.account_id,
                )
            elif getattr(error, "code", "") == "unsure":  # it may be out: the person checks Sent
                await self._set(job.id, "unsure")
                await self._say(
                    f"Not sent for sure: the mail due at {at} may have gone out",
                    level="warning",
                    link=SCHEDULED_LINK,
                    account=job.account_id,
                )
            else:  # the hub or the server is down: try again next tick
                await self._set(job.id, "pending")
            return
        except AuditUnavailable:  # no audit, no send: try again next tick
            log.warning("A scheduled mail could not be sent yet")
            await self._set(job.id, "pending")
            return
        await self._sent(job.id)
        if late > NOTICE_AFTER:  # the mail is out: a failed notice must not send it again
            try:
                address = await self._address(job.account_id)
                await self._say(
                    f"Sent late: a scheduled mail from {address}, due at {at}",
                    link=SCHEDULED_LINK,
                    late=True,
                    account=job.account_id,
                )
            except Exception:  # noqa: BLE001
                log.warning("The late notice of a sent mail could not be given")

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
                account=job.account_id,
            )
            return
        await self._drop(job.id)

    async def _address_or(self, job: JobRow) -> str:
        try:
            return await self._address(job.account_id)
        except AccountProblem:
            return "an account"
