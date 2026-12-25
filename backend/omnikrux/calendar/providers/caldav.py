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
- Saves carry the loaded ETag (If-Match); a changed resource is `conflict`. The ETag the person
  saw is compared before the save (events.py), so an edit made meanwhile elsewhere is `conflict`.
- A master edit leaves DTSTART and DTEND alone unless the times changed, and then writes them in
  the zone the series already has (TZID, or floating), so a series keeps its time across
  daylight saving. A repeating event is created with TZID when the request names a zone.

shortcut: a floating time is read as UTC when shown.
"""

import asyncio
import copy
import logging
import re
import socket
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, tzinfo
from itertools import islice
from typing import Any
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo

import icalendar
import niquests
from caldav import DAVClient
from caldav.elements.base import ValuedBaseElement
from caldav.elements.cdav import ScheduleOutboxURL
from caldav.elements.dav import CurrentUserPrivilegeSet, DisplayName, SyncToken
from caldav.elements.ical import CalendarColor
from caldav.lib import error
from caldav.search import filter_search_results
from dateutil.rrule import rrulestr
from niquests.packages.urllib3.contrib.resolver.system import SystemResolver

from omnikrux import blocked_hosts
from omnikrux.calendar.accounts import HubAccounts
from omnikrux.calendar.models import now
from omnikrux.calendar.providers import (
    CERTAIN,
    DEFAULT_COLOUR,
    NO_INVITES,
    NOT_INVITED,
    PROVIDER_SECONDS,
    SPLIT_FAILED,
    SPLIT_HALF,
    SPLIT_REFUSED,
    SPLIT_UNSURE,
    Answer,
    CalendarInfo,
    Event,
    EventIn,
    Guest,
    ProviderError,
    Scope,
    count_before,
    cut_rule,
    guest_list,
    oversized_zone,
    rule_fields,
    rule_for,
    rule_never_matches,
    shifted_series,
    split_data,
)

GONE = "This event is no longer in the calendar."
MAX_ANSWER = 20_000_000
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


_WRITE = {"{DAV:}write", "{DAV:}write-content", "{DAV:}all", "{DAV:}bind"}


def _can_write(cal: Any) -> bool:
    """What the server says this account may do here. A server that does not say is taken as
    writable, and a refused save then explains itself."""
    try:
        got = cal.get_properties([CurrentUserPrivilegeSet()]) or {}
    except Exception:  # noqa: BLE001 (a server that won't tell: keep the calendar usable)
        return True
    privileges = got.get(CurrentUserPrivilegeSet.tag)
    return not isinstance(privileges, list) or any(p in _WRITE for p in privileges)


def _mapped(exc: Exception) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, error.AuthorizationError) and getattr(exc, "status", None) == 403:
        # the password was accepted: the server will not let this account change it
        return ProviderError(
            "rejected",
            "The server does not let this account do that here. The calendar may be read only for it.",
        )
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
        # only a 4xx surely did nothing; a 5xx from a proxy may have let the change through
        if re.search(r"(?<!\d)4\d\d(?!\d)", str(exc)[:200] + str(getattr(exc, "reason", ""))):
            return ProviderError("rejected", "The calendar refused this change.")
        return ProviderError("unreachable", "The calendar server did not answer clearly.")
    if isinstance(exc, OSError):  # a network error or a timeout
        return ProviderError("unreachable", "Could not reach the CalDAV server.")
    log.exception("CalDAV call failed in our own code", exc_info=exc)
    return ProviderError("rejected", "Calendar could not use the CalDAV server's answer.")


class _Checked(SystemResolver):
    """The only name lookups a CalDAV client makes: the account's host answers the addresses
    checked before the call (never looked up again), and any other host the server names is
    looked up once here and refused when blocked, so the connect uses exactly what was checked."""

    def __init__(self, host: str, addresses: list[str]) -> None:
        super().__init__()
        self._host, self._addresses = host.lower(), addresses

    def getaddrinfo(self, host, port, family, type, proto=0, flags=0, **_):
        name = host.decode() if isinstance(host, bytes) else host
        if name and name.lower() == self._host:  # the client tries each record in turn
            fits = [
                a
                for a in self._addresses
                if family == socket.AF_UNSPEC or (":" in a) == (family == socket.AF_INET6)
            ]
            found = [
                i for a in fits for i in super().getaddrinfo(a, port, family, type, proto, flags)
            ]
        else:
            found = super().getaddrinfo(host, port, family, type, proto, flags)
        if any(blocked_hosts.is_blocked_ip(str(info[4][0])) for info in found):
            raise socket.gaierror(blocked_hosts.REFUSED)
        return found


class _Client(DAVClient):
    """No redirects (a server must not send us to another host) and no answer over 20 MB.
    shortcut: the size is checked from Content-Length, a chunked answer has none; stream it if seen."""

    MAX_REDIRECTS = 0

    def _follows_redirects(self, method: str) -> bool:
        return False

    def __init__(self, *args, addresses: list[str], **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.session.close()  # the library's own session resolves names itself
        self.session = niquests.Session(resolver=_Checked(self.url.hostname or "", addresses))

        def limit(response, *_args, **_kwargs):
            if int(response.headers.get("Content-Length") or 0) > MAX_ANSWER:
                raise ProviderError("rejected", "The CalDAV server's answer is too large.")

        self.session.hooks["response"].append(limit)


PARTSTAT = {"accepted": "ACCEPTED", "maybe": "TENTATIVE", "declined": "DECLINED"}
SHOWN = {theirs: ours for ours, theirs in PARTSTAT.items()}


def _mine(creds: dict) -> set[str]:
    """The addresses that are this person: the account's, and the sign-in name when it is one.
    shortcut: aliases the server knows are not asked for, add the calendar-user-address-set when
    someone's own events show as invitations."""
    return {str(a).lower() for a in (creds.get("address"), creds.get("username")) if a and "@" in a}


def _address(who) -> str:
    text = str(who).strip()
    if not text.lower().startswith("mailto:"):  # a principal path names the mailbox in EMAIL
        text = str(getattr(who, "params", {}).get("EMAIL") or text)
    return text.removeprefix("mailto:").removeprefix("MAILTO:").lower()


def _attendees_of(comp: icalendar.Event) -> list:
    found = comp.get("ATTENDEE") or []
    return found if isinstance(found, list) else [found]


def _guest(who, me: set[str], organizer: bool = False) -> Guest:
    address = _address(who)
    return Guest(
        address=address,
        name=str(who.params.get("CN") or "") or None,
        answer="accepted" if organizer else SHOWN.get(str(who.params.get("PARTSTAT", "")).upper()),
        organizer=organizer,
        me=address in me,
    )


def _people(comp: icalendar.Event, me: set[str]) -> dict:
    """guests, invited and my_answer of an event."""
    listed = [w for w in _attendees_of(comp) if "@" in _address(w)]
    by = comp.get("ORGANIZER")
    organizer = _guest(by, me, organizer=True) if by is not None and "@" in _address(by) else None
    guests = guest_list(organizer, [_guest(w, me) for w in listed])
    invited = bool(guests) and organizer is not None and not organizer.me
    mine = next((w for w in listed if _address(w) in me), None)
    answer = SHOWN.get(str(mine.params.get("PARTSTAT", "")).upper(), "none") if mine else None
    return {"guests": guests, "invited": invited, "my_answer": answer if invited else None}


def _set_guests(comp: icalendar.Event, wanted: list[str], me: set[str], organizer: str) -> None:
    """Replace the guests: who stays keeps their line and answer. Lines the panel never shows
    (the organizer's own, ones without a mail address) stay. No guest left, no organizer."""
    old = _attendees_of(comp)
    have = {_address(w): w for w in old}
    by = {_address(comp["ORGANIZER"])} if "ORGANIZER" in comp else set()
    unseen = [w for w in old if "@" not in _address(w)]
    own = [w for w in old if w not in unseen and _address(w) in me | by]
    wanted = [a for a in wanted if a not in me | by]
    _set(comp, "ATTENDEE", None)
    if not wanted and not unseen:
        _set(comp, "ORGANIZER", None)
        return
    if "ORGANIZER" not in comp:
        comp.add("ORGANIZER", icalendar.vCalAddress(f"mailto:{organizer}"))
    for who in unseen + own:
        comp.add("ATTENDEE", who, encode=False)
    for address in wanted:
        who = have.get(address)
        if who is None:
            who = icalendar.vCalAddress(f"mailto:{address}")
            who.params["ROLE"] = "REQ-PARTICIPANT"
            who.params["PARTSTAT"] = "NEEDS-ACTION"
            who.params["RSVP"] = "TRUE"
        comp.add("ATTENDEE", who, encode=False)


def _organizer_of(me: set[str], creds: dict) -> str:
    if not me:
        raise ProviderError("rejected", NO_INVITES)
    own = str(creds.get("address") or "").lower()
    return own if own in me else min(me)


def _schedules(client: DAVClient, principal) -> bool:
    """Whether the server sends invites and answers itself (RFC 6638)."""
    try:
        header = client.options(str(principal.url)).headers.get("DAV") or ""
        if "calendar-auto-schedule" in header:
            return True
        return bool(principal.get_property(ScheduleOutboxURL()))
    except Exception:  # noqa: BLE001 (a server that can't say does not get guests)
        return False


def _status_of(comp: icalendar.Event, me: set[str]) -> str | None:
    if str(comp.get("STATUS", "")).upper() == "CANCELLED":
        return "cancelled"
    for who in _attendees_of(comp):
        if _address(who) in me and str(who.params.get("PARTSTAT", "")).upper() == "DECLINED":
            return "declined"
    return None


def _end_of(comp: icalendar.Event):
    start = comp.decoded("DTSTART")
    if "DTEND" in comp:
        return comp.decoded("DTEND")
    if "DURATION" in comp:
        return start + comp.decoded("DURATION")
    return start + (timedelta(days=1) if not isinstance(start, datetime) else timedelta())


def _etag_of(obj) -> str | None:
    return (getattr(obj, "props", None) or {}).get("{DAV:}getetag")


def _event_of(url: str, comp: icalendar.Event, me: set[str], etag: str | None = None):
    start_raw = comp.decoded("DTSTART")
    all_day = not isinstance(start_raw, datetime)
    end_raw = _end_of(comp)
    rec = comp.decoded("RECURRENCE-ID") if "RECURRENCE-ID" in comp else None
    description = str(comp["DESCRIPTION"]) if "DESCRIPTION" in comp else None
    location = str(comp["LOCATION"]) if "LOCATION" in comp else None
    return Event(
        id=f"{url}|{recurrence_id(rec) if rec is not None else ''}",
        series_id=url if rec is not None else None,
        title=str(comp.get("SUMMARY") or "(No title)"),
        start=_utc(start_raw),
        end=_utc(end_raw),
        all_day=all_day,
        description=description or None,
        location=location or None,
        etag=etag,
        status=_status_of(comp, me),
        free=str(comp.get("TRANSP", "")).upper() == "TRANSPARENT",
        **_people(comp, me),
    )


def _set(comp: icalendar.Event, name: str, value: Any) -> None:
    if name in comp:
        del comp[name]
    if value is not None:
        comp.add(name, value)


def _text(comp: icalendar.Event, data: EventIn) -> None:
    if not data.keep_text:
        _set(comp, "SUMMARY", data.title)
        _set(comp, "DESCRIPTION", data.description or None)
        _set(comp, "LOCATION", data.location or None)


def _times(comp: icalendar.Event, start, end) -> None:
    """Write the times only when they changed, in the zone the event has: its TZID, or floating."""
    old = comp.decoded("DTSTART")
    if _utc(old) == _utc(start) and _utc(_end_of(comp)) == _utc(end):
        return
    start, end = _utc(start), _utc(end)
    if isinstance(old, datetime) and isinstance(start, datetime):
        zone = old.tzinfo
        start, end = (
            (start.astimezone(zone), end.astimezone(zone))
            if zone
            else (start.replace(tzinfo=None), end.replace(tzinfo=None))
        )
    _set(comp, "DTSTART", start)
    _set(comp, "DURATION", None)
    _set(comp, "DTEND", end)


def rules_of(comp: icalendar.Event) -> list:
    rules = comp.get("RRULE")
    return rules if isinstance(rules, list) else [rules] if rules else []


def _apply_rule(master: icalendar.Event, data: EventIn) -> None:
    """A repeat asked for on a master: its rule gets the frequency and the end of `data`, keeping
    the other parts (days, interval) when the frequency is the same. None asked: left as it is."""
    if data.repeat is None:
        return
    old = rules_of(master)
    first = master.decoded("DTSTART")
    zone = first.tzinfo if isinstance(first, datetime) else None
    floating = isinstance(first, datetime) and first.tzinfo is None
    if not old and data.zone and isinstance(first, datetime):  # a new series: local time zone
        zone = ZoneInfo(data.zone)
    _set(master, "RRULE", rule_for(old[0] if old else None, data, zone, floating))


def _rule_fields(master: icalendar.Event) -> dict:
    rules = rules_of(master)
    first = master.decoded("DTSTART")
    zone = first.tzinfo if isinstance(first, datetime) else None
    return rule_fields(rules[0], zone) if rules else {}


def _stop_before(cal: icalendar.Calendar, master: icalendar.Event, recid: datetime | date) -> None:
    """End the series just before `recid`: UNTIL instead of COUNT, and the exceptions and EXDATEs
    from there on go (they belong to the part that is cut away)."""
    first = master.decoded("DTSTART")
    rule = rules_of(master)[0]
    _set(
        master,
        "RRULE",
        cut_rule(
            rule,
            recid,
            not isinstance(first, datetime),
            isinstance(first, datetime) and first.tzinfo is None,
        ),
    )
    for comp in list(cal.walk("VEVENT")):
        if "RECURRENCE-ID" in comp and _day(comp.decoded("RECURRENCE-ID")) >= _day(recid):
            cal.subcomponents.remove(comp)
    found = master.get("EXDATE")
    if found:
        items = found if isinstance(found, list) else [found]
        keep = [d.dt for item in items for d in item.dts if _day(d.dt) < _day(recid)]
        _set(master, "EXDATE", None)
        if keep:
            master.add("EXDATE", keep)


def _day(value: datetime | date) -> datetime:
    """A recurrence id as a UTC moment (a date is its midnight), to compare with others."""
    value = _utc(value)
    if isinstance(value, datetime):
        return value
    return datetime.combine(value, datetime.min.time(), UTC)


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
        first = comp.decoded("DTSTART")
        # a repeat every hour or faster with a month or day filter can search for years: never walked
        by = ("BYMONTH", "BYMONTHDAY", "BYYEARDAY", "BYWEEKNO")
        if any(
            str((r.get("FREQ") or [""])[0]).upper() in RANK[:3] and any(r.get(n) for n in by)
            for r in rules_of(comp)
        ):
            return True
        if any(rule_never_matches(rule, first) for rule in rules_of(comp)):
            return True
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
        if oversized_zone(obj.data or ""):
            log.warning("left out %s: its time zone data is too large", obj.url)
            continue
        if any(costly(c, end + day) for c in obj.icalendar_instance.walk("VEVENT")):
            log.warning("left out %s: it repeats too often to show", obj.url)
            continue
        kept.append(obj)
    searcher = cal.searcher(start=start, end=end, event=True, expand=True)
    tags = {str(obj.url): _etag_of(obj) for obj in kept}
    found = filter_search_results(kept, searcher, post_filter=True)
    for obj in found:  # an expanded occurrence keeps the etag of the resource it came from
        if not _etag_of(obj) and tags.get(str(obj.url)):
            obj.props = {**(getattr(obj, "props", None) or {}), "{DAV:}getetag": tags[str(obj.url)]}
    return found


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


def _shift_series(
    cal: icalendar.Calendar, master: icalendar.Event, shift: timedelta, zone: tzinfo | None
) -> None:
    """Move the overrides and the EXDATE and RDATE of a series by `shift` in wall time in `zone`,
    so they stay on the moved occurrences. An override that only had its text edited moves its
    times with it; one with times of its own keeps them."""

    def later(value):
        if not isinstance(value, datetime):
            return value
        wall = _utc(value).astimezone(zone or UTC).replace(tzinfo=None) + shift
        return wall.replace(tzinfo=zone) if zone else wall

    for comp in cal.walk("VEVENT"):
        if comp is master or "RECURRENCE-ID" not in comp:
            continue
        recid = comp.decoded("RECURRENCE-ID")
        start, end = comp.decoded("DTSTART"), _end_of(comp)
        _set(comp, "RECURRENCE-ID", later(recid))
        if _utc(start) == _utc(recid):
            _times(comp, later(start), later(end))
    for name in ("EXDATE", "RDATE"):
        found = master.get(name)
        if found:
            items = found if isinstance(found, list) else [found]
            _set(master, name, None)
            master.add(name, [later(d.dt) for item in items for d in item.dts])


def _slot_of(cal, recid, data: EventIn, zone: tzinfo | None):
    """Start and end of the split occurrence's original slot, moved by the edit in wall time."""
    if not isinstance(data.start, datetime):
        return recid, recid + (data.end - data.start)

    def local(value) -> datetime:
        return _utc(value).astimezone(zone or UTC).replace(tzinfo=None)

    moved = _override_of(cal, recid)
    shift = local(data.start) - local(moved.decoded("DTSTART") if moved is not None else recid)
    begin = local(recid) + shift
    back = lambda v: v.replace(tzinfo=zone or UTC)
    return back(begin), back(begin + (local(data.end) - local(data.start)))


def _merged(old: icalendar.Calendar, text: str) -> str:
    """`text` is the new content of a stored event. When it holds only changed occurrences, they
    replace those of the stored series and its master stays; otherwise it replaces everything."""
    new = icalendar.Calendar.from_ical(text)
    parts = list(new.walk("VEVENT"))
    if not parts or any("RECURRENCE-ID" not in part for part in parts):
        return text
    merged = copy.deepcopy(old)
    for part in parts:
        when = _utc(part.decoded("RECURRENCE-ID"))
        mine = _override_of(merged, when)
        if mine is not None:
            if int(part.get("SEQUENCE", 0)) < int(mine.get("SEQUENCE", 0)):
                continue  # the stored change is newer
            merged.subcomponents.remove(mine)
        merged.add_component(copy.deepcopy(part))
    have = {str(z.get("TZID")) for z in merged.walk("VTIMEZONE")}
    for zone in new.walk("VTIMEZONE"):
        if str(zone.get("TZID")) not in have:
            merged.add_component(copy.deepcopy(zone))
    return merged.to_ical().decode()


class GetCTag(ValuedBaseElement):
    tag = "{http://calendarserver.org/ns/}getctag"


_INVITE_LOCKS: dict[str, asyncio.Lock] = {}


class CalDavCalendar:
    def __init__(self, account_id: str, accounts: HubAccounts) -> None:
        self._account_id = account_id
        self._accounts = accounts

    async def _run(self, work: Callable[[DAVClient], Any]) -> Any:
        creds = await self._accounts.creds(self._account_id)
        host = urlsplit(creds["caldav"]["url"]).hostname or ""
        try:  # checked again and pinned: the name may have moved since the hub checked it
            addresses = await blocked_hosts.pinned(host)
        except blocked_hosts.Blocked:
            raise ProviderError("unreachable", blocked_hosts.REFUSED) from None
        except OSError:
            raise ProviderError("unreachable", "Could not reach the CalDAV server.") from None

        def job() -> Any:
            client = _Client(
                url=creds["caldav"]["url"],
                username=creds.get("username"),
                password=creds.get("password"),
                timeout=PROVIDER_SECONDS,
                enable_rfc6764=False,
                addresses=addresses,
            )
            try:
                return work(client)
            finally:
                client.close()

        try:
            return await asyncio.wait_for(asyncio.to_thread(job), PROVIDER_SECONDS * 2)
        except Exception as exc:  # noqa: BLE001 - every failure becomes a plain ProviderError
            problem = _mapped(exc)
            if problem.code == "unreachable" and (hint := blocked_hosts.loopback_hint(host)):
                problem = ProviderError("unreachable", problem.message + hint)
            if problem.code == "sign_in_expired":
                self._accounts.forget(self._account_id)
            raise problem from None

    async def _me(self) -> tuple[set[str], dict]:
        creds = await self._accounts.creds(self._account_id)
        return _mine(creds), creds

    async def calendars(self) -> list[CalendarInfo]:
        me, _ = await self._me()

        def work(client: DAVClient) -> list[CalendarInfo]:
            principal = client.principal()
            props = [DisplayName(), CalendarColor(), GetCTag(), SyncToken()]
            try:  # one request for every calendar's name, colour and ctag
                every = principal.calendar_home_set._query_properties(props, 1).expand_simple_props(
                    props
                )
            except Exception:  # noqa: BLE001 (a server that won't: one request per calendar below)
                every = {}
            invites = bool(me) and _schedules(client, principal)
            found = []
            for cal in principal.calendars():
                got = every.get(unquote(cal.url.path)) or every.get(cal.url.path)
                if got is None:
                    got = cal.get_properties(props) or {}
                colour = got.get(CalendarColor.tag)
                version = got.get(GetCTag.tag) or got.get(SyncToken.tag)
                found.append(
                    CalendarInfo(
                        id=str(cal.url),
                        name=got.get(DisplayName.tag)
                        or str(cal.url).rstrip("/").rsplit("/", 1)[-1],
                        colour=(colour or DEFAULT_COLOUR)[:7],
                        writable=_can_write(cal),
                        version=str(version) if version else None,
                        invites=invites,
                    )
                )
            return found

        return await self._run(work)

    async def events(self, calendar_id: str, start: datetime, end: datetime) -> list[Event]:
        me, _ = await self._me()

        def work(client: DAVClient) -> list[Event]:
            found = _expanded(client.calendar(url=calendar_id), start, end)
            out = []
            for obj in found:
                for comp in obj.icalendar_instance.walk("VEVENT"):
                    try:
                        out.append(_event_of(str(obj.url), comp, me, _etag_of(obj)))
                    except Exception:  # noqa: BLE001 (one unreadable event must not hide the rest)
                        log.warning("left out an event of %s: it can't be read", obj.url)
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

    async def get_event(
        self, calendar_id: str, event_id: str, with_rule: bool = False
    ) -> Event | None:
        href, _, text = event_id.partition("|")
        recid = parse_recurrence_id(text)
        me, _ = await self._me()

        def work(client: DAVClient) -> Event | None:
            try:
                obj = self._load(client, calendar_id, href)
                # a file with only a changed occurrence has no master: the rule stays empty
                master = next(
                    (c for c in obj.icalendar_instance.walk("VEVENT") if "RECURRENCE-ID" not in c),
                    None,
                )
                rule = _rule_fields(master) if with_rule and master is not None else {}

                def shown(event: Event) -> Event:
                    for name, value in rule.items():
                        setattr(event, name, value)
                    return event

                if recid is None:
                    if master is None:
                        return None
                    return shown(_event_of(href, master, me, _etag_of(obj)))
                # A moved occurrence is no longer at its original time: its own override has the times.
                override = _override_of(obj.icalendar_instance, recid)
                if override is not None:
                    return shown(_event_of(href, override, me, _etag_of(obj)))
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
                    event = _event_of(str(obj.url), comp, me, _etag_of(obj))
                    if event.id == event_id:
                        return shown(event)
            return None

        try:
            return await self._run(work)
        except ProviderError as exc:
            if exc.code == "not_found":
                return None
            raise

    async def create(self, calendar_id: str, data: EventIn) -> Event:
        me, creds = await self._me()
        organizer = _organizer_of(me, creds) if data.guests else ""

        def work(client: DAVClient) -> Event:
            cal = client.calendar(url=calendar_id)
            if data.uid:  # a retry of a create that may have reached the server
                try:
                    old = cal.event_by_uid(data.uid)
                except error.NotFoundError:
                    pass
                else:
                    return self._made(str(old.url), _master_of(old.icalendar_instance), data, me)
            ics = icalendar.Calendar()
            ics.add("PRODID", "-//OmniKrux//Calendar//EN")
            ics.add("VERSION", "2.0")
            comp = icalendar.Event()
            comp.add("UID", data.uid or str(uuid.uuid4()))
            comp.add("DTSTAMP", now())
            _text(comp, data)
            start, end = _utc(data.start), _utc(data.end)
            if data.repeat:
                zone = ZoneInfo(data.zone) if data.zone and isinstance(start, datetime) else None
                if zone:  # a series keeps its local time
                    start, end = start.astimezone(zone), end.astimezone(zone)
                comp.add("RRULE", rule_for(None, data, zone))
            comp.add("DTSTART", start)
            comp.add("DTEND", end)
            if data.guests:
                _set_guests(comp, data.guests, me, organizer)
            ics.add_component(comp)
            ics.add_missing_timezones()
            saved = cal.save_event(ics.to_ical().decode())
            return self._made(str(saved.url), comp, data, me, _etag_of(saved))

        return await self._run(work)

    @staticmethod
    def _made(
        url: str, comp: icalendar.Event, data: EventIn, me: set[str], etag: str | None = None
    ) -> Event:
        event = _event_of(url, comp, me, etag)
        if data.repeat:
            event.id += recurrence_id(event.start)
            event.series_id = url
        return event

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
                found = cal.event_by_uid(uid)
                href = str(found.url)
                ics_text = _merged(found.icalendar_instance, ics)
            except error.NotFoundError:
                href, ics_text = f"{str(cal.url).rstrip('/')}/{uuid.uuid4()}.ics", ics
            # a raw PUT: the library would raise SEQUENCE on save, and the invite's own must stay
            answer = client.put(href, ics_text, {"Content-Type": 'text/calendar; charset="utf-8"'})
            if answer.status not in (200, 201, 204):
                raise error.PutError(f"HTTP {answer.status}")
            return f"{href}|"

        # One accept at a time per invite: two quick accepts would both find nothing and add twice.
        # shortcut: a lock per UID kept for the life of the process, one small object per invite accepted.
        async with _INVITE_LOCKS.setdefault(f"{calendar_id}|{uid}", asyncio.Lock()):
            return await self._run(work)

    @staticmethod
    def _edit_all(cal, master, recid, data: EventIn):
        """The new start and end of a series edited as a whole through one occurrence: the master
        moves by the same local time of day, and its overrides and EXDATEs go along."""
        master_start = _utc(master.decoded("DTSTART"))
        if recid is None and "RRULE" not in master:
            return data.start, data.end
        moved = _override_of(cal, recid) if recid is not None else None
        now_start = _utc(moved.decoded("DTSTART")) if moved is not None else None
        own = master.decoded("DTSTART")
        zone = own.tzinfo if isinstance(own, datetime) else None
        start, end, shift = shifted_series(
            now_start or recid or master_start, master_start, data, zone
        )
        if shift:
            _shift_series(cal, master, shift, zone)
            if moved is not None:
                _times(moved, data.start, data.end)
        return start, end

    def _split(self, client: DAVClient, calendar_id: str, obj, data: EventIn, recid, me: set[str]):
        """ "This and following": the new series is written first, then the old one is cut short,
        so a failure in between never loses events (the new one is taken back again)."""
        cal = obj.icalendar_instance
        if any(_attendees_of(c) for c in cal.walk("VEVENT")):  # a copy would invite them again
            raise ProviderError("rejected", SPLIT_REFUSED)
        master = _master_of(cal)
        first = master.decoded("DTSTART")
        rule = rules_of(master)[0]
        new = copy.deepcopy(cal)
        new_master = _master_of(new)
        uid = str(uuid.uuid4())
        for comp in new.walk("VEVENT"):
            _set(comp, "UID", uid)
        self._edit_all(new, new_master, recid, data)  # also checks the move stays on the same day
        _text(new_master, data)
        # The new series starts at the split occurrence's original slot, shifted like its copied
        # overrides and EXDATEs, so a moved occurrence does not drag the whole series along.
        start, end = _slot_of(
            cal, recid, data, first.tzinfo if isinstance(first, datetime) else None
        )
        _times(new_master, start, end)
        begins = _day(start)
        for comp in list(new.walk("VEVENT")):
            if "RECURRENCE-ID" not in comp:
                continue
            at = _day(comp.decoded("RECURRENCE-ID"))
            if at < begins:
                new.subcomponents.remove(comp)
            elif at == begins:  # the split occurrence's own changed copy stays, with the new values
                _text(comp, data)
                _times(comp, data.start, data.end)
        found = new_master.get("EXDATE")
        if found:
            items = found if isinstance(found, list) else [found]
            _set(new_master, "EXDATE", None)
            keep = [d.dt for item in items for d in item.dts if _day(d.dt) > begins]
            if keep:
                new_master.add("EXDATE", keep)
        data = split_data(data, rule, first, recid)  # "After N times" counts the whole series
        if data.repeat:
            _apply_rule(new_master, data)
        elif rule.get("COUNT"):  # the times left from here on
            left = int(rule["COUNT"][0]) - count_before(rule, first, recid)
            _set(new_master, "RRULE", {**rule, "COUNT": [max(left, 1)]})
        cal_obj = client.calendar(url=calendar_id)
        saved = cal_obj.save_event(new.to_ical().decode())
        try:
            self._cut(obj, cal, master, recid)
        except Exception as exc:  # noqa: BLE001 - mapped below, whatever it was
            problem = _mapped(exc)
            if problem.code not in CERTAIN:  # the cut may have landed: keep both, say so
                raise ProviderError("split_failed", SPLIT_UNSURE) from None
            try:
                saved.delete()
            except Exception:  # noqa: BLE001
                raise ProviderError("split_failed", SPLIT_HALF) from None
            if problem.code in ("conflict", "sign_in_expired"):
                raise problem from None
            raise ProviderError("split_failed", SPLIT_FAILED) from None
        event = _event_of(str(saved.url), new_master, me, _etag_of(saved))
        event.id += recurrence_id(event.start)
        event.series_id = str(saved.url)
        return event

    @staticmethod
    def _cut(obj, cal, master, recid) -> None:
        """Remove the series from `recid` on: nothing before it left means the whole resource goes."""
        if _day(master.decoded("DTSTART")) >= _day(recid):
            tag = _etag_of(obj)  # a resource changed meanwhile must not be deleted
            answer = obj.client.delete(str(obj.url), {"If-Match": tag} if tag else None)
            if answer.status == 412:
                raise error.ETagMismatchError("changed meanwhile")
            if answer.status not in (200, 202, 204):
                raise error.DeleteError(f"HTTP {answer.status}")
            return
        _stop_before(cal, master, recid)
        obj.save(precondition="etag", increase_seqno=False)

    async def update(self, calendar_id: str, event_id: str, data: EventIn, scope: Scope) -> Event:
        href, _, text = event_id.partition("|")
        recid = parse_recurrence_id(text)
        me, creds = await self._me()
        organizer = _organizer_of(me, creds) if data.guests else ""

        def work(client: DAVClient) -> Event:
            obj = self._load(client, calendar_id, href)
            cal = obj.icalendar_instance
            master = _master_of(cal)
            if scope == "following" and recid is not None and rules_of(master):
                return self._split(client, calendar_id, obj, data, recid, me)
            # who the opened occurrence had, read before a whole-series edit moves the overrides
            seen = _override_of(cal, recid) if recid is not None else None
            shown = {_address(w) for w in _attendees_of(seen)} if seen is not None else set()
            fresh = False
            if recid is None or scope != "this":
                start, end = self._edit_all(cal, master, recid, data)
                if (
                    data.repeat
                    and data.zone
                    and not rules_of(master)
                    and isinstance(start, datetime)
                ):
                    zone = ZoneInfo(data.zone)  # a new series keeps its local time, like create
                    start, end = _utc(start).astimezone(zone), _utc(end).astimezone(zone)
                    fresh = True
                target = master
                _apply_rule(master, data)
            else:
                target = _override_of(cal, recid)
                if target is None:
                    target = copy.deepcopy(master)
                    for name in ("RRULE", "RDATE", "EXDATE"):
                        _set(target, name, None)
                    _set(target, "RECURRENCE-ID", recid)
                    cal.add_component(target)
                start, end = data.start, data.end
            _text(target, data)
            if fresh:  # a new series, moved into its zone: written as it is, with its time zone
                _set(target, "DTSTART", start)
                _set(target, "DURATION", None)
                _set(target, "DTEND", end)
                cal.add_missing_timezones()
            else:
                _times(target, start, end)
            if data.guests is not None:
                had = {_address(w) for w in _attendees_of(target)} | shown
                _set_guests(target, data.guests, me, organizer)
                if target is master:  # its changed events get the same additions and removals,
                    for comp in cal.walk("VEVENT"):  # and keep anyone invited to them alone
                        if comp is master:
                            continue
                        theirs = [_address(w) for w in _attendees_of(comp)]
                        kept = [
                            a for a in theirs if "@" in a and (a in data.guests or a not in had)
                        ]
                        _set_guests(comp, list(dict.fromkeys(kept + data.guests)), me, organizer)
            # every save says it is newer: guests' clients ignore an update that is not
            _set(target, "SEQUENCE", int(target.get("SEQUENCE", 0)) + 1)
            _set(target, "DTSTAMP", now())
            obj.save(precondition="etag", increase_seqno=False)
            return _event_of(href, target, me, _etag_of(obj))

        return await self._run(work)

    async def answer(self, calendar_id: str, event_id: str, answer: Answer, scope: Scope) -> Event:
        href, _, text = event_id.partition("|")
        recid = parse_recurrence_id(text)
        me, _ = await self._me()

        def work(client: DAVClient) -> Event:
            obj = self._load(client, calendar_id, href)
            cal = obj.icalendar_instance
            every = list(cal.walk("VEVENT"))
            if recid is None or scope == "all":
                targets = every
            else:
                target = _override_of(cal, recid)
                if target is None:
                    master = _master_of(cal)
                    target = copy.deepcopy(master)
                    for name in ("RRULE", "RDATE", "EXDATE"):
                        _set(target, name, None)
                    _set(target, "RECURRENCE-ID", recid)
                    length = _end_of(master) - master.decoded("DTSTART")
                    _times(target, recid, recid + length)
                    cal.add_component(target)
                targets = [target]
            mine = [w for c in targets for w in _attendees_of(c) if _address(w) in me]
            if not mine:
                raise ProviderError("rejected", NOT_INVITED)
            for who in mine:
                who.params["PARTSTAT"] = PARTSTAT[answer]
            obj.save(precondition="etag", increase_seqno=False)
            return _event_of(href, targets[0], me, _etag_of(obj))

        return await self._run(work)

    async def delete(self, calendar_id: str, event_id: str, scope: Scope) -> None:
        href, _, text = event_id.partition("|")
        recid = parse_recurrence_id(text)

        def work(client: DAVClient) -> None:
            obj = self._load(client, calendar_id, href)
            cal = obj.icalendar_instance
            if recid is None or scope == "all":
                obj.delete()
                return
            if scope == "following" and rules_of(_master_of(cal)):
                self._cut(obj, cal, _master_of(cal), recid)
                return
            override = _override_of(cal, recid)
            if override is not None:
                cal.subcomponents.remove(override)
            _master_of(cal).add("EXDATE", recid)
            obj.save(precondition="etag", increase_seqno=False)

        await self._run(work)
