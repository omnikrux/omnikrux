"""Microsoft 365 calendars over Microsoft Graph.

- Calendars: `/me/calendars`; writable from `canEdit`.
- Events: `calendarView` with `Prefer: outlook.timezone="UTC"`, following `@odata.nextLink`
  only when it starts with the configured base (a link to another host is never followed
  with the token). An occurrence has `seriesMasterId`.
- Scope "this" changes the occurrence's own id; scope "all" changes the series master, moving
  only the time of day.
- All-day events: the date part of `start.dateTime`, taken as is.

- A repeating event is created in the zone of the request (`recurrenceTimeZone` too). A series'
  times are written again only when they changed, and then in the zone it was created in
  (`originalStartTimeZone`), so it keeps its local time across daylight saving.
"""

import copy
import re
from datetime import UTC, date, datetime, timedelta, tzinfo
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiohttp

from omnikrux.calendar.accounts import HubAccounts
from omnikrux.calendar.providers import (
    DEFAULT_COLOUR,
    NOT_INVITED,
    SERIES_MOVE,
    SPLIT_REFUSED,
    Answer,
    CalendarInfo,
    Event,
    EventIn,
    Guest,
    ProviderError,
    Scope,
    as_utc,
    guest_list,
    shifted_series,
    undo_split,
    zone_named,
)
from omnikrux.calendar.providers.http import Bearer

# Text bodies: an HTML description would otherwise come back as the first 255 characters only.
TEXT_BODY = 'outlook.body-content-type="text"'
UTC_HEADER = {"Prefer": f'outlook.timezone="UTC", {TEXT_BODY}'}
# What a split copies into the new series; guests and meeting links are never copied.
PLAIN = (
    "isReminderOn",
    "reminderMinutesBeforeStart",
    "categories",
    "importance",
    "sensitivity",
    "showAs",
)
KINDS = {
    "daily": "daily",
    "weekly": "weekly",
    "absoluteMonthly": "monthly",
    "absoluteYearly": "yearly",
}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_FRACTION = re.compile(r"(\.\d{6})\d+")


# Graph names zones the Windows way; the usual ones, as IANA names. Any other name is refused
# where the day of a split or cut depends on it. shortcut: the common zones only, add one on request.
WINDOWS_ZONES = {
    "Dateline Standard Time": "Etc/GMT+12",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "Alaskan Standard Time": "America/Anchorage",
    "Pacific Standard Time": "America/Los_Angeles",
    "Mountain Standard Time": "America/Denver",
    "US Mountain Standard Time": "America/Phoenix",
    "Central Standard Time": "America/Chicago",
    "Canada Central Standard Time": "America/Regina",
    "Central America Standard Time": "America/Guatemala",
    "Eastern Standard Time": "America/New_York",
    "US Eastern Standard Time": "America/Indianapolis",
    "Atlantic Standard Time": "America/Halifax",
    "Newfoundland Standard Time": "America/St_Johns",
    "SA Eastern Standard Time": "America/Cayenne",
    "E. South America Standard Time": "America/Sao_Paulo",
    "Argentina Standard Time": "America/Buenos_Aires",
    "SA Pacific Standard Time": "America/Bogota",
    "Mexico Standard Time": "America/Mexico_City",
    "UTC": "UTC",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "Romance Standard Time": "Europe/Paris",
    "E. Europe Standard Time": "Europe/Chisinau",
    "GTB Standard Time": "Europe/Bucharest",
    "FLE Standard Time": "Europe/Kiev",
    "Turkey Standard Time": "Europe/Istanbul",
    "Russian Standard Time": "Europe/Moscow",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Egypt Standard Time": "Africa/Cairo",
    "Israel Standard Time": "Asia/Jerusalem",
    "Arab Standard Time": "Asia/Riyadh",
    "Arabian Standard Time": "Asia/Dubai",
    "India Standard Time": "Asia/Calcutta",
    "Pakistan Standard Time": "Asia/Karachi",
    "Singapore Standard Time": "Asia/Singapore",
    "China Standard Time": "Asia/Shanghai",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "E. Australia Standard Time": "Australia/Brisbane",
    "New Zealand Standard Time": "Pacific/Auckland",
}


def _zone(name: str | None) -> tzinfo | None:
    return zone_named(name) or zone_named(WINDOWS_ZONES.get(name or ""))


def _zone_for_day(name: str | None) -> tzinfo | None:
    """The zone the day of a split or cut is counted in: None for a series without one (UTC);
    a name Calendar can't read is refused, a wrong day would delete or keep the wrong events."""
    if name and _zone(name) is None:
        raise ProviderError("series_move", SERIES_MOVE)
    return _zone(name)


def _moment(edge: dict) -> datetime:
    text = _FRACTION.sub(r"\1", edge["dateTime"])
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def _edge(moment: datetime | date, zone: str | None = None) -> dict:
    if isinstance(moment, datetime) and zone:
        local = as_utc(moment).astimezone(ZoneInfo(zone))
        return {"dateTime": local.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": zone}
    if isinstance(moment, datetime):
        return {"dateTime": as_utc(moment).strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": "UTC"}
    return {"dateTime": f"{moment.isoformat()}T00:00:00", "timeZone": "UTC"}


SHOWN = {"accepted": "accepted", "tentativelyAccepted": "maybe", "declined": "declined"}
ANSWER_CALLS = {"accepted": "accept", "maybe": "tentativelyAccept", "declined": "decline"}


def _guest(raw: dict, me: str | None, organizer: bool = False) -> Guest:
    who = raw["emailAddress"]
    return Guest(
        address=who["address"],
        name=who.get("name") if who.get("name") != who["address"] else None,
        answer="accepted" if organizer else SHOWN.get((raw.get("status") or {}).get("response")),
        organizer=organizer,
        me=who["address"].lower() == me,
    )


def _people(raw: dict, me: str | None) -> dict:
    """guests, invited and my_answer of an event. Graph does not mark "me" in the list, so my
    own row is matched on the account's address; my answer is the event's `responseStatus`."""
    listed = [
        a
        for a in raw.get("attendees") or []
        if (a.get("emailAddress") or {}).get("address") and a.get("type") != "resource"
    ]
    by = raw.get("organizer") or {}
    organizer = (
        _guest(by, me, organizer=True) if (by.get("emailAddress") or {}).get("address") else None
    )
    guests = guest_list(organizer, [_guest(a, me) for a in listed])
    invited = bool(guests) and not raw.get("isOrganizer", True)
    mine = SHOWN.get((raw.get("responseStatus") or {}).get("response"), "none")
    if invited:
        for guest in guests:
            if guest.me and mine != "none":
                guest.answer = mine
    return {"guests": guests, "invited": invited, "my_answer": mine if invited else None}


def _attendees(old: dict | None, wanted: list[str]) -> list[dict]:
    """The attendee list for `wanted`: who stays keeps their entry, rooms stay."""
    have = {
        (a.get("emailAddress") or {}).get("address", "").lower(): a
        for a in (old or {}).get("attendees") or []
    }
    kept = [a for k, a in have.items() if a.get("type") == "resource" or k in wanted]
    new = [{"emailAddress": {"address": a}, "type": "required"} for a in wanted if a not in have]
    return kept + new


def _same_text(stored: dict | None, sent: str | None) -> bool:
    if not stored or stored.get("contentType") != "text":
        return False  # an HTML copy that was not converted is never compared: keep it unless told otherwise
    clean = lambda t: (t or "").replace("\r\n", "\n").strip()
    return clean(stored.get("content")) == clean(sent)


def parse_event(raw: dict, me: str | None = None) -> Event:
    all_day = bool(raw.get("isAllDay"))
    start, end = _moment(raw["start"]), _moment(raw["end"])
    body = raw.get("body") or {}
    text = body.get("content") if body.get("contentType") == "text" else raw.get("bodyPreview")
    return Event(
        id=raw["id"],
        series_id=raw.get("seriesMasterId"),
        title=raw.get("subject") or "(No title)",
        start=start.date() if all_day else start,
        end=end.date() if all_day else end,
        all_day=all_day,
        description=text or None,
        location=(raw.get("location") or {}).get("displayName") or None,
        etag=raw.get("@odata.etag"),
        status=(
            "cancelled"
            if raw.get("isCancelled")
            else "declined"
            if (raw.get("responseStatus") or {}).get("response") == "declined"
            else None
        ),
        free=raw.get("showAs") in ("free", "workingElsewhere"),
        **_people(raw, me),
    )


def _recurrence(data: EventIn) -> dict | None:
    if data.repeat is None:
        return None
    first = data.start
    if isinstance(first, datetime):  # the day it starts on where the person is
        first = (first.astimezone(ZoneInfo(data.zone)) if data.zone else first).date()
    pattern = {
        "daily": {"type": "daily", "interval": 1},
        "weekly": {"type": "weekly", "interval": 1, "daysOfWeek": [WEEKDAYS[first.weekday()]]},
        "monthly": {"type": "absoluteMonthly", "interval": 1, "dayOfMonth": first.day},
        "yearly": {
            "type": "absoluteYearly",
            "interval": 1,
            "dayOfMonth": first.day,
            "month": first.month,
        },
    }[data.repeat]
    window = {"type": "noEnd", "startDate": first.isoformat()}
    if data.until:
        window |= {"type": "endDate", "endDate": data.until.isoformat()}
    elif data.count:
        window |= {"type": "numbered", "numberOfOccurrences": data.count}
    if data.zone and isinstance(data.start, datetime):
        window["recurrenceTimeZone"] = data.zone
    return {"pattern": pattern, "range": window}


def _fields(master: dict) -> dict:
    """repeat, until and count of a series master's recurrence."""
    rec = master.get("recurrence")
    if not rec:
        return {}
    pattern, window = rec["pattern"], rec["range"]
    kind = KINDS.get(pattern.get("type"), "custom")
    if pattern.get("interval", 1) != 1:
        kind = "custom"
    until = date.fromisoformat(window["endDate"]) if window.get("type") == "endDate" else None
    count = window.get("numberOfOccurrences") if window.get("type") == "numbered" else None
    return {"repeat": kind, "until": until, "count": count}


def _renewed(old: dict | None, data: EventIn, start_date: str | None = None) -> dict:
    """The recurrence `data` asks for: the same kind keeps its pattern (days, interval) and only
    the end changes; another kind starts a plain one."""
    new = _recurrence(data)
    if old and KINDS.get(old["pattern"].get("type")) == data.repeat:
        window = {
            k: v for k, v in old["range"].items() if k not in ("endDate", "numberOfOccurrences")
        }
        window.update(
            {k: v for k, v in new["range"].items() if k not in ("startDate", "recurrenceTimeZone")}
        )
        return {"pattern": old["pattern"], "range": window}
    if old and start_date:
        new["range"]["startDate"] = start_date
    return new


class GraphCalendar:
    def __init__(
        self,
        account_id: str,
        accounts: HubAccounts,
        http: aiohttp.ClientSession,
        base: str,
        address: str | None = None,
    ) -> None:
        self._me = address.lower() if address else None
        self._api = Bearer(account_id, accounts, http, "Microsoft 365")
        self._base = base.rstrip("/")

    async def _pages(self, url: str, params: dict | None = None) -> list[dict]:
        items: list[dict] = []
        next_url: str | None = url
        while next_url:
            page = await self._api.call(
                "GET", next_url, params=params if next_url == url else None, headers=UTC_HEADER
            )
            items.extend(page.get("value", []))
            link = page.get("@odata.nextLink")
            next_url = link if isinstance(link, str) and link.startswith(self._base + "/") else None
        return items

    async def calendars(self) -> list[CalendarInfo]:
        return [
            CalendarInfo(
                id=item["id"],
                name=item.get("name") or item["id"],
                colour=item.get("hexColor") or DEFAULT_COLOUR,
                writable=bool(item.get("canEdit")),
                invites=bool(item.get("canEdit")),
                own=bool(item.get("canShare", True)),  # only the creator can share a calendar
            )
            for item in await self._pages(f"{self._base}/me/calendars")
        ]

    async def events(self, calendar_id: str, start: datetime, end: datetime) -> list[Event]:
        items = await self._pages(
            f"{self._base}/me/calendars/{quote(calendar_id, safe='')}/calendarView",
            {
                "startDateTime": as_utc(start).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "endDateTime": as_utc(end).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "$top": "100",
            },
        )
        out = []
        for item in items:
            if item.get("isCancelled"):
                continue
            try:
                out.append(parse_event(item, self._me))
            except (KeyError, ValueError, TypeError, AttributeError):
                pass  # one event that can't be read must not hide the calendar
        return out

    def _event_url(self, event_id: str) -> str:
        return f"{self._base}/me/events/{quote(event_id, safe='')}"

    async def _raw(self, event_id: str, zone: str = "UTC", text: bool = True) -> dict | None:
        prefer = f'outlook.timezone="{zone}"' + (f", {TEXT_BODY}" if text else "")
        try:
            return await self._api.call(
                "GET", self._event_url(event_id), headers={"Prefer": prefer}
            )
        except ProviderError as exc:
            if exc.code == "not_found":
                return None
            raise

    async def get_event(
        self, calendar_id: str, event_id: str, with_rule: bool = False
    ) -> Event | None:
        raw = await self._raw(event_id)
        if not raw or raw.get("isCancelled"):
            return None
        event = parse_event(raw, self._me)
        if with_rule:  # one more request, only for the edit form
            master = raw
            if not raw.get("recurrence") and raw.get("seriesMasterId"):
                master = await self._raw(raw["seriesMasterId"]) or {}
            for name, value in _fields(master).items():
                setattr(event, name, value)
        return event

    def _body(self, data: EventIn) -> dict:
        zone = data.zone if data.repeat and not data.all_day else None
        body: dict = {
            "isAllDay": data.all_day,
            "start": _edge(data.start, zone),
            "end": _edge(data.end, zone),
        }
        if not data.keep_text:
            body["subject"] = data.title
            body["body"] = {"contentType": "text", "content": data.description or ""}
            body["location"] = {"displayName": data.location or ""}
        return body

    async def create(self, calendar_id: str, data: EventIn) -> Event:
        body = self._body(data)
        if (recurrence := _recurrence(data)) is not None:
            body["recurrence"] = recurrence
        if data.uid:  # Graph keeps one event for a retried create with the same id
            body["transactionId"] = data.uid
        if data.guests:
            body["attendees"] = _attendees(None, data.guests)
        raw = await self._api.call(
            "POST",
            f"{self._base}/me/calendars/{quote(calendar_id, safe='')}/events",
            json=body,
            headers=UTC_HEADER,
        )
        return parse_event(raw, self._me)

    async def update(self, calendar_id: str, event_id: str, data: EventIn, scope: Scope) -> Event:
        body = self._body(data)
        target = event_id
        if scope != "this":
            occurrence = await self._raw(event_id)
            if occurrence is None:
                raise ProviderError("not_found", "This event is no longer in the calendar.")
            master_id = occurrence.get("seriesMasterId")
            if master_id:
                # as stored (HTML kept): a split copies the series' own description
                master = await self._raw(master_id, text=scope != "following")
                if master is None:
                    raise ProviderError("not_found", "This event is no longer in the calendar.")
                if scope == "following" and master.get("recurrence"):
                    return await self._split(calendar_id, occurrence, master, data)
                moment = lambda e: _moment(e).date() if occurrence.get("isAllDay") else _moment(e)
                was = moment(master["start"]), moment(master["end"])
                zone = _zone(master.get("originalStartTimeZone")) or zone_named(data.zone)
                start, end, _ = shifted_series(moment(occurrence["start"]), was[0], data, zone)
                if (start, end) == was and not data.repeat:
                    del body["start"], body["end"]  # the series keeps its own times and zone
                else:
                    await self._write_times(body, master_id, master, start, end)
                if data.repeat:
                    first = (master.get("recurrence") or {}).get("range", {}).get("startDate")
                    body["recurrence"] = _renewed(master.get("recurrence"), data, first)
                target = master_id
            elif data.repeat:  # a single event that starts to repeat
                body["recurrence"] = _recurrence(data)
        if data.guests is not None or "body" in body:
            current = await self._raw(target)
            if data.guests is not None:
                body["attendees"] = _attendees(current, data.guests)
            # an untouched description is not sent back: Outlook keeps its own (HTML) copy
            if "body" in body and current and _same_text(current.get("body"), data.description):
                del body["body"]
        raw = await self._api.call("PATCH", self._event_url(target), json=body, headers=UTC_HEADER)
        return parse_event(raw, self._me)

    async def answer(self, calendar_id: str, event_id: str, answer: Answer, scope: Scope) -> Event:
        raw = await self._raw(event_id)
        if raw is not None and scope == "all" and raw.get("seriesMasterId"):
            raw = await self._raw(raw["seriesMasterId"])
        if raw is None:
            raise ProviderError("not_found", "This event is no longer in the calendar.")
        if parse_event(raw, self._me).my_answer is None:
            raise ProviderError("rejected", NOT_INVITED)
        await self._api.call(
            "POST",
            f"{self._event_url(raw['id'])}/{ANSWER_CALLS[answer]}",
            json={"sendResponse": True},
        )
        # Microsoft applies the answer later and may drop a declined meeting, so a read now
        # would show the old answer or nothing: what it accepted is what we sent.
        said = {"response": "tentativelyAccepted" if answer == "maybe" else answer}
        listed = [
            {**a, "status": said}
            if ((a.get("emailAddress") or {}).get("address") or "").lower() == self._me
            else a
            for a in raw.get("attendees") or []
        ]
        return parse_event({**raw, "responseStatus": said, "attendees": listed}, self._me)

    async def _changed_after(self, master: dict, at: date) -> bool:
        """Whether the series has a changed or deleted occurrence from `at` on: they would stay
        with the old series. Graph lists them on the master."""
        found = await self._api.call(
            "GET",
            self._event_url(master["id"]),
            params={
                "$select": "cancelledOccurrences",
                "$expand": "exceptionOccurrences($select=start)",
            },
        )
        cut = at.isoformat()
        for name in ("cancelledOccurrences", "exceptionOccurrences"):
            for item in (found or {}).get(name) or []:
                text = (
                    item
                    if isinstance(item, str)
                    else str((item.get("start") or {}).get("dateTime"))
                )
                day = text[-10:] if isinstance(item, str) else text[:10]
                if not day[:4].isdigit() or day >= cut:  # one that can't be read: refuse
                    return True
        return False

    async def _split(
        self, calendar_id: str, occurrence: dict, master: dict, data: EventIn
    ) -> Event:
        """ "This and following": the new series is written first, then the old one is cut short;
        if that surely fails the new one is taken back, after an unclear failure both stay. The new
        series copies the plain fields; a series with guests, a meeting link, attachments or later
        changed occurrences is refused. A number of times is refused too: the count of what
        came before is not checked against a real account yet (shortcut: allow once checked)."""
        all_day = bool(occurrence.get("isAllDay"))
        name = master.get("originalStartTimeZone")
        zone = _zone_for_day(name) or zone_named(data.zone)
        moment = lambda e: _moment(e).date() if all_day else _moment(e)
        at, first = moment(occurrence["start"]), moment(master["start"])
        shifted_series(at, at, data, zone)  # same day only
        day = lambda m: m.astimezone(zone or UTC).date() if isinstance(m, datetime) else m
        old = master["recurrence"]
        if data.count or (not data.repeat and old["range"].get("type") == "numbered"):
            raise ProviderError(
                "rejected",
                "Calendar can't split a series that ends after a number of times in Microsoft 365 "
                "yet. Choose a last day, or change all events.",
            )
        if (
            master.get("attendees")
            or master.get("isOnlineMeeting")
            or master.get("hasAttachments")
            or await self._changed_after(master, day(at))
        ):
            raise ProviderError("rejected", SPLIT_REFUSED)
        recurrence = (
            _renewed(old, data, day(first).isoformat()) if data.repeat else copy.deepcopy(old)
        )
        recurrence["range"]["startDate"] = day(data.start).isoformat()
        body = self._body(data)
        if data.keep_text:  # the form's text may be partial: the series' own text goes along
            body |= {k: master[k] for k in ("subject", "body", "location") if k in master}
        elif "body" in master and _same_text(
            ((await self._raw(master["id"])) or {}).get("body"), data.description
        ):  # an untouched description keeps its own (HTML) copy
            body["body"] = master["body"]
        body |= {k: master[k] for k in PLAIN if k in master}
        edge_zone = None if all_day else (name if _zone(name) else data.zone)
        body["start"], body["end"] = _edge(data.start, edge_zone), _edge(data.end, edge_zone)
        body["recurrence"] = recurrence
        made = await self._api.call(
            "POST",
            f"{self._base}/me/calendars/{quote(calendar_id, safe='')}/events",
            json=body,
            headers=UTC_HEADER,
        )
        try:
            await self._cut(master, day(at), day(first), old)
        except ProviderError as exc:
            raise await undo_split(lambda: self._delete(made["id"]), exc) from None
        return parse_event(made, self._me)

    async def _delete(self, event_id: str) -> None:
        await self._api.call("DELETE", self._event_url(event_id))

    async def _cut(self, master: dict, at_day: date, first_day: date, old: dict) -> None:
        """End the series the day before `at_day`; one with nothing before it goes whole."""
        if first_day >= at_day:
            await self._delete(master["id"])
            return
        window = {k: v for k, v in old["range"].items() if k in ("startDate", "recurrenceTimeZone")}
        window |= {"type": "endDate", "endDate": (at_day - timedelta(days=1)).isoformat()}
        await self._api.call(
            "PATCH",
            self._event_url(master["id"]),
            json={"recurrence": {"pattern": old["pattern"], "range": window}},
        )

    async def _write_times(self, body: dict, master_id: str, master: dict, start, end) -> None:
        """New times for a series, in the zone it was created in; UTC for what has none."""
        zone = master.get("originalStartTimeZone")
        local = await self._raw(master_id, zone) if zone and zone != "UTC" else None
        if local is None or master.get("isAllDay"):
            body["start"], body["end"] = _edge(start), _edge(end)
            return
        shift = start - _moment(master["start"])
        first = _FRACTION.sub(r"\1", local["start"]["dateTime"])
        begins = datetime.fromisoformat(first) + shift
        name = local["start"].get("timeZone") or zone
        body["start"] = {"dateTime": begins.strftime("%Y-%m-%dT%H:%M:%S"), "timeZone": name}
        # shortcut: master spanning DST keeps a UTC length, compute wall end if seen
        body["end"] = {
            "dateTime": (begins + (end - start)).strftime("%Y-%m-%dT%H:%M:%S"),
            "timeZone": name,
        }

    async def delete(self, calendar_id: str, event_id: str, scope: Scope) -> None:
        target = event_id
        if scope != "this":
            occurrence = await self._raw(event_id)
            if occurrence is not None and occurrence.get("seriesMasterId"):
                if scope == "following":
                    master = await self._raw(occurrence["seriesMasterId"])
                    if master is None or not master.get("recurrence"):
                        raise ProviderError("not_found", "This event is no longer in the calendar.")
                    zone = _zone_for_day(master.get("originalStartTimeZone")) or UTC
                    all_day = bool(occurrence.get("isAllDay"))
                    day = lambda e: (
                        _moment(e).date() if all_day else _moment(e).astimezone(zone).date()
                    )
                    return await self._cut(
                        master, day(occurrence["start"]), day(master["start"]), master["recurrence"]
                    )
                target = occurrence["seriesMasterId"]
        await self._delete(target)
