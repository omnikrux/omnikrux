"""The monthly uptime mail (M29). On the 1st after 08:00 UTC, and on any start up to the 7th, last
month's numbers go out once through an email contact point. The month is marked as sent before
the mail goes out, in one update, so two starts at the same moment send one. A mail nobody got
is tried again once a UTC day (3 tries a round) up to the 7th; one some got counts as sent."""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select, update

from omnikrux.monitoring.alerts.contact_points.senders import email_envelope
from omnikrux.monitoring.alerts.contact_points.types import DeliveryFailed, UnknownContactPoint
from omnikrux.monitoring.checks.store import month_start
from omnikrux.monitoring.models import CheckReportRow

if TYPE_CHECKING:
    from omnikrux.monitoring.services import MonitoringServices

log = logging.getLogger(__name__)

FROM_HOUR, UNTIL_DAY, TRIES = 8, 7, 3
RETRY_WAIT = 30.0  # seconds between the 3 tries (tests set it to 0)
GONE = "The contact point was deleted, so the monthly mail is off. Pick another to turn it on."


def previous_month(at: datetime) -> str:
    return f"{(at.replace(day=1) - timedelta(days=1)):%Y-%m}"


def span(seconds: int) -> str:
    minutes = round(seconds / 60)
    return f"{minutes // 60} h {minutes % 60} min" if minutes >= 60 else f"{minutes} min"


def lines_of(rows: list[dict]) -> list[tuple[str, str]]:
    """(name, what to say) for each check."""
    out = []
    for r in rows:
        if r["percent"] is None:
            out.append((r["name"], "not measured this month"))
            continue
        text = f"{r['percent']:.2f}% up, down {span(r['down_seconds'])}"
        text += f", longest {span(r['longest_seconds'])}, {r['incidents']} incident"
        text += "" if r["incidents"] == 1 else "s"
        if r["planned_seconds"]:
            text += f", {span(r['planned_seconds'])} more in a quiet window"
        if r["since"]:
            text += f", counted since {datetime.strptime(r['since'], '%Y-%m-%d'):%d %b}"
        if r["measured_percent"] is not None and r["measured_percent"] < 100:
            text += f", measured {r['measured_percent']:.2f}% of the time"
        out.append((r["name"], text))
    return out


def build(cp, month: str, rows: list[dict]):
    title = f"Website uptime, {month_start(month):%B %Y}"
    lines = lines_of(rows)
    note = (
        "Time when OmniKrux was not running, or a check was paused, is not measured: "
        "it counts as neither up nor down. Incidents include planned time."
    )
    message = email_envelope(cp, title)
    message.set_content("\n".join([title, "", *(f"{n}: {t}" for n, t in lines), "", note]) + "\n")
    items = "".join(f"<li><b>{html.escape(n)}</b>: {html.escape(t)}</li>" for n, t in lines)
    message.add_alternative(
        f"<h2>{html.escape(title)}</h2><ul>{items}</ul><p>{html.escape(note)}</p>", subtype="html"
    )
    return message


class UptimeReport:
    def __init__(self, services: MonitoringServices) -> None:
        self._services = services
        self._failed_day: date | None = (
            None  # the UTC day of the last failed round; a restart tries again
        )

    async def get(self) -> dict:
        async with self._services.sessionmaker() as session:
            row = await session.get(CheckReportRow, 1)
        if row is None:
            return {"on": False, "contact_point_id": None, "last_sent": None, "last_error": None}
        if row.on and not await self._exists(row.contact_point_id):
            await self._save(on=False, contact_point_id=None, last_error=GONE)
            return await self.get()
        return {
            "on": row.on,
            "contact_point_id": row.contact_point_id,
            "last_sent": row.last_sent,
            "last_error": row.last_error,
        }

    async def _exists(self, id: str | None) -> bool:
        try:
            await self._services.contact_points.get(id or "")
        except UnknownContactPoint:
            return False
        return True

    async def _save(self, **values) -> None:
        async with self._services.sessionmaker.begin() as session:
            if await session.get(CheckReportRow, 1) is None:
                session.add(CheckReportRow(id=1, on=False))
                await session.flush()
            await session.execute(
                update(CheckReportRow).where(CheckReportRow.id == 1).values(**values)
            )

    async def put(self, on: bool, contact_point_id: str | None, at: datetime) -> None:
        """UnknownContactPoint, or ValueError (in words) when it is not an email one."""
        if on:
            cp = await self._services.contact_points.get(contact_point_id or "")
            if cp.type != "email":
                raise ValueError("Pick a contact point that sends email.")
        before = await self.get()
        values = {"on": on, "contact_point_id": contact_point_id, "last_error": None}
        if on and before["last_sent"] is None:
            values["last_sent"] = previous_month(at)  # the first mail is for the month that ends
        await self._save(**values)
        self._failed_day = None  # new settings: the next tick may try

    async def mark_sent(self, month: str) -> None:
        """A mail sent by hand counts: the next day's round must not send the month again."""
        async with self._services.sessionmaker.begin() as session:
            await session.execute(
                update(CheckReportRow)
                .where(
                    CheckReportRow.id == 1,
                    (CheckReportRow.last_sent.is_(None)) | (CheckReportRow.last_sent < month),
                )
                .values(last_sent=month)
            )

    async def tick(self, at: datetime) -> None:
        """Called every few seconds by the check runner; never raises."""
        try:
            if at.day > UNTIL_DAY or (at.day == 1 and at.hour < FROM_HOUR):
                return
            if self._failed_day == at.date():
                return  # a failed month is tried again once a day, not every few seconds
            month = previous_month(at)
            async with self._services.sessionmaker.begin() as session:
                before = await session.scalar(
                    select(CheckReportRow.last_sent).where(CheckReportRow.id == 1)
                )
                done = await session.execute(
                    update(CheckReportRow)
                    .where(
                        CheckReportRow.id == 1,
                        CheckReportRow.on.is_(True),
                        (CheckReportRow.last_sent.is_(None)) | (CheckReportRow.last_sent < month),
                    )
                    .values(last_sent=month, last_error=None)
                )
            if done.rowcount:
                try:
                    problem, counted = await self.send(month, at)
                except BaseException:  # also a shutdown: the month was not sent
                    await self._unclaim(month, before, at)
                    raise
                if problem and not counted:  # nobody got it: tomorrow, up to the 7th
                    await self._unclaim(month, before, at)
        except Exception:
            log.exception("The monthly uptime mail failed in a way that was not expected")

    async def _unclaim(self, month: str, before: str | None, at: datetime) -> None:
        """Gives the month back, unless the settings changed it meanwhile."""
        self._failed_day = at.date()
        async with self._services.sessionmaker.begin() as session:
            await session.execute(
                update(CheckReportRow)
                .where(CheckReportRow.id == 1, CheckReportRow.last_sent == month)
                .values(last_sent=before)
            )

    async def send(self, month: str, at: datetime, tries: int = TRIES) -> tuple[str | None, bool]:
        """Sends `month` now: (None, True) when it went or nothing needed to go, else the words and
        whether the month counts as sent anyway (some recipients got it)."""
        async with self._services.sessionmaker() as session:
            row = await session.scalar(select(CheckReportRow).where(CheckReportRow.id == 1))
        try:
            cp = await self._services.contact_points.get(row.contact_point_id if row else "")
        except UnknownContactPoint:
            await self._save(on=False, contact_point_id=None, last_error=GONE)
            return GONE, False
        rows = await self._services.checks.uptime(month, at)
        if not rows:
            return None, True  # no website checks: nothing to say
        message = build(cp, month, rows)
        problem = ""
        counted = False
        for attempt in range(tries):
            try:
                await self._services.senders.send_email(cp, message)
                await self._save(last_error=None)
                return None, True
            except DeliveryFailed as exc:
                problem, counted = str(exc), exc.delivered_some
                if not exc.retry or exc.delivered_some:
                    break
            if attempt + 1 < tries:
                await asyncio.sleep(RETRY_WAIT)
        problem = f"The monthly mail could not be sent: {problem}"[:300]
        await self._save(last_error=problem)
        return problem, counted
