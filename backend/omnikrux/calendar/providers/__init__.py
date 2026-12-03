"""What a calendar provider is to Calendar: the types, the errors and the interface the three
adapters (Google, Microsoft Graph, CalDAV) implement."""

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Literal, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

if TYPE_CHECKING:
    import aiohttp

    from omnikrux.calendar.accounts import HubAccounts

Scope = Literal["this", "all"]
ErrorCode = Literal[
    "sign_in_expired",
    "need_missing",
    "unreachable",
    "not_found",
    "conflict",
    "rejected",
    "series_move",
    "event_changed",
]
PROVIDER_SECONDS = 15
DEFAULT_COLOUR = "#4f7cff"


@dataclass(frozen=True)
class Endpoints:
    google: str = "https://www.googleapis.com/calendar/v3"
    graph: str = "https://graph.microsoft.com/v1.0"


@dataclass
class CalendarInfo:
    id: str
    name: str
    colour: str
    writable: bool
    # Changes whenever an event in the calendar changes (CalDAV ctag); None when the provider has none.
    version: str | None = None


@dataclass
class Event:
    id: str
    series_id: str | None
    title: str
    start: datetime | date  # aware UTC; for all-day, dates with `end` exclusive
    end: datetime | date
    all_day: bool
    description: str | None
    etag: str | None = None
    status: Literal["declined", "cancelled"] | None = None  # None: shown normally


class ProviderError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    start: datetime | date
    end: datetime | date
    all_day: bool
    description: str | None = Field(default=None, max_length=20_000)
    repeat: Literal["daily", "weekly", "monthly", "yearly"] | None = None
    # A move or resize writes the times only: the title and body in the browser may be stale or partial.
    keep_text: bool = False
    # The zone name of a repeating event ("Europe/Berlin"): it repeats at the same local time all
    # year. Calendar fills it from the saved zone when the request has none.
    zone: str | None = Field(default=None, max_length=64)
    # Reused by a retry of a create that failed, so the provider keeps one event, not two.
    uid: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", exclude=True)

    @field_validator("zone")
    @classmethod
    def _known_zone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError, OSError):
                raise ValueError("That time zone is not known.") from None
        return value

    @field_validator("start", "end", mode="before")
    @classmethod
    def _date_only(cls, value):
        if isinstance(value, str) and len(value) == 10:
            return date.fromisoformat(value)
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "EventIn":
        for moment in (self.start, self.end):
            if self.all_day:
                if isinstance(moment, datetime):
                    raise ValueError("an all-day event uses dates")
            elif not isinstance(moment, datetime) or moment.tzinfo is None:
                raise ValueError("a timed event uses times with a zone")
        if self.end <= self.start:
            raise ValueError("The end must be after the start.")
        return self


class Provider(Protocol):
    async def calendars(self) -> list[CalendarInfo]: ...

    async def events(self, calendar_id: str, start: datetime, end: datetime) -> list[Event]: ...

    async def get_event(self, calendar_id: str, event_id: str) -> Event | None: ...

    async def create(self, calendar_id: str, data: EventIn) -> Event: ...

    async def update(
        self, calendar_id: str, event_id: str, data: EventIn, scope: Scope
    ) -> Event: ...

    async def delete(self, calendar_id: str, event_id: str, scope: Scope) -> None: ...


def provider_for(
    account: dict,
    accounts: "HubAccounts",
    http: "aiohttp.ClientSession",
    endpoints: Endpoints,
) -> Provider:
    kind, account_id = account["provider"], account["id"]
    if kind == "google":
        from omnikrux.calendar.providers.google import GoogleCalendar

        return GoogleCalendar(account_id, accounts, http, endpoints.google)
    if kind == "microsoft":
        from omnikrux.calendar.providers.graph import GraphCalendar

        return GraphCalendar(account_id, accounts, http, endpoints.graph)
    if kind == "caldav":
        from omnikrux.calendar.providers.caldav import CalDavCalendar

        return CalDavCalendar(account_id, accounts)
    raise ProviderError("rejected", "Calendar can't use this kind of account.")


def as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def day_of(value: datetime | date) -> date:
    """The date an event starts on (UTC for a timed one), to refuse moving a series to
    another day."""
    return as_utc(value).date() if isinstance(value, datetime) else value


SERIES_MOVE = "Move the whole series in the provider's own calendar, or change this event only."


def shifted_series(
    occurrence_start: datetime | date,
    master_start: datetime | date,
    data: EventIn,
) -> tuple[datetime | date, datetime | date]:
    """The series' new start and end when `data` changes one occurrence and the user chose
    "all events": the master moves by the same time of day, never to another day."""
    if day_of(data.start) != day_of(occurrence_start):
        raise ProviderError("series_move", SERIES_MOVE)
    if isinstance(data.start, datetime) != isinstance(master_start, datetime):
        raise ProviderError("series_move", SERIES_MOVE)
    start = master_start + (data.start - occurrence_start)
    return start, start + (data.end - data.start)
