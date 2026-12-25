"""Google Calendar over its REST API.

- Calendars: `calendarList`; writable when `accessRole` is owner or writer.
- Events: `singleEvents=true` so every occurrence is listed, following `nextPageToken`; an
  occurrence has `recurringEventId`.
- Scope "this" changes the occurrence's own id; scope "all" changes the series' event
  (`recurringEventId`), keeping its time zone and moving only the time of day.
- 401: ask the hub for a new token once, then "sign-in expired" (see `Bearer`).
"""

from datetime import UTC, date, datetime
from urllib.parse import quote

import aiohttp
from icalendar import vRecur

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
    count_before,
    cut_rule,
    guest_list,
    rule_fields,
    rule_for,
    shifted_series,
    split_data,
    undo_split,
    zone_named,
)
from omnikrux.calendar.providers.http import Bearer


def _rule_of(raw: dict | None):
    """The series' RRULE of an event as the API shows it, or None."""
    for line in (raw or {}).get("recurrence") or []:
        if line.upper().startswith("RRULE:"):
            return vRecur.from_ical(line[6:])
    return None


def _lines(master: dict | None, rule) -> list[str]:
    """The recurrence lines with the RRULE replaced; EXDATE and RDATE lines stay."""
    kept = [x for x in (master or {}).get("recurrence") or [] if not x.upper().startswith("RRULE:")]
    return [f"RRULE:{vRecur(rule).to_ical().decode()}", *kept]


def _after(lines: list[str], at: datetime | date) -> list[str]:
    """The EXDATE and RDATE lines of a series, cut to the days from `at` on (the others stay)."""
    day = at.date().isoformat() if isinstance(at, datetime) else at.isoformat()
    day = day.replace("-", "")
    out = []
    for line in lines:
        head, _, values = line.partition(":")
        if head.split(";")[0].upper() not in ("EXDATE", "RDATE"):
            out.append(line)
        elif kept := [v for v in values.split(",") if v[:8] >= day]:
            out.append(f"{head}:{','.join(kept)}")
    return out


# What a split copies into the new series; guests and meeting links are never copied.
PLAIN = ("reminders", "colorId", "visibility", "transparency")


ANSWERS = {"accepted": "accepted", "maybe": "tentative", "declined": "declined"}
SHOWN = {theirs: ours for ours, theirs in ANSWERS.items()}
SEND = {"sendUpdates": "all"}  # Google writes the invites, updates and cancellations itself


def _guest(raw: dict, organizer: bool = False) -> Guest:
    return Guest(
        address=raw["email"],
        name=raw.get("displayName"),
        answer=SHOWN.get(raw.get("responseStatus")),
        organizer=organizer,
        me=bool(raw.get("self")),
    )


def _people(raw: dict) -> dict:
    """guests, invited and my_answer of an event."""
    listed = [a for a in raw.get("attendees") or [] if a.get("email") and not a.get("resource")]
    by = raw.get("organizer") or {}
    organizer = _guest(by, organizer=True) if by.get("email") else None
    if organizer:
        organizer.answer = "accepted"
    guests = guest_list(organizer, [_guest(a) for a in listed])
    invited = bool(guests) and not by.get("self")
    mine = next((a for a in listed if a.get("self")), None)
    return {
        "guests": guests,
        "invited": invited,
        "my_answer": SHOWN.get(mine.get("responseStatus"), "none") if invited and mine else None,
    }


def _attendees(old: dict | None, wanted: list[str]) -> list[dict]:
    """The attendee list for `wanted`: who stays keeps their answer, rooms stay."""
    have = {a.get("email", "").lower(): a for a in (old or {}).get("attendees") or []}
    kept = [a for k, a in have.items() if a.get("resource") or a.get("organizer") or k in wanted]
    return kept + [{"email": a} for a in wanted if a not in have]


def _stamp(moment: datetime) -> str:
    return as_utc(moment).strftime("%Y-%m-%dT%H:%M:%SZ")


def _edge(moment: datetime | date, all_day: bool, zone: str | None = None) -> dict:
    if all_day:
        return {"date": moment.isoformat()}
    edge = {"dateTime": _stamp(moment)}
    if zone:
        edge["timeZone"] = zone
    return edge


def _parse_edge(edge: dict) -> tuple[datetime | date, bool]:
    if "date" in edge:
        return date.fromisoformat(edge["date"]), True
    return datetime.fromisoformat(edge["dateTime"]).astimezone(UTC), False


def _status(raw: dict) -> str | None:
    if raw.get("status") == "cancelled":
        return "cancelled"
    mine = next((a for a in raw.get("attendees") or [] if a.get("self")), None)
    return "declined" if mine and mine.get("responseStatus") == "declined" else None


def parse_event(raw: dict) -> Event:
    start, all_day = _parse_edge(raw["start"])
    end, _ = _parse_edge(raw["end"])
    return Event(
        id=raw["id"],
        series_id=raw.get("recurringEventId"),
        title=raw.get("summary") or "(No title)",
        start=start,
        end=end,
        all_day=all_day,
        description=raw.get("description"),
        location=raw.get("location") or None,
        etag=raw.get("etag"),
        status=_status(raw),
        free=raw.get("transparency") == "transparent",
        **_people(raw),
    )


def _parsed(items: list[dict]) -> list[Event]:
    out = []
    for item in items:
        if item.get("status") == "cancelled":
            continue
        try:
            out.append(parse_event(item))
        except (KeyError, ValueError, TypeError, AttributeError):
            pass  # one event that can't be read must not hide the calendar
    return out


class GoogleCalendar:
    def __init__(
        self, account_id: str, accounts: HubAccounts, http: aiohttp.ClientSession, base: str
    ) -> None:
        self._api = Bearer(account_id, accounts, http, "Google Calendar")
        self._base = base.rstrip("/")

    def _events_url(self, calendar_id: str, event_id: str | None = None) -> str:
        url = f"{self._base}/calendars/{quote(calendar_id, safe='')}/events"
        return url if event_id is None else f"{url}/{quote(event_id, safe='')}"

    async def _pages(self, url: str, params: dict) -> list[dict]:
        items: list[dict] = []
        token = None
        while True:
            page = await self._api.call(
                "GET", url, params={**params, **({"pageToken": token} if token else {})}
            )
            items.extend(page.get("items", []))
            token = page.get("nextPageToken")
            if not token:
                return items

    async def calendars(self) -> list[CalendarInfo]:
        items = await self._pages(f"{self._base}/users/me/calendarList", {"maxResults": "250"})
        return [
            CalendarInfo(
                id=item["id"],
                name=item.get("summaryOverride") or item.get("summary") or item["id"],
                colour=item.get("backgroundColor") or DEFAULT_COLOUR,
                writable=item.get("accessRole") in ("owner", "writer"),
                invites=item.get("accessRole") in ("owner", "writer"),
                own=item.get("accessRole", "owner") == "owner",
            )
            for item in items
        ]

    async def events(self, calendar_id: str, start: datetime, end: datetime) -> list[Event]:
        items = await self._pages(
            self._events_url(calendar_id),
            {
                "singleEvents": "true",
                "orderBy": "startTime",
                "timeMin": _stamp(start),
                "timeMax": _stamp(end),
                "maxResults": "250",
            },
        )
        return _parsed(items)

    async def _raw(self, calendar_id: str, event_id: str) -> dict | None:
        try:
            return await self._api.call("GET", self._events_url(calendar_id, event_id))
        except ProviderError as exc:
            if exc.code == "not_found":
                return None
            raise

    async def get_event(
        self, calendar_id: str, event_id: str, with_rule: bool = False
    ) -> Event | None:
        raw = await self._raw(calendar_id, event_id)
        if not raw or raw.get("status") == "cancelled":
            return None
        event = parse_event(raw)
        if with_rule:  # one more request, only for the edit form
            master = raw
            if not raw.get("recurrence") and raw.get("recurringEventId"):
                master = await self._raw(calendar_id, raw["recurringEventId"])
            rule = _rule_of(master)
            if rule is not None:
                zone = zone_named(master["start"].get("timeZone"))
                for name, value in rule_fields(rule, zone).items():
                    setattr(event, name, value)
        return event

    def _body(self, data: EventIn) -> dict:
        # a repeating event names its zone, so it repeats at the same local time all year
        zone = data.zone if data.repeat else None
        body: dict = {
            "start": _edge(data.start, data.all_day, zone),
            "end": _edge(data.end, data.all_day, zone),
        }
        if not data.keep_text:
            body["summary"] = data.title
            body["description"] = data.description or ""
            body["location"] = data.location or ""
        return body

    async def create(self, calendar_id: str, data: EventIn) -> Event:
        body = self._body(data)
        if data.repeat:
            body["recurrence"] = _lines(None, rule_for(None, data, zone_named(data.zone)))
        if data.uid:  # a retry of a create that may have reached Google finds the same event
            body["id"] = data.uid
        if data.guests:
            body["attendees"] = _attendees(None, data.guests)
        try:
            raw = await self._api.call(
                "POST", self._events_url(calendar_id), params=SEND, json=body
            )
        except ProviderError as exc:
            if exc.code != "conflict" or not data.uid:
                raise
            raw = await self._raw(calendar_id, data.uid)
            if raw is None:
                raise
        return parse_event(raw)

    async def update(self, calendar_id: str, event_id: str, data: EventIn, scope: Scope) -> Event:
        body = self._body(data)
        target = event_id
        if scope != "this":
            occurrence = await self._raw(calendar_id, event_id)
            if occurrence is None:
                raise ProviderError("not_found", "This event is no longer in the calendar.")
            master_id = occurrence.get("recurringEventId")
            if master_id:
                master = await self._raw(calendar_id, master_id)
                if master is None:
                    raise ProviderError("not_found", "This event is no longer in the calendar.")
                zone = master["start"].get("timeZone")
                if scope == "following":
                    return await self._split(calendar_id, occurrence, master, data)
                start, end, _ = shifted_series(
                    _parse_edge(occurrence["start"])[0],
                    _parse_edge(master["start"])[0],
                    data,
                    zone_named(zone) or zone_named(data.zone),
                )
                body["start"] = _edge(start, data.all_day, zone)
                body["end"] = _edge(end, data.all_day, zone)
                if data.repeat:
                    rule = rule_for(
                        _rule_of(master), data, zone_named(zone) or zone_named(data.zone)
                    )
                    body["recurrence"] = _lines(master, rule)
                target = master_id
            elif data.repeat:  # a single event that starts to repeat
                body["recurrence"] = _lines(None, rule_for(None, data, zone_named(data.zone)))
        if data.guests is not None:
            body["attendees"] = _attendees(await self._raw(calendar_id, target), data.guests)
        return parse_event(
            await self._api.call(
                "PATCH", self._events_url(calendar_id, target), params=SEND, json=body
            )
        )

    async def answer(self, calendar_id: str, event_id: str, answer: Answer, scope: Scope) -> Event:
        raw = await self._raw(calendar_id, event_id)
        if raw is not None and scope == "all" and raw.get("recurringEventId"):
            raw = await self._raw(calendar_id, raw["recurringEventId"])
        if raw is None:
            raise ProviderError("not_found", "This event is no longer in the calendar.")
        attendees = [dict(a) for a in raw.get("attendees") or []]
        mine = next((a for a in attendees if a.get("self")), None)
        if mine is None:
            raise ProviderError("rejected", NOT_INVITED)
        mine["responseStatus"] = ANSWERS[answer]
        return parse_event(
            await self._api.call(
                "PATCH",
                self._events_url(calendar_id, raw["id"]),
                params=SEND,
                json={"attendees": attendees},
            )
        )

    async def _split(
        self, calendar_id: str, occurrence: dict, master: dict, data: EventIn
    ) -> Event:
        """ "This and following": the new series is written first, then the old one is cut short;
        if that surely fails the new one is taken back, after an unclear failure both stay. The new
        series copies the plain fields; a series with guests, a meeting link, attachments or later
        changed occurrences is refused (a copy would lose them or send new invitations)."""
        zone = master["start"].get("timeZone")
        at = _parse_edge(occurrence.get("originalStartTime") or occurrence["start"])[0]
        shifted_series(at, at, data, zone_named(zone) or zone_named(data.zone))  # same day only
        old = _rule_of(master)
        if old is None:  # a series made of RDATEs only has no rule to carry over
            raise ProviderError("series_move", SERIES_MOVE)
        if (
            master.get("attendees")
            or master.get("hangoutLink")
            or master.get("conferenceData")
            or master.get("attachments")
            or await self._changed_after(calendar_id, master, at)
        ):
            raise ProviderError("rejected", SPLIT_REFUSED)
        first = _parse_edge(master["start"])[0]
        if zone_named(zone) and isinstance(first, datetime):  # count in the series' zone
            first = first.astimezone(zone_named(zone))
        data = split_data(data, old, first, at)
        if data.repeat:
            rule = rule_for(old, data, zone_named(zone) or zone_named(data.zone))
        elif old.get("COUNT"):
            left = int(old["COUNT"][0]) - count_before(old, first, at)
            rule = {**old, "COUNT": [max(left, 1)]}
        else:
            rule = old
        body = self._body(data)
        if data.keep_text:  # the form's text may be partial: the series' own text goes along
            for name in ("summary", "description", "location"):
                if master.get(name) is not None:
                    body[name] = master[name]
        body |= {k: master[k] for k in PLAIN if k in master}
        body["start"] = _edge(data.start, data.all_day, zone)
        body["end"] = _edge(data.end, data.all_day, zone)
        body["recurrence"] = _after(_lines(master, rule), at)
        made = await self._api.call("POST", self._events_url(calendar_id), json=body)
        try:
            await self._cut(calendar_id, master, at)
        except ProviderError as exc:
            raise await undo_split(lambda: self._delete(calendar_id, made["id"]), exc) from None
        return parse_event(made)

    async def _changed_after(self, calendar_id: str, master: dict, at: datetime | date) -> bool:
        """Whether the series has a changed or deleted occurrence from `at` on (they would stay
        with the old series). Google lists them as their own events when singleEvents is off."""
        stamp = f"{at}T00:00:00Z" if not isinstance(at, datetime) else _stamp(at)
        found = await self._pages(
            self._events_url(calendar_id),
            {"singleEvents": "false", "showDeleted": "true", "maxResults": "250"}
            | ({"iCalUID": master["iCalUID"]} if master.get("iCalUID") else {"timeMin": stamp}),
        )
        for item in found:
            if item.get("recurringEventId") != master["id"] or "originalStartTime" not in item:
                continue
            try:
                if _parse_edge(item["originalStartTime"])[0] >= at:
                    return True
            except (KeyError, ValueError, TypeError):
                return True  # one that can't be read: better refuse than lose it
        return False

    async def _delete(self, calendar_id: str, event_id: str) -> None:
        await self._api.call("DELETE", self._events_url(calendar_id, event_id), params=SEND)

    async def _cut(self, calendar_id: str, master: dict, at: datetime | date) -> None:
        """End the series just before `at`; one with nothing before it goes whole."""
        if _parse_edge(master["start"])[0] >= at:
            await self._delete(calendar_id, master["id"])
            return
        old = _rule_of(master)
        if old is None:
            raise ProviderError("series_move", SERIES_MOVE)
        rule = cut_rule(old, at, "date" in master["start"])
        await self._api.call(
            "PATCH",
            self._events_url(calendar_id, master["id"]),
            params=SEND,
            json={"recurrence": _lines(master, rule)},
        )

    async def delete(self, calendar_id: str, event_id: str, scope: Scope) -> None:
        target = event_id
        if scope != "this":
            occurrence = await self._raw(calendar_id, event_id)
            if occurrence is not None and occurrence.get("recurringEventId"):
                if scope == "following":
                    master = await self._raw(calendar_id, occurrence["recurringEventId"])
                    if master is None:
                        raise ProviderError("not_found", "This event is no longer in the calendar.")
                    at = _parse_edge(occurrence.get("originalStartTime") or occurrence["start"])[0]
                    return await self._cut(calendar_id, master, at)
                target = occurrence["recurringEventId"]
        await self._delete(calendar_id, target)
