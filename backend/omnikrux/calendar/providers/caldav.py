"""CalDAV (Nextcloud, Radicale, iCloud, Fastmail...) through the `caldav` library.

The library is synchronous, so each call runs in a worker thread with its own client and a
15 s timeout. Occurrences are expanded on our side (`expand=True`), so servers without
server-side expansion work too.

- Calendar ids are calendar URLs. Event ids are "<resource url>|<RECURRENCE-ID>" where the id
  part is `YYYYMMDDTHHMMSSZ` (timed), `YYYYMMDD` (all-day) or empty (a plain event or a
  series' master).
- Scope "this" edit: add or replace the VEVENT override with that RECURRENCE-ID. Scope "this"
  delete: add an EXDATE to the master and drop any override. Scope "all" edit changes the
  master (same `series_move` rule as the other providers). Scope "all" delete deletes the
  resource.
- Saves carry the loaded ETag (If-Match); a changed resource is `conflict`.

shortcut: floating times are read as UTC and edits are written in UTC, not in the series' own
zone; fine for single events, upgrade if series must keep their TZID across daylight saving.
"""

import asyncio
import copy
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from itertools import islice
from typing import Any

import icalendar
from caldav import DAVClient
from caldav.elements.base import ValuedBaseElement
from caldav.elements.dav import SyncToken
from caldav.elements.ical import CalendarColor
from caldav.lib import error
from caldav.search import filter_search_results
from dateutil.rrule import rrulestr

from omnikrux.calendar.accounts import HubAccounts
from omnikrux.calendar.providers import (
    DEFAULT_COLOUR,
    PROVIDER_SECONDS,
    CalendarInfo,
    Event,
    EventIn,
    ProviderError,
    Scope,
    shifted_series,
)

RULE = {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY", "yearly": "YEARLY"}
GONE = "This event is no longer in the calendar."
log = logging.getLogger(__name__)

# Expanding a repeat walks every period from its first start: past this many steps an event is
# left out of the view rather than freeze Calendar (a daily event since 1900 is about 46,000).
MAX_STEPS = 50_000
SECONDS = {"SECONDLY": 1, "MINUTELY": 60, "HOURLY": 3600, "DAILY": 86400, "WEEKLY": 604800}
SECONDS |= {"MONTHLY": 28 * 86400, "YEARLY": 365 * 86400}
RANK = ["SECONDLY", "MINUTELY", "HOURLY", "DAILY", "WEEKLY", "MONTHLY", "YEARLY"]
# a rule with a day list checks every day of each period; a time list finer than the rule's
# own step makes that many occurrences of each day
DAY_PARTS = ("BYDAY", "BYMONTHDAY", "BYYEARDAY", "BYWEEKNO", "BYMONTH")
DAYS = {"WEEKLY": 7, "MONTHLY": 31, "YEARLY": 366}
TIME_PARTS = {"BYSECOND": 0, "BYMINUTE": 1, "BYHOUR": 2}


def _utc(value: datetime | date) -> datetime | date:
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    return value


def recurrence_id(value: datetime | date) -> str:
    value = _utc(value)
    return (
        value.strftime("%Y%m%dT%H%M%SZ")
        if isinstance(value, datetime)
        else value.strftime("%Y%m%d")
    )


def parse_recurrence_id(text: str) -> datetime | date | None:
    if not text:
        return None
    if len(text) == 8:
        return datetime.strptime(text, "%Y%m%d").date()
    return datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)


def _mapped(exc: Exception) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, error.AuthorizationError):
        return ProviderError(
            "sign_in_expired",
            "The CalDAV server refused the saved password. Sign in again in Settings.",
        )
    if isinstance(exc, error.NotFoundError):
        return ProviderError("not_found", GONE)
    if (
        isinstance(
            exc,
            error.ETagMismatchError | error.ScheduleTagMismatchError | error.UidConflictError,
        )
        or "412" in str(getattr(exc, "reason", "")) + str(exc)[:200]
    ):
        return ProviderError(
            "conflict",
            "This event changed in the calendar since it was loaded. Reload and try again.",
        )
    if isinstance(exc, error.DAVError):
        return ProviderError("rejected", "The calendar refused this change.")
    return ProviderError("unreachable", "Could not reach the CalDAV server.")


def _status_of(comp: icalendar.Event, me: str | None) -> str | None:
    if str(comp.get("STATUS", "")).upper() == "CANCELLED":
        return "cancelled"
    if not me:
        return None
    attendees = comp.get("ATTENDEE") or []
    for who in attendees if isinstance(attendees, list) else [attendees]:
        mine = str(who).lower().removeprefix("mailto:") == me
        if mine and str(who.params.get("PARTSTAT", "")).upper() == "DECLINED":
            return "declined"
    return None


def _event_of(url: str, comp: icalendar.Event, me: str | None = None) -> Event:
    start_raw, end_raw = comp.decoded("DTSTART"), None
    all_day = not isinstance(start_raw, datetime)
    if "DTEND" in comp:
        end_raw = comp.decoded("DTEND")
    elif "DURATION" in comp:
        end_raw = start_raw + comp.decoded("DURATION")
    else:
        end_raw = start_raw + (timedelta(days=1) if all_day else timedelta())
    rec = comp.decoded("RECURRENCE-ID") if "RECURRENCE-ID" in comp else None
    description = str(comp["DESCRIPTION"]) if "DESCRIPTION" in comp else None
    return Event(
        id=f"{url}|{recurrence_id(rec) if rec is not None else ''}",
        series_id=url if rec is not None else None,
        title=str(comp.get("SUMMARY") or "(No title)"),
        start=_utc(start_raw),
        end=_utc(end_raw),
        all_day=all_day,
        description=description or None,
        etag=None,
        status=_status_of(comp, me),
    )


def _set(comp: icalendar.Event, name: str, value: Any) -> None:
    if name in comp:
        del comp[name]
    if value is not None:
        comp.add(name, value)


def _fill(comp: icalendar.Event, data: EventIn, start, end) -> None:
    if not data.keep_text:
        _set(comp, "SUMMARY", data.title)
        _set(comp, "DESCRIPTION", data.description or None)
    _set(comp, "DTSTART", _utc(start))
    _set(comp, "DURATION", None)
    _set(comp, "DTEND", _utc(end))


def rules_of(comp: icalendar.Event) -> list:
    rules = comp.get("RRULE")
    return rules if isinstance(rules, list) else [rules] if rules else []


def steps(comp: icalendar.Event, end: datetime) -> int:
    """At most how much work expanding this event up to `end` is: periods walked, times the
    days each period checks and the times of day each kept day makes. Raises ValueError for a
    rule that must never be expanded."""
    total = 0
    try:
        for rule in rules_of(comp):
            freq = str((rule.get("FREQ") or [""])[0]).upper()
            if freq not in SECONDS:
                continue
            first = _utc(comp.decoded("DTSTART"))
            if not isinstance(first, datetime):
                first = datetime(*first.timetuple()[:3], tzinfo=UTC)
            until = rule.get("UNTIL", [None])[0]
            until = _utc(until) if isinstance(until, datetime) else end
            interval = int((rule.get("INTERVAL") or [1])[0])
            if interval < 1:
                raise ValueError("never moves on: the expansion would never end")
            span = (min(until, end) - first).total_seconds()
            count = max(span // (SECONDS[freq] * interval), 0) + 1
            if any(rule.get(name) for name in DAY_PARTS):
                count *= DAYS.get(freq, 1)
            for name, rank in TIME_PARTS.items():
                if rank < RANK.index(freq) and rule.get(name):
                    count *= len(rule[name])
            if rule.get("COUNT"):
                count = min(count, int(rule["COUNT"][0]) * DAYS.get(freq, 1))
            total += int(count)
    except (KeyError, TypeError) as problem:
        raise ValueError(problem) from None  # a rule this odd is not worth the risk
    return total


def made(comp: icalendar.Event, end: datetime) -> int:
    """How many occurrences expanding this event up to `end` makes, counted up to
    MAX_STEPS + 1: the exact check for the few rules `steps` can't clear."""
    first = comp.decoded("DTSTART")
    if not isinstance(first, datetime):
        first = datetime(*first.timetuple()[:3])  # dateutil wants a datetime
    total = 0
    for rule in rules_of(comp):
        for when in islice(rrulestr(rule.to_ical().decode(), dtstart=first), MAX_STEPS + 1):
            if _utc(when) > end:
                break
            total += 1
            if total > MAX_STEPS:
                return total
    return total


def costly(comp: icalendar.Event, end: datetime) -> bool:
    try:
        return steps(comp, end) > MAX_STEPS and made(comp, end) > MAX_STEPS
    except Exception:  # noqa: BLE001 (a rule that can't be read or counted is left out, not shown wrong)
        return True


def _expanded(cal, start: datetime, end: datetime) -> list:
    """The events in the window, each occurrence its own object, without the ones too costly to
    expand (logged, never shown as a wrong series)."""
    # post_filter=False: the library would expand every rule before the costly ones are dropped.
    # A day either side, then cut exactly here, as the library does: floating times are read in
    # the server's zone.
    day = timedelta(days=1)
    found = cal.search(
        start=start - day, end=end + day, event=True, expand=False, post_filter=False
    )
    kept = []
    for obj in found:
        if any(costly(c, end + day) for c in obj.icalendar_instance.walk("VEVENT")):
            log.warning("left out %s: it repeats too often to show", obj.url)
            continue
        kept.append(obj)
    searcher = cal.searcher(start=start, end=end, event=True, expand=True)
    return filter_search_results(kept, searcher, post_filter=True)


def _master_of(cal: icalendar.Calendar) -> icalendar.Event:
    for comp in cal.walk("VEVENT"):
        if "RECURRENCE-ID" not in comp:
            return comp
    raise ProviderError("not_found", GONE)


def _override_of(cal: icalendar.Calendar, recid: datetime | date) -> icalendar.Event | None:
    for comp in cal.walk("VEVENT"):
        if "RECURRENCE-ID" in comp and _utc(comp.decoded("RECURRENCE-ID")) == recid:
            return comp
    return None


class GetCTag(ValuedBaseElement):
    tag = "{http://calendarserver.org/ns/}getctag"


_INVITE_LOCKS: dict[str, asyncio.Lock] = {}


class CalDavCalendar:
    def __init__(self, account_id: str, accounts: HubAccounts) -> None:
        self._account_id = account_id
        self._accounts = accounts

    async def _run(self, work: Callable[[DAVClient], Any]) -> Any:
        creds = await self._accounts.creds(self._account_id)

        def job() -> Any:
            client = DAVClient(
                url=creds["caldav"]["url"],
                username=creds.get("username"),
                password=creds.get("password"),
                timeout=PROVIDER_SECONDS,
                enable_rfc6764=False,
            )
            try:
                return work(client)
            finally:
                client.close()

        try:
            return await asyncio.wait_for(asyncio.to_thread(job), PROVIDER_SECONDS * 2)
        except Exception as exc:  # noqa: BLE001 - every failure becomes a plain ProviderError
            problem = _mapped(exc)
            if problem.code == "sign_in_expired":
                self._accounts.forget(self._account_id)
            raise problem from None

    async def calendars(self) -> list[CalendarInfo]:
        def work(client: DAVClient) -> list[CalendarInfo]:
            found = []
            for cal in client.principal().calendars():
                props = cal.get_properties([CalendarColor(), GetCTag(), SyncToken()]) or {}
                colour = props.get(CalendarColor.tag)
                version = props.get(GetCTag.tag) or props.get(SyncToken.tag)
                found.append(
                    CalendarInfo(
                        id=str(cal.url),
                        name=cal.get_display_name() or str(cal.url).rstrip("/").rsplit("/", 1)[-1],
                        colour=(colour or DEFAULT_COLOUR)[:7],
                        # shortcut: every calendar is offered as writable; a read-only share is
                        # refused by the server on save, upgrade when users hit that.
                        writable=True,
                        version=str(version) if version else None,
                    )
                )
            return found

        return await self._run(work)

    async def events(self, calendar_id: str, start: datetime, end: datetime) -> list[Event]:
        # shortcut: "declined" is matched on the sign-in name when it is an address; a server whose
        # user name is not the address never marks declines, upgrade if users report it.
        me = str((await self._accounts.creds(self._account_id)).get("username") or "").lower()

        def work(client: DAVClient) -> list[Event]:
            found = _expanded(client.calendar(url=calendar_id), start, end)
            out = [
                _event_of(str(obj.url), comp, me)
                for obj in found
                for comp in obj.icalendar_instance.walk("VEVENT")
            ]
            out.sort(
                key=lambda e: (
                    _utc(e.start)
                    if isinstance(e.start, datetime)
                    else datetime.combine(e.start, datetime.min.time(), UTC)
                )
            )
            return out

        return await self._run(work)

    def _load(self, client: DAVClient, calendar_id: str, href: str):
        obj = client.calendar(url=calendar_id).event_by_url(href)
        obj.load()
        return obj

    async def get_event(self, calendar_id: str, event_id: str) -> Event | None:
        href, _, text = event_id.partition("|")
        recid = parse_recurrence_id(text)

        def work(client: DAVClient) -> Event | None:
            try:
                if recid is None:
                    obj = self._load(client, calendar_id, href)
                    return _event_of(href, _master_of(obj.icalendar_instance))
                # A moved occurrence is no longer at its original time: its own override has the times.
                override = _override_of(
                    self._load(client, calendar_id, href).icalendar_instance, recid
                )
                if override is not None:
                    return _event_of(href, override)
                moment = (
                    recid
                    if isinstance(recid, datetime)
                    else datetime.combine(recid, datetime.min.time(), UTC)
                )
                found = _expanded(
                    client.calendar(url=calendar_id),
                    moment,
                    moment + timedelta(days=1 if not isinstance(recid, datetime) else 0, seconds=1),
                )
            except error.NotFoundError:
                return None
            for obj in found:
                for comp in obj.icalendar_instance.walk("VEVENT"):
                    event = _event_of(str(obj.url), comp)
                    if event.id == event_id:
                        return event
            return None

        try:
            return await self._run(work)
        except ProviderError as exc:
            if exc.code == "not_found":
                return None
            raise

    async def create(self, calendar_id: str, data: EventIn) -> Event:
        def work(client: DAVClient) -> Event:
            cal = icalendar.Calendar()
            cal.add("PRODID", "-//OmniKrux//Calendar//EN")
            cal.add("VERSION", "2.0")
            comp = icalendar.Event()
            comp.add("UID", str(uuid.uuid4()))
            comp.add("DTSTAMP", datetime.now(UTC))
            _fill(comp, data, data.start, data.end)
            if data.repeat:
                comp.add("RRULE", {"FREQ": RULE[data.repeat]})
            cal.add_component(comp)
            saved = client.calendar(url=calendar_id).save_event(cal.to_ical().decode())
            event = _event_of(str(saved.url), comp)
            if data.repeat:
                event.id += recurrence_id(data.start)
                event.series_id = str(saved.url)
            return event

        return await self._run(work)

    async def find_uid(self, calendar_id: str, uid: str) -> tuple[str, int, str] | None:
        """The resource url, SEQUENCE and ORGANIZER of the event with this UID, or None."""

        def work(client: DAVClient) -> tuple[str, int, str] | None:
            try:
                obj = client.calendar(url=calendar_id).event_by_uid(uid)
            except error.NotFoundError:
                return None
            master = _master_of(obj.icalendar_instance)
            try:
                sequence = int(master.get("SEQUENCE", 0))
            except (TypeError, ValueError):
                sequence = 0
            return str(obj.url), sequence, str(master.get("ORGANIZER", ""))

        return await self._run(work)

    async def put_invite(self, calendar_id: str, uid: str, ics: str) -> str:
        """Save this calendar text: replaces the event with the same UID, else adds one.
        Returns the event id."""

        def work(client: DAVClient) -> str:
            cal = client.calendar(url=calendar_id)
            try:
                href = str(cal.event_by_uid(uid).url)
            except error.NotFoundError:
                href = f"{str(cal.url).rstrip('/')}/{uuid.uuid4()}.ics"
            # a raw PUT: the library would raise SEQUENCE on save, and the invite's own must stay
            answer = client.put(href, ics, {"Content-Type": 'text/calendar; charset="utf-8"'})
            if answer.status not in (200, 201, 204):
                raise error.PutError(f"HTTP {answer.status}")
            return f"{href}|"

        # One accept at a time per invite: two quick accepts would both find nothing and add twice.
        # shortcut: a lock per UID kept for the life of the process, one small object per invite accepted.
        async with _INVITE_LOCKS.setdefault(f"{calendar_id}|{uid}", asyncio.Lock()):
            return await self._run(work)

    async def update(self, calendar_id: str, event_id: str, data: EventIn, scope: Scope) -> Event:
        href, _, text = event_id.partition("|")
        recid = parse_recurrence_id(text)

        def work(client: DAVClient) -> Event:
            obj = self._load(client, calendar_id, href)
            cal = obj.icalendar_instance
            master = _master_of(cal)
            if recid is None or scope == "all":
                master_start = _utc(master.decoded("DTSTART"))
                if recid is None and "RRULE" not in master:
                    start, end = data.start, data.end
                else:
                    start, end = shifted_series(recid or master_start, master_start, data)
                _fill(master, data, start, end)
                target = master
            else:
                target = _override_of(cal, recid)
                if target is None:
                    target = copy.deepcopy(master)
                    for name in ("RRULE", "RDATE", "EXDATE"):
                        _set(target, name, None)
                    _set(target, "RECURRENCE-ID", recid)
                    cal.add_component(target)
                _fill(target, data, data.start, data.end)
            obj.save(precondition="etag", increase_seqno=False)
            return _event_of(href, target)

        return await self._run(work)

    async def delete(self, calendar_id: str, event_id: str, scope: Scope) -> None:
        href, _, text = event_id.partition("|")
        recid = parse_recurrence_id(text)

        def work(client: DAVClient) -> None:
            obj = self._load(client, calendar_id, href)
            if recid is None or scope == "all":
                obj.delete()
                return
            cal = obj.icalendar_instance
            override = _override_of(cal, recid)
            if override is not None:
                cal.subcomponents.remove(override)
            _master_of(cal).add("EXDATE", recid)
            obj.save(precondition="etag", increase_seqno=False)

        await self._run(work)
