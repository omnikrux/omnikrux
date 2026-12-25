"""The built-in "Team calendar": kept in Calendar's own database, one iCalendar file per event.
Repeating events and "this / following / all" are the CalDAV adapter's own code, run over those
files instead of a server."""

import asyncio
import hashlib
import uuid
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import caldav
from caldav.lib import error
from caldav.search import CalDAVSearcher
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from omnikrux.calendar.models import TeamEvent
from omnikrux.calendar.providers import CalendarInfo
from omnikrux.calendar.providers.caldav import CalDavCalendar, _mapped

TEAM_ID = "team"  # the account id and the calendar id; the hub's account ids never look like this
TEAM = {
    "id": TEAM_ID,
    "provider": "team",
    "name": "Team calendar",
    "address": None,
    "state": "connected",
    "missing": [],
}


class _File(caldav.Event):
    """One stored event, saved and deleted in the set of files it came from."""

    def load(self, *args, **kwargs):
        return self

    def save(self, *args, **kwargs):
        self.client.rows[str(self.url)] = self.data
        return self

    def delete(self):
        self.client.rows.pop(str(self.url), None)


class _Files:
    """What the CalDAV adapter asks of a server and its calendar, over `{href: ics}`."""

    def __init__(self, rows: dict[str, str]) -> None:
        self.rows = rows

    def _file(self, href: str) -> _File:
        ics = self.rows[href]
        found = _File(url=href, data=ics)
        found.props = {"{DAV:}getetag": hashlib.sha256(ics.encode()).hexdigest()[:32]}
        return found

    def calendar(self, url: str) -> "_Files":
        return self

    def search(self, **kwargs) -> list[_File]:
        return [self._file(href) for href in self.rows]

    def searcher(self, **kwargs) -> CalDAVSearcher:
        return CalDAVSearcher(**kwargs)

    def event_by_url(self, href: str) -> _File:
        if href not in self.rows:
            raise error.NotFoundError(href)
        found = self._file(href)
        found.client = self  # cutting a series deletes through it
        return found

    def event_by_uid(self, uid: str) -> _File:
        for href in self.rows:
            if uid not in self.rows[href]:  # skips parsing files that cannot match
                continue
            found = self._file(href)
            if any(str(c.get("UID")) == uid for c in found.icalendar_instance.walk("VEVENT")):
                return found
        raise error.NotFoundError(uid)

    def save_event(self, ics: str) -> _File:
        href = uuid.uuid4().hex
        self.rows[href] = ics
        return self._file(href)

    def delete(self, href: str, headers: dict | None = None) -> SimpleNamespace:
        self.rows.pop(href, None)
        return SimpleNamespace(status=204)


class TeamCalendar(CalDavCalendar):
    def __init__(self, sessionmaker: async_sessionmaker) -> None:
        self._sessionmaker = sessionmaker
        self._lock = asyncio.Lock()  # one reader or writer at a time (one process)

    async def _me(self) -> tuple[set[str], dict]:
        return set(), {}  # nobody is a guest: there are no invitations

    async def calendars(self) -> list[CalendarInfo]:
        return [CalendarInfo(TEAM_ID, TEAM["name"], "#0f8a7e", True)]

    async def _run(self, work: Callable[[Any], Any]) -> Any:
        # shortcut: every event is read and parsed on each call; store the first and last day
        # beside each file and filter on them once a team calendar holds thousands.
        async with self._lock, self._sessionmaker() as session:
            rows = {r.id: r.ics for r in await session.scalars(select(TeamEvent))}
            await session.commit()  # the write below starts its own transaction
            files = _Files(dict(rows))
            try:
                result = await asyncio.to_thread(work, files)
            except Exception as exc:  # noqa: BLE001 - nothing is saved when the work fails
                raise _mapped(exc) from None
            if gone := rows.keys() - files.rows.keys():
                await session.execute(delete(TeamEvent).where(TeamEvent.id.in_(gone)))
            for href, ics in files.rows.items():
                if rows.get(href) != ics:
                    await session.merge(TeamEvent(id=href, ics=ics))
            await session.commit()
            return result
