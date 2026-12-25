"""What a calendar provider is to Calendar: the types, the errors and the interface the three
adapters (Google, Microsoft Graph, CalDAV) implement."""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from itertools import islice, takewhile
from typing import TYPE_CHECKING, Literal, Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr
from icalendar import vRecur
from pydantic import BaseModel, Field, field_validator, model_validator

if TYPE_CHECKING:
    import aiohttp

    from omnikrux.calendar.accounts import HubAccounts

Scope = Literal["this", "following", "all"]
Answer = Literal["accepted", "maybe", "declined"]
# Strict on purpose: nothing that could start a second address or a parameter gets through.
ADDRESS = re.compile(r"[^@\s,;:<>\"()\[\]\\]+@[^@\s,;:<>\"()\[\]\\]+\.[^@\s,;:<>\"()\[\]\\.]+")
MAX_GUESTS = 100
NO_INVITES = "This calendar's server does not send invites, so guests cannot be added here"
NOT_ORGANIZER = "Only the organizer can change this event. You can answer it instead."
NOT_INVITED = "You are not on this event's guest list, so there is nothing to answer."
ErrorCode = Literal[
    "sign_in_expired",
    "need_missing",
    "unreachable",
    "not_found",
    "conflict",
    "rejected",
    "series_move",
    "event_changed",
    "split_failed",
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
    invites: bool = False  # the calendar's own server sends invites and answers
    # The person's own calendar, not one they follow: only these make them busy.
    # shortcut: CalDAV has no owner in its list, so it stays True; read it when a server shows one.
    own: bool = True


@dataclass
class Guest:
    address: str
    name: str | None = None
    answer: Answer | None = None  # None: no answer yet
    organizer: bool = False
    me: bool = False


def guest_list(organizer: Guest | None, others: list[Guest]) -> list[Guest]:
    """The organizer first, then the guests; empty for an event nobody else is on."""
    if organizer is not None:
        mine = organizer.address.lower()
        own = next((g for g in others if g.address.lower() == mine), None)
        others = [g for g in others if g is not own]
        if own is not None:
            organizer.name = organizer.name or own.name
            organizer.me = organizer.me or own.me
            organizer.answer = own.answer or organizer.answer
    if not others:
        return []
    return [organizer, *others] if organizer else others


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
    location: str | None = None
    # The series' rule, filled by `get_event` only: "daily".."yearly", or "custom" for a rule
    # Calendar can't draw (kept as it is on save); `until` is the last day, in the event's zone.
    repeat: str | None = None
    until: date | None = None
    count: int | None = None
    guests: list[Guest] = field(default_factory=list)
    invited: bool = False  # someone else organizes it: read only here, apart from the answer
    my_answer: Literal["accepted", "maybe", "declined", "none"] | None = None  # None: can't answer
    free: bool = False  # marked "free" by its owner: it does not make them busy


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
    location: str | None = Field(default=None, max_length=500)
    repeat: Literal["daily", "weekly", "monthly", "yearly"] | None = None
    # How the repeat ends (standard UNTIL, the last day, or COUNT); neither: never.
    until: date | None = None
    count: int | None = Field(default=None, ge=1, le=999)
    # None leaves the guests as they are; a list replaces them.
    guests: list[str] | None = Field(default=None, max_length=MAX_GUESTS)
    # A move or resize writes the times only: the title and body in the browser may be stale or partial.
    keep_text: bool = False
    # The zone name of a repeating event ("Europe/Berlin"): it repeats at the same local time all
    # year. Calendar fills it from the saved zone when the request has none.
    zone: str | None = Field(default=None, max_length=64)
    # Reused by a retry of a create that failed, so the provider keeps one event, not two.
    uid: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", exclude=True)

    @field_validator("guests")
    @classmethod
    def _addresses(cls, value):
        if value is None:
            return None
        out = {a.strip().lower(): None for a in value}
        if any(len(a) > 254 or not ADDRESS.fullmatch(a) for a in out):
            raise ValueError("A guest must be an email address, like name@example.com.")
        return list(out)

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
        if (self.until or self.count) and not self.repeat:
            raise ValueError("Only a repeating event can end.")
        if self.until and self.count:
            raise ValueError("Choose a last day or a number of times, not both.")
        first = self.start if not isinstance(self.start, datetime) else self.start.date()
        if self.until and self.until < first - timedelta(days=1):
            raise ValueError("The repeat can't end before the event starts.")
        return self


class Provider(Protocol):
    async def calendars(self) -> list[CalendarInfo]: ...

    async def events(self, calendar_id: str, start: datetime, end: datetime) -> list[Event]: ...

    async def get_event(
        self, calendar_id: str, event_id: str, with_rule: bool = False
    ) -> Event | None: ...

    async def create(self, calendar_id: str, data: EventIn) -> Event: ...

    async def update(
        self, calendar_id: str, event_id: str, data: EventIn, scope: Scope
    ) -> Event: ...

    async def delete(self, calendar_id: str, event_id: str, scope: Scope) -> None: ...

    async def answer(
        self, calendar_id: str, event_id: str, answer: Answer, scope: Scope
    ) -> Event: ...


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

        return GraphCalendar(account_id, accounts, http, endpoints.graph, account.get("address"))
    if kind == "caldav":
        from omnikrux.calendar.providers.caldav import CalDavCalendar

        return CalDavCalendar(account_id, accounts)
    raise ProviderError("rejected", "Calendar can't use this kind of account.")


def as_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


def zone_named(name: str | None) -> tzinfo | None:
    """The zone of this name, or None when it is empty or not known."""
    try:
        return ZoneInfo(name) if name else None
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


SERIES_MOVE = "Move the whole series in the provider's own calendar, or change this event only."


def shifted_series(
    occurrence_start: datetime | date,
    master_start: datetime | date,
    data: EventIn,
    zone: tzinfo | None,
) -> tuple[datetime | date, datetime | date, timedelta]:
    """The series' new start, end and wall-time shift when `data` changes one occurrence and the
    user chose "all events": the master moves by the same local time of day (in `zone`, UTC when
    None), never to another local day, and keeps its local length across a clock change."""
    timed = isinstance(master_start, datetime)
    if isinstance(data.start, datetime) != timed:
        raise ProviderError("series_move", SERIES_MOVE)
    if not timed:
        shift = data.start - occurrence_start
        if shift:
            raise ProviderError("series_move", SERIES_MOVE)
        return master_start, master_start + (data.end - data.start), shift

    def local(value: datetime) -> datetime:
        return as_utc(value).astimezone(zone or UTC).replace(tzinfo=None)

    def back(value: datetime) -> datetime:
        return as_utc(value.replace(tzinfo=zone or UTC))

    if local(data.start).date() != local(occurrence_start).date():
        raise ProviderError("series_move", SERIES_MOVE)
    shift = local(data.start) - local(occurrence_start)
    start = local(master_start) + shift
    return back(start), back(start + (local(data.end) - local(data.start))), shift


SPLIT_FAILED = (
    "Nothing was changed: the new series could not be written, so the old one stays as it was."
)
SPLIT_UNSURE = (
    "The new series was written, but Calendar could not tell whether the old one was shortened. "
    "Check both in your calendar and delete the one you don't want."
)
SPLIT_REFUSED = (
    "This series has guests, a meeting link, attachments or changed events, which a split would "
    "lose. Change all events or this event only, or do it in the calendar's own app."
)
# Failures after which the cut surely did not happen: only then is the new series taken back.
CERTAIN = ("conflict", "rejected", "sign_in_expired", "not_found")
SPLIT_HALF = (
    "The new series was written but the old one could not be shortened, and the new one could "
    "not be removed again. Both show now: delete the extra events by hand."
)
FIELDS = {"daily", "weekly", "monthly", "yearly"}


def until_value(day: date, all_day: bool, zone: tzinfo | None) -> datetime | date:
    """UNTIL for "last on this day": the end of that day in the event's zone, as UTC."""
    if all_day:
        return day
    return datetime.combine(day, time(23, 59, 59), zone or UTC).astimezone(UTC)


def until_day(value: datetime | date, zone: tzinfo | None) -> date:
    if isinstance(value, datetime):
        value = (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(zone or UTC)
        return value.date()
    return value


def rule_fields(rule, zone: tzinfo | None) -> dict:
    """repeat, until and count of a stored rule (a vRecur or the dict `vRecur.from_ical` makes)."""
    freq = str((rule.get("FREQ") or [""])[0]).lower()
    until, count = (rule.get("UNTIL") or [None])[0], (rule.get("COUNT") or [None])[0]
    return {
        "repeat": freq if freq in FIELDS else "custom",
        "until": until_day(until, zone) if until else None,
        "count": int(count) if count else None,
    }


def rule_for(old, data: EventIn, zone: tzinfo | None, floating: bool = False) -> dict:
    """The rule `data` asks for. Same frequency as `old`: its other parts (BYDAY, INTERVAL) stay
    and only the end changes; another frequency starts a plain rule."""
    freq = data.repeat.upper() if data.repeat else "DAILY"
    keep = old is not None and str((old.get("FREQ") or [""])[0]).upper() == freq
    rule = {k: list(v) for k, v in old.items()} if keep else {"FREQ": [freq]}
    rule.pop("UNTIL", None)
    rule.pop("COUNT", None)
    if data.until:
        last = until_value(data.until, data.all_day, zone)
        if floating and isinstance(last, datetime):  # a floating series ends in floating time
            last = datetime.combine(data.until, time(23, 59, 59))
        rule["UNTIL"] = [last]
    if data.count:
        rule["COUNT"] = [data.count]
    return rule


def _wall(v: datetime | date, zone) -> datetime:
    """A moment as wall-clock time in `zone`, without a zone: what a naive rule walk compares."""
    if not isinstance(v, datetime):
        return datetime(v.year, v.month, v.day)
    return v.astimezone(zone).replace(tzinfo=None) if v.tzinfo else v


def _wall_rule(rule, zone, whole_day: bool = False) -> str:
    """The rule as text with a UNTIL in wall-clock time of `zone` (dateutil wants a UTC UNTIL
    only for an aware start); `whole_day` turns a date UNTIL into its last minute."""
    out = {k: list(v) for k, v in rule.items()}
    if out.get("UNTIL"):
        end = out["UNTIL"][0]
        if whole_day and not isinstance(end, datetime):
            end = datetime(end.year, end.month, end.day, 23, 59)
        out["UNTIL"] = [_wall(end, zone) if isinstance(end, datetime) else end]
    return vRecur(out).to_ical().decode()


def count_before(rule, first: datetime | date, when: datetime | date, limit: int = 50_000) -> int:
    """How many occurrences the rule makes before `when` (COUNT counts them all, EXDATE or not).
    Counted in the series' own wall clock, so a zone west of UTC and a clock change are right."""
    zone = first.tzinfo if isinstance(first, datetime) and first.tzinfo else UTC
    stop, start = _wall(when, zone), _wall(first, zone)
    parsed = rrulestr(_wall_rule(rule, zone), dtstart=start)
    return sum(1 for _ in takewhile(lambda at: at < stop, islice(parsed, limit)))


def cut_rule(rule, before: datetime | date, all_day: bool, floating: bool = False) -> dict:
    """The rule of a series that stops just before `before` (UNTIL replaces COUNT)."""
    out = {k: list(v) for k, v in rule.items() if k not in ("COUNT", "UNTIL")}
    if all_day:
        day = before.date() if isinstance(before, datetime) else before
        out["UNTIL"] = [day - timedelta(days=1)]
    else:
        last = as_utc(before) - timedelta(seconds=1)
        out["UNTIL"] = [last.replace(tzinfo=None) if floating else last]
    return out


def split_data(data: EventIn, rule, first: datetime | date, at: datetime | date) -> EventIn:
    """`data` for a "this and following" split: "After N times" is N in total for the series, so
    the new series gets N less the occurrences before the split."""
    if not (data.repeat and data.count):
        return data
    left = data.count - (count_before(rule, first, at) if rule else 0)
    if left < 1:
        raise ProviderError(
            "rejected",
            "The series already has that many events before this one. Choose a bigger number.",
        )
    return data.model_copy(update={"count": left})


def rule_never_matches(rule, start: datetime | date) -> bool:
    """True when the rule makes no occurrence soon after its start (30 February): such a rule
    would walk to year 9999 on every expansion. The month and day lists are checked first, as a
    walk by the second is slow even for a few years."""
    longest = {2: 29, 4: 30, 6: 30, 9: 30, 11: 30}
    days = [int(d) for d in rule.get("BYMONTHDAY") or []]
    months = [int(m) for m in rule.get("BYMONTH") or []]
    if (
        days
        and months
        and all(d > 0 for d in days)
        and all(d > longest.get(m, 31) for m in months for d in days)
    ):
        return True
    if int((rule.get("INTERVAL") or [1])[0]) < 1 or len(rule.get("BYSETPOS") or []) > 10:
        return True  # the first never ends, the second takes minutes; no calendar writes either
    freq = str((rule.get("FREQ") or [""])[0]).upper()
    fine = freq in ("SECONDLY", "MINUTELY", "HOURLY")
    if fine and any(rule.get(n) for n in ("BYMONTH", "BYMONTHDAY", "BYYEARDAY", "BYWEEKNO")):
        return False  # shortcut: too slow to walk; the step count in caldav.costly covers these
    if fine and rule.get("BYSETPOS"):
        return True  # no calendar writes these, and one that never matches walks for minutes
    zone = start.tzinfo if isinstance(start, datetime) and start.tzinfo else UTC
    first = _wall(start, zone)
    parsed = rrulestr(_wall_rule(rule, zone, whole_day=True), dtstart=first)
    cap = first + timedelta(days=31 if fine else 366 * 8)
    until = min(parsed._until or cap, cap)
    if until < first:
        return True
    # A rule with no match walks to year 9999 whatever `until` says, so the walk is made near
    # that year: the Gregorian calendar repeats every 400 years.
    late = first.replace(year=first.year + 400 * ((9980 - first.year) // 400))
    parsed = parsed.replace(count=None, dtstart=late, until=late + (until - first))
    return next(iter(parsed), None) is None


def oversized_zone(ics: str) -> bool:
    """A VTIMEZONE with more than 50 rule parts: building it takes seconds, so the event is not read."""
    # as the library reads it: folded lines joined, any case, parameters allowed on BEGIN
    # the library's own pattern: a run of line ends is tried once, so blank lines cost no more
    ics = re.sub(r"(?:(?<!\n)\r\n|(?<![\r\n])\n)(?:\r?\n)*[ \t]", "", ics).upper()
    zones = re.split(r"^BEGIN(?:;[^\r\n]*)?:VTIMEZONE[ \t]*\r?$", ics, flags=re.MULTILINE)[1:]
    part_line = r"^BEGIN(?:;[^\r\n]*)?:(?:STANDARD|DAYLIGHT)[ \t]*\r?$"
    return any(len(re.findall(part_line, zone, re.MULTILINE)) > 50 for zone in zones)


async def undo_split(
    delete_new: Callable[[], Awaitable[None]], failure: ProviderError
) -> ProviderError:
    """The old series could not be cut. Only when it surely was not (a refusal) the new one is
    taken back; after an unclear failure (timeout, lost answer) both stay and the person checks."""
    if failure.code not in CERTAIN:
        return ProviderError("split_failed", SPLIT_UNSURE)
    try:
        await delete_new()
    except Exception:  # noqa: BLE001 - the answer is the message, whatever broke
        return ProviderError("split_failed", SPLIT_HALF)
    if failure.code in ("sign_in_expired", "conflict"):
        return failure
    return ProviderError("split_failed", SPLIT_FAILED)
