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

import re
from datetime import UTC, date, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import aiohttp

from omnikrux.calendar.accounts import HubAccounts
from omnikrux.calendar.providers import (
    DEFAULT_COLOUR,
    CalendarInfo,
    Event,
    EventIn,
    ProviderError,
    Scope,
    as_utc,
    shifted_series,
    zone_named,
)
from omnikrux.calendar.providers.http import Bearer

UTC_HEADER = {"Prefer": 'outlook.timezone="UTC"'}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_FRACTION = re.compile(r"(\.\d{6})\d+")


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


def parse_event(raw: dict) -> Event:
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
        etag=raw.get("@odata.etag"),
        status=(
            "cancelled"
            if raw.get("isCancelled")
            else "declined"
            if (raw.get("responseStatus") or {}).get("response") == "declined"
            else None
        ),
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
    if data.zone and isinstance(data.start, datetime):
        window["recurrenceTimeZone"] = data.zone
    return {"pattern": pattern, "range": window}


class GraphCalendar:
    def __init__(
        self, account_id: str, accounts: HubAccounts, http: aiohttp.ClientSession, base: str
    ) -> None:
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
                out.append(parse_event(item))
            except (KeyError, ValueError, TypeError, AttributeError):
                pass  # one event that can't be read must not hide the calendar
        return out

    def _event_url(self, event_id: str) -> str:
        return f"{self._base}/me/events/{quote(event_id, safe='')}"

    async def _raw(self, event_id: str, zone: str = "UTC") -> dict | None:
        try:
            return await self._api.call(
                "GET", self._event_url(event_id), headers={"Prefer": f'outlook.timezone="{zone}"'}
            )
        except ProviderError as exc:
            if exc.code == "not_found":
                return None
            raise

    async def get_event(self, calendar_id: str, event_id: str) -> Event | None:
        raw = await self._raw(event_id)
        return parse_event(raw) if raw and not raw.get("isCancelled") else None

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
        return body

    async def create(self, calendar_id: str, data: EventIn) -> Event:
        body = self._body(data)
        if (recurrence := _recurrence(data)) is not None:
            body["recurrence"] = recurrence
        if data.uid:  # Graph keeps one event for a retried create with the same id
            body["transactionId"] = data.uid
        raw = await self._api.call(
            "POST",
            f"{self._base}/me/calendars/{quote(calendar_id, safe='')}/events",
            json=body,
            headers=UTC_HEADER,
        )
        return parse_event(raw)

    async def update(self, calendar_id: str, event_id: str, data: EventIn, scope: Scope) -> Event:
        body = self._body(data)
        target = event_id
        if scope == "all":
            occurrence = await self._raw(event_id)
            if occurrence is None:
                raise ProviderError("not_found", "This event is no longer in the calendar.")
            master_id = occurrence.get("seriesMasterId")
            if master_id:
                master = await self._raw(master_id)
                if master is None:
                    raise ProviderError("not_found", "This event is no longer in the calendar.")
                moment = lambda e: _moment(e).date() if occurrence.get("isAllDay") else _moment(e)
                was = moment(master["start"]), moment(master["end"])
                # shortcut: Windows zone names fall back to the saved zone, map them if users report wrong day checks
                zone = zone_named(master.get("originalStartTimeZone")) or zone_named(data.zone)
                start, end, _ = shifted_series(moment(occurrence["start"]), was[0], data, zone)
                if (start, end) == was:
                    del body["start"], body["end"]  # the series keeps its own times and zone
                else:
                    await self._write_times(body, master_id, master, start, end)
                target = master_id
        raw = await self._api.call("PATCH", self._event_url(target), json=body, headers=UTC_HEADER)
        return parse_event(raw)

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
        if scope == "all":
            occurrence = await self._raw(event_id)
            if occurrence is not None and occurrence.get("seriesMasterId"):
                target = occurrence["seriesMasterId"]
        await self._api.call("DELETE", self._event_url(target))
