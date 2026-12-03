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

RRULE = {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY", "yearly": "YEARLY"}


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
        etag=raw.get("etag"),
        status=_status(raw),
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

    async def get_event(self, calendar_id: str, event_id: str) -> Event | None:
        raw = await self._raw(calendar_id, event_id)
        return parse_event(raw) if raw and raw.get("status") != "cancelled" else None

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
        return body

    async def create(self, calendar_id: str, data: EventIn) -> Event:
        body = self._body(data)
        if data.repeat:
            body["recurrence"] = [f"RRULE:FREQ={RRULE[data.repeat]}"]
        if data.uid:  # a retry of a create that may have reached Google finds the same event
            body["id"] = data.uid
        try:
            raw = await self._api.call("POST", self._events_url(calendar_id), json=body)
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
        if scope == "all":
            occurrence = await self._raw(calendar_id, event_id)
            if occurrence is None:
                raise ProviderError("not_found", "This event is no longer in the calendar.")
            master_id = occurrence.get("recurringEventId")
            if master_id:
                master = await self._raw(calendar_id, master_id)
                if master is None:
                    raise ProviderError("not_found", "This event is no longer in the calendar.")
                zone = master["start"].get("timeZone")
                start, end, _ = shifted_series(
                    _parse_edge(occurrence["start"])[0],
                    _parse_edge(master["start"])[0],
                    data,
                    zone_named(zone) or zone_named(data.zone),
                )
                body["start"] = _edge(start, data.all_day, zone)
                body["end"] = _edge(end, data.all_day, zone)
                target = master_id
        return parse_event(
            await self._api.call("PATCH", self._events_url(calendar_id, target), json=body)
        )

    async def delete(self, calendar_id: str, event_id: str, scope: Scope) -> None:
        target = event_id
        if scope == "all":
            occurrence = await self._raw(calendar_id, event_id)
            if occurrence is not None and occurrence.get("recurringEventId"):
                target = occurrence["recurringEventId"]
        await self._api.call("DELETE", self._events_url(calendar_id, target))
