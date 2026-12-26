"""Website checks in the database (M22). `record` is the one place that turns an answer into a
state: two failures in a row, 30 seconds apart, make `failing`; one good answer makes `ok`."""

from __future__ import annotations

import asyncio
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.monitoring.models import CheckChangeRow, CheckDayRow, CheckRow, utc

RETRY = timedelta(seconds=30)  # a failed check is asked once more after this
DATE_EVERY = timedelta(hours=1)  # a certificate date that Calendar did not take is sent again
KEEP_CHANGES = 200
KEEP_DAYS = 400
KEY = "check:"
SAID = "The job said that it failed"
SPAM = timedelta(seconds=5)  # the same answer from a job is written at most this often
GAP = timedelta(minutes=3)  # OmniKrux not listening for less than this changes nothing
LISTEN_EVERY = timedelta(minutes=1)
SHOWN = 300  # an error text is cut here: it may come from a site
CHAIN = 5  # a check is reached through at most this many others
# a user and password in an address, or a header or key that was written out
_SECRET = re.compile(
    r"(?i)(?<=://)[^/\s]*@"
    r"|\b(?:authorization|cookie|set-cookie)\b[\"']?\s*[:=].*"  # a header: the rest of the line
    r"|[\w-]*(?:password|passwd|token|api[-_]?key|secret)[\"']?\s*[:=]\s*[\"']?(?:(?:bearer|basic)\s+)?[^\s\"',;&]+"
    r"|\b(?:bearer|basic)\s+[\w.~+/=-]+"
)


def clean(text: str | None) -> str | None:
    """Text from outside, safe to keep and to show: no control characters, no user, password,
    cookie or token, at most SHOWN characters."""
    if text is None:
        return None
    text = "".join(c if c.isprintable() else " " for c in text)
    return _SECRET.sub("(removed)", text)[:SHOWN]


def _wake(at: datetime, **where):
    """Look again now at the web checks that match (not paused): a changed neighbour."""
    query = update(CheckRow).where(
        CheckRow.kind == "web", CheckRow.paused.is_(False), CheckRow.next_at > at
    )
    for name, value in where.items():
        query = query.where(getattr(CheckRow, name) == value)
    return query.values(next_at=at).execution_options(synchronize_session=False)


@dataclass
class Result:
    ok: bool
    status: int | None = None
    ms: int | None = None
    error: str | None = None
    cert_ends_at: datetime | None = None


def _day(moment: datetime | None) -> str | None:
    moment = utc(moment)
    return f"{moment:%Y-%m-%d}" if moment is not None else None


def month_start(month: str) -> datetime:
    return datetime.strptime(month, "%Y-%m").replace(tzinfo=UTC)


def next_month(start: datetime) -> datetime:
    return (start + timedelta(days=32)).replace(day=1)


def cut(part: int, whole: int) -> float:
    """The percent of `part` in `whole` with two decimals, cut and never rounded up: 99.999 is
    99.99. Whole numbers all the way, so a float never lands a cent low."""
    return min(part, whole) * 10000 // whole / 100


def watched_percent(
    row: CheckRow, first: str | None, days: list[CheckDayRow], start: datetime, end: datetime
) -> float | None:
    """How much of the time from `start` to `end` was watched, from the day rows in it; `first`
    is the day counting began. None when there is nothing to say yet."""
    if not first:
        return None
    began = datetime.strptime(first, "%Y-%m-%d").replace(tzinfo=UTC)
    if began >= start:  # counting began partway through that day: nothing was missed before
        start = began + timedelta(days=1)
        days = [d for d in days if d.day > first]
    watched = (end - start).total_seconds()
    if row.last_at is not None and row.state != "new":  # the look not made yet is not missed
        waiting = max(0.0, (end - utc(row.last_at)).total_seconds())
        watched -= min(waiting, 2 * row.every_minutes * 60)
    if watched < 1:
        return None
    return cut(sum(d.up + d.down + d.planned for d in days), int(watched))


async def _count(session: AsyncSession, id: str, start: datetime, end: datetime, **seconds) -> None:
    """Adds `seconds` (up, down, planned, ms_sum, ms_count) to the days between start and end,
    cut at UTC midnight (shortcut: days are UTC, the hub's time zone is not known here)."""
    total = int((end - start).total_seconds())
    left = dict(seconds)  # whole seconds: the pieces add up to the span, never a second less
    done = 0
    while start < end:
        stop = min(
            end, start.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        )
        done += int((stop - start).total_seconds())
        last = stop == end
        values = {
            k: left[k] if last else v * done // total - (v - left[k]) for k, v in seconds.items()
        }
        for k in left:
            left[k] -= values[k]
        row = insert(CheckDayRow).values(check_id=id, day=f"{start:%Y-%m-%d}", **values)
        await session.execute(
            row.on_conflict_do_update(
                index_elements=["check_id", "day"],
                set_={k: getattr(CheckDayRow, k) + row.excluded[k] for k in values},
            )
        )
        start = stop


def clock(moment: datetime) -> str:
    return f"{moment:%Y-%m-%d %H:%M} UTC"


def _age(span: timedelta) -> str:
    minutes = max(1, int(span.total_seconds() // 60))
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def overdue(row: CheckRow, at: datetime) -> bool:
    """OmniKrux has not looked for longer than two intervals (and a grace of 30 seconds)."""
    last = utc(row.last_at)
    return (
        row.kind == "web"  # a job that does not call is late, never "not looked at"
        and not row.paused
        and last is not None
        and at - last > 2 * timedelta(minutes=row.every_minutes) + timedelta(seconds=30)
    )


def _locked(fn):
    """One write at a time for a job's state: a call and the judging of its silence read the row,
    decide and write, so two at once could drop the call."""

    async def wrapper(self, *args, **kwargs):
        async with self._lock:
            return await fn(self, *args, **kwargs)

    wrapper.__name__ = fn.__name__
    return wrapper


class CheckStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self._sessionmaker = sessionmaker
        self._lock = asyncio.Lock()
        self._pruned: date | None = None

    async def list(self) -> list[CheckRow]:
        async with self._sessionmaker() as session:
            return list(
                await session.scalars(select(CheckRow).order_by(CheckRow.name, CheckRow.id))
            )

    async def get(self, id: str) -> CheckRow | None:
        async with self._sessionmaker() as session:
            return await session.get(CheckRow, id)

    async def add(self, values: dict, at: datetime) -> CheckRow:
        return (await self.add_many([values], at))[0]

    async def add_many(self, rows: list[dict], at: datetime) -> list[CheckRow]:
        """All in one transaction: a failure on any row saves none. A job is judged only after its
        first call; `listened_at` starts the gap watch."""
        made = [
            CheckRow(
                id=uuid.uuid4().hex,
                next_at=None if v.get("kind") == "job" else at,
                listened_at=at if v.get("kind") == "job" else None,
                **v,
            )
            for v in rows
        ]
        async with self._sessionmaker.begin() as session:
            session.add_all(made)
        return made

    @_locked
    async def change(self, id: str, values: dict, at: datetime) -> CheckRow | None:
        async with self._sessionmaker.begin() as session:
            row = await session.get(CheckRow, id)
            if row is None:
                return None
            if row.kind == "job":
                return self._change_job(row, values)
            moved = values.get("url", row.url) != row.url
            resumed = row.paused and values.get("paused") is False
            sooner = values.get("every_minutes", row.every_minutes) != row.every_minutes
            owner = values.get("cert_owner_id")
            if owner != row.cert_owner_id:  # a new owner is sent again; none: the date goes
                row.cert_date_tried_at = None
                # "" is held in Calendar, the new owner still to be sent (None: Calendar has nothing)
                row.cert_date_sent = (
                    "" if owner and row.cert_date_sent is not None else row.cert_date_sent
                )
                row.cert_date_next = _day(row.cert_ends_at) if owner else None
            for name, value in values.items():
                setattr(row, name, value)
            if moved or resumed or sooner:  # look again right away
                row.next_at, row.last_at = at, None  # no look yet: not "overdue", no false gap
            if moved or resumed:  # an old answer is not the new one
                row.fails, row.state, row.state_since = 0, "new", None
                if moved:
                    row.cert_ends_at = row.cert_date_next = None
            return row

    @staticmethod
    def _change_job(row: CheckRow, values: dict) -> CheckRow:
        resumed = row.paused and values.get("paused") is False
        before = row.every_minutes + (row.grace_minutes or 0)
        for name in (
            "name",
            "every_minutes",
            "grace_minutes",
            "severity",
            "paused",
            "instructions_url",
            "through_id",
        ):
            setattr(row, name, values.get(name, getattr(row, name)))
        if resumed:  # an old call is not the new one: wait for the first call again
            row.state, row.state_since, row.last_at, row.next_at = "new", None, None, None
        elif row.next_at is not None and row.state != "failing":
            # move the moment by what changed: a rename keeps a gap's fresh moment
            after = row.every_minutes + (row.grace_minutes or 0)
            row.next_at = utc(row.next_at) + timedelta(minutes=after - before)
        return row

    @_locked
    async def new_address(self, id: str, digest: str) -> bool:
        async with self._sessionmaker.begin() as session:
            row = await session.get(CheckRow, id)
            if row is None:
                return False
            row.secret_digest = digest
            return True

    @_locked
    async def remove(self, id: str) -> bool:
        async with self._sessionmaker.begin() as session:
            await session.execute(delete(CheckChangeRow).where(CheckChangeRow.check_id == id))
            await session.execute(delete(CheckDayRow).where(CheckDayRow.check_id == id))
            await session.execute(  # the checks reached through it no longer are
                update(CheckRow).where(CheckRow.through_id == id).values(through_id=None)
            )
            row = await session.get(CheckRow, id)
            if row is not None:
                await session.delete(row)
            return row is not None

    async def behind(self, id: str) -> list[str]:
        """The names of the checks reached through this one."""
        async with self._sessionmaker() as session:
            return list(
                await session.scalars(
                    select(CheckRow.name).where(CheckRow.through_id == id).order_by(CheckRow.name)
                )
            )

    async def due(self, at: datetime) -> list[CheckRow]:
        async with self._sessionmaker() as session:
            found = await session.scalars(
                select(CheckRow).where(
                    CheckRow.kind == "web", CheckRow.paused.is_(False), CheckRow.next_at <= at
                )
            )
            return list(found)

    async def dates_due(self, at: datetime, most: int) -> list[CheckRow]:
        """Checks whose date Calendar must get or lose, each tried at most once an hour."""
        wanted = (CheckRow.cert_owner_id.is_not(None) & CheckRow.cert_date_next.is_not(None)) | (
            CheckRow.cert_owner_id.is_(None) & CheckRow.cert_date_sent.is_not(None)
        )
        async with self._sessionmaker.begin() as session:
            rows = list(
                await session.scalars(
                    select(CheckRow)
                    .where(
                        CheckRow.kind == "web",
                        wanted,
                        CheckRow.cert_date_next.is_distinct_from(CheckRow.cert_date_sent)
                        | CheckRow.cert_owner_id.is_(None),
                        CheckRow.cert_date_tried_at.is_(None)
                        | (CheckRow.cert_date_tried_at <= at - DATE_EVERY),
                    )
                    .order_by(CheckRow.cert_date_tried_at, CheckRow.id)
                    .limit(most)
                )
            )
            for row in rows:
                row.cert_date_tried_at = at
            return rows

    async def dates_sent(self, saved: dict[str, tuple[str | None, str | None]]) -> None:
        """Calendar has these days for these owners (None: it has none now). A check whose owner
        changed while the call ran is left to be sent again."""
        async with self._sessionmaker.begin() as session:
            for id, (owner, day) in saved.items():
                row = await session.get(CheckRow, id)
                if row is not None and row.cert_owner_id == owner:
                    row.cert_date_sent = day

    async def states(self) -> dict[str, CheckRow]:
        return {f"{KEY}{r.id}": r for r in await self.list()}

    async def changes(self, id: str) -> list[CheckChangeRow]:
        async with self._sessionmaker() as session:
            found = await session.scalars(
                select(CheckChangeRow)
                .where(CheckChangeRow.check_id == id)
                .order_by(CheckChangeRow.at.desc(), CheckChangeRow.id.desc())
            )
            return list(found)

    async def record(
        self, id: str, result: Result, at: datetime, quiet: bool = False, url: str | None = None
    ) -> None:
        async with self._sessionmaker.begin() as session:
            row = await session.get(CheckRow, id)
            if row is None or row.paused:  # deleted or paused while the call was out
                return
            if url is not None and row.url != url:  # the address changed: that answer is not its
                return
            added: list[CheckChangeRow] = []

            def note(state: str, text: str) -> None:
                added.append(CheckChangeRow(check_id=id, at=at, state=state, text=text))

            every = timedelta(minutes=row.every_minutes)
            last = utc(row.last_at)
            if not result.ok and row.fails and last is not None and at - last < RETRY:
                row.next_at = (
                    last + RETRY
                )  # a second look too soon (Check now) is not a second failure
                return
            if last is not None and row.state != "new":
                # the time since the look before is the state it was in; past two intervals the
                # rest was not measured (OmniKrux was off) and is counted nowhere
                span = min(
                    int(at.timestamp()) - int(last.timestamp()), int(2 * every.total_seconds())
                )
                down = row.state == "failing"
                await _count(
                    session,
                    id,
                    at - timedelta(seconds=span),
                    at,
                    up=0 if down else span,
                    down=span if down and not quiet else 0,
                    planned=span if down and quiet else 0,
                    ms_sum=result.ms or 0,
                    ms_count=1 if result.ms else 0,
                )
            if last is not None and at - last > 2 * every:  # a stop must never read as fine
                note(
                    row.state,
                    f"Not checked from {clock(last)} to {clock(at)}: OmniKrux was not running",
                )
            error = clean(result.error)
            ends = result.cert_ends_at
            soon = (
                result.ok
                and row.cert_days > 0
                and ends is not None
                and ends - at < timedelta(days=row.cert_days)
            )
            if result.ok:
                state, row.fails = ("cert_soon" if soon else "ok"), 0
                row.last_ok_at = at
            else:
                row.fails += 1
                state = "failing" if row.fails >= 2 else row.state
            row.next_at = at + (RETRY if not result.ok and row.fails < 2 else every)
            row.last_at, row.last_status, row.last_ms = at, result.status, result.ms
            row.last_error = None if result.ok else error
            if ends is not None and row.cert_owner_id:  # X231: Calendar's date
                day = _day(ends)
                if day == row.cert_date_sent:
                    row.cert_date_next = None
                elif not row.cert_date_sent or day == _day(row.cert_ends_at):
                    row.cert_date_next = day  # a new date moves after two looks in a row
            if result.ok or ends is not None:  # a failure before the certificate was read keeps it
                row.cert_ends_at = ends
            if state != row.state:
                if state == "failing":
                    note(state, f"Not answering: {error}")
                elif state == "cert_soon":
                    note(state, f"The certificate ends on {clock(ends)}")  # type: ignore[arg-type]
                else:
                    note(state, "Answers")
                row.state, row.state_since = state, at
                if state != "failing":  # what was reached through it looks again now
                    await session.execute(_wake(at, through_id=id, state="failing"))
            if not result.ok and row.through_id and row.fails <= 2:  # is its parent down too?
                await session.execute(_wake(at, id=row.through_id))
            session.add_all(added)
            if self._pruned != at.date():  # one delete a day
                self._pruned = at.date()
                old = f"{at - timedelta(days=KEEP_DAYS):%Y-%m-%d}"
                await session.execute(delete(CheckDayRow).where(CheckDayRow.day < old))
            if added:
                await session.flush()
                await self._trim(session, id)

    # Jobs (M23): they call in, so what is judged is the silence

    @_locked
    async def ping(self, digest: str, failed: bool, at: datetime) -> bool:
        """A call from a job. False when nobody has this address; a paused job says True and
        records nothing. The same answer again inside 5 seconds writes nothing."""
        async with self._sessionmaker.begin() as session:
            row = await session.scalar(select(CheckRow).where(CheckRow.secret_digest == digest))
            if row is None:
                return False
            if row.paused:
                return True
            last = utc(row.last_at)
            same = row.state == ("failing" if failed else "ok") and (
                not failed or row.last_error == SAID
            )
            if same and last is not None and at - last < SPAM:
                return True
            was_late = row.state == "failing" and row.last_error != SAID
            since = utc(row.state_since)
            state = "failing" if failed else "ok"
            if state != row.state:
                if failed:
                    text = SAID
                elif was_late and since is not None:
                    text = f"Called again, {_age(at - since)} late"
                else:
                    text = "Called"
                session.add(CheckChangeRow(check_id=row.id, at=at, state=state, text=text))
                row.state, row.state_since = state, at
                if failed and row.through_id:  # is what this is reached through down too?
                    await session.execute(_wake(at, id=row.through_id))
            row.last_at, row.last_error = at, SAID if failed else None
            if not failed:
                row.last_ok_at = at
            row.next_at = at + timedelta(minutes=row.every_minutes + (row.grace_minutes or 0))
            await self._trim(session, row.id)
            return True

    @_locked
    async def late(self, at: datetime) -> None:
        """Jobs past their moment fail. No second try: the grace was the second try."""
        async with self._sessionmaker.begin() as session:
            rows = await session.scalars(
                select(CheckRow).where(
                    CheckRow.kind == "job",
                    CheckRow.paused.is_(False),
                    CheckRow.state != "failing",
                    CheckRow.next_at <= at,
                )
            )
            for row in rows:
                text = f"No call since {clock(utc(row.last_at))}"  # type: ignore[arg-type]
                session.add(CheckChangeRow(check_id=row.id, at=at, state="failing", text=text))
                row.state, row.state_since, row.last_error = "failing", utc(row.next_at), text
                if row.through_id:
                    await session.execute(_wake(at, id=row.through_id))
                await session.flush()
                await self._trim(session, row.id)

    @_locked
    async def listening(self, at: datetime, restarted: bool = False) -> None:
        """Called while the hub answers. If OmniKrux was not listening for a while, a call may
        have been lost: every job that is not failing gets a fresh time and one change that says
        so (a job may have called early, so no window of "expected" is trusted). Then everyone's `listened_at` moves on."""
        async with self._sessionmaker.begin() as session:
            rows = await session.scalars(
                select(CheckRow).where(CheckRow.kind == "job", CheckRow.paused.is_(False))
            )
            for row in rows:
                began, due = utc(row.listened_at), utc(row.next_at)
                grace = timedelta(minutes=row.grace_minutes or 0)
                # a short gap (a restart) only matters for a call that was already expected
                short = (
                    at - began < GAP and not (restarted and due - grace <= at)
                    if began and due
                    else False
                )
                if began is None or due is None or short or row.state == "failing":
                    continue
                row.next_at = at + timedelta(minutes=row.every_minutes) + grace
                text = f"Not listening from {clock(began)} to {clock(at)}: OmniKrux could not be reached"
                session.add(CheckChangeRow(check_id=row.id, at=at, state=row.state, text=text))
                await session.flush()
                await self._trim(session, row.id)
            await session.execute(
                update(CheckRow)
                .where(
                    CheckRow.kind == "job",
                    (CheckRow.listened_at.is_(None)) | (CheckRow.listened_at <= at - LISTEN_EVERY),
                )
                .values(listened_at=at)
                .execution_options(synchronize_session=False)
            )

    @staticmethod
    async def _trim(session: AsyncSession, id: str) -> None:
        old = await session.scalars(
            select(CheckChangeRow.id)
            .where(CheckChangeRow.check_id == id)
            .order_by(CheckChangeRow.id.desc())
            .offset(KEEP_CHANGES)
        )
        gone = list(old)
        if gone:
            await session.execute(delete(CheckChangeRow).where(CheckChangeRow.id.in_(gone)))

    async def days(self, ids: list[str], since: str) -> tuple[dict[str, str], list[CheckDayRow]]:
        """For these checks: the first day counted at all, and the days from `since` on."""
        mine = CheckDayRow.check_id.in_(ids)
        async with self._sessionmaker() as session:
            first = select(CheckDayRow.check_id, func.min(CheckDayRow.day)).where(mine)
            began = dict((await session.execute(first.group_by(CheckDayRow.check_id))).all())
            found = await session.scalars(select(CheckDayRow).where(mine, CheckDayRow.day >= since))
            return began, list(found)

    async def uptime(self, month: str, at: datetime) -> list[dict]:
        """Every website check's month: what it was up, down and planned, and when counting began
        (`since`, only when that is in this month). Time not measured is in neither."""
        start = month_start(month)
        end = next_month(start)
        first, last = f"{start:%Y-%m-%d}", f"{end - timedelta(days=1):%Y-%m-%d}"
        async with self._sessionmaker() as session:
            checks = list(
                await session.scalars(
                    select(CheckRow).where(CheckRow.kind == "web").order_by(CheckRow.name)
                )
            )
            began = dict(
                (
                    await session.execute(
                        select(CheckDayRow.check_id, func.min(CheckDayRow.day)).group_by(
                            CheckDayRow.check_id
                        )
                    )
                ).all()
            )
            rows = list(
                await session.scalars(
                    select(CheckDayRow).where(CheckDayRow.day >= first, CheckDayRow.day <= last)
                )
            )
            changes = list(
                await session.scalars(
                    select(CheckChangeRow)
                    .where(
                        CheckChangeRow.check_id.in_([c.id for c in checks]),
                        CheckChangeRow.at < end,
                    )
                    .order_by(CheckChangeRow.check_id, CheckChangeRow.at, CheckChangeRow.id)
                )
            )
        by_day: dict[str, list[CheckDayRow]] = {}
        for d in rows:
            by_day.setdefault(d.check_id, []).append(d)
        by_check: dict[str, list[CheckChangeRow]] = {}
        for c in changes:
            by_check.setdefault(c.check_id, []).append(c)
        out = []
        for row in checks:
            mine = by_day.get(row.id, [])
            up, down, planned = (
                sum(getattr(d, k) for d in mine) for k in ("up", "down", "planned")
            )
            day = began.get(row.id)
            since = day if day and first <= day <= last else None
            runs, longest = _down_runs(by_check.get(row.id, []), start, min(end, at))
            out.append(
                {
                    "id": row.id,
                    "name": row.name,
                    "percent": cut(up, up + down) if up + down else None,
                    "down_seconds": down,
                    "planned_seconds": planned,
                    "measured_percent": watched_percent(row, day, mine, start, min(end, at)),
                    "since": since,
                    "incidents": runs,
                    "longest_seconds": longest,
                }
            )
        return out


def _down_runs(changes: list[CheckChangeRow], start: datetime, end: datetime) -> tuple[int, int]:
    """How many times it went down in the month, and the longest stretch down, from its changes
    (shortcut: only the newest 200 changes are kept, and a stretch that spans a time OmniKrux
    was off counts that time too)."""
    runs = longest = 0
    began: datetime | None = None
    for c in changes:
        t = utc(c.at)
        if t >= end:
            break
        down = c.state == "failing"
        if down and began is None:
            began, runs = t, runs + (t >= start)
        elif not down and began is not None:
            longest = max(longest, int((t - max(began, start)).total_seconds()))
            began = None
    if began is not None:
        longest = max(longest, int((end - max(began, start)).total_seconds()))
    return runs, longest
