"""Microsoft 365 calendars over Microsoft Graph.

- Calendars: `/me/calendars`; writable from `canEdit`.
- Events: `calendarView` with `Prefer: outlook.timezone="UTC"`, following `@odata.nextLink`
  only when it starts with the configured base (a link to another host is never followed
  with the token). An occurrence has `seriesMasterId`.
- Scope "this" changes the occurrence's own id; scope "all" changes the series master, moving
  only the time of day.
- All-day events: the date part of `start.dateTime`, taken as is.

shortcut: a changed series is written back in UTC, not its own zone; fine for the time of day
shifting, upgrade if a series' zone must be kept across daylight saving changes.
"""

import re
from datetime import UTC, date, datetime
from urllib.parse import quote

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
)
from omnikrux.calendar.providers.http import Bearer

UTC_HEADER = {"Prefer": 'outlook.timezone="UTC"'}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_FRACTION = re.compile(r"(\.\d{6})\d+")


def _moment(edge: dict) -> datetime:
    text = _FRACTION.sub(r"\1", edge["dateTime"])
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def _edge(moment: datetime | date) -> dict:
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
    first = data.start.date() if isinstance(data.start, datetime) else data.start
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
    return {"pattern": pattern, "range": {"type": "noEnd", "startDate": first.isoformat()}}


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
        return [parse_event(i) for i in items if not i.get("isCancelled")]

    def _event_url(self, event_id: str) -> str:
        return f"{self._base}/me/events/{quote(event_id, safe='')}"

    async def _raw(self, event_id: str) -> dict | None:
        try:
            return await self._api.call("GET", self._event_url(event_id), headers=UTC_HEADER)
        except ProviderError as exc:
            if exc.code == "not_found":
                return None
            raise

    async def get_event(self, calendar_id: str, event_id: str) -> Event | None:
        raw = await self._raw(event_id)
        return parse_event(raw) if raw and not raw.get("isCancelled") else None

    def _body(self, data: EventIn) -> dict:
        body: dict = {"isAllDay": data.all_day, "start": _edge(data.start), "end": _edge(data.end)}
        if not data.keep_text:
            body["subject"] = data.title
            body["body"] = {"contentType": "text", "content": data.description or ""}
        return body

    async def create(self, calendar_id: str, data: EventIn) -> Event:
        body = self._body(data)
        if (recurrence := _recurrence(data)) is not None:
            body["recurrence"] = recurrence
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
                start, end = shifted_series(
                    moment(occurrence["start"]), moment(master["start"]), data
                )
                body["start"], body["end"] = _edge(start), _edge(end)
                target = master_id
        raw = await self._api.call("PATCH", self._event_url(target), json=body, headers=UTC_HEADER)
        return parse_event(raw)

    async def delete(self, calendar_id: str, event_id: str, scope: Scope) -> None:
        target = event_id
        if scope == "all":
            occurrence = await self._raw(event_id)
            if occurrence is not None and occurrence.get("seriesMasterId"):
                target = occurrence["seriesMasterId"]
        await self._api.call("DELETE", self._event_url(target))
