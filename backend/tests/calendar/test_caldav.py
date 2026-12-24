import asyncio
import time
from datetime import UTC, date, datetime, timedelta

import httpx
import icalendar
import pytest
import pytest_asyncio
from caldav import DAVClient

from omnikrux.calendar.providers import EventIn, ProviderError, oversized_zone
from omnikrux.calendar.providers.caldav import CalDavCalendar, costly
from omnikrux.config import Settings
from tests.calendar.radicale_server import radicale

T0 = datetime(2026, 11, 30, 0, 0, tzinfo=UTC)
DAILY = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:daily-1
DTSTAMP:20261101T000000Z
DTSTART:20261130T093000Z
DTEND:20261130T103000Z
RRULE:FREQ=DAILY;COUNT=5
SUMMARY:Standup
END:VEVENT
END:VCALENDAR
"""
HOLIDAY = (
    DAILY.replace("daily-1", "day-1")
    .replace("Standup", "Holiday")
    .replace(
        "DTSTART:20261130T093000Z\nDTEND:20261130T103000Z\nRRULE:FREQ=DAILY;COUNT=5",
        "DTSTART;VALUE=DATE:20261208\nDTEND;VALUE=DATE:20261209",
    )
)


class Dav:
    def __init__(self, provider, ops, put, base):
        self.provider, self.ops, self.put, self.base = provider, ops, put, base


@pytest_asyncio.fixture
async def dav(cal, tmp_path):
    with radicale(tmp_path / "radicale") as base:

        def prepare() -> str:
            principal = '<d:mkcol xmlns:d="DAV:"><d:set><d:prop><d:resourcetype><d:collection/>'
            principal += "<d:principal/></d:resourcetype></d:prop></d:set></d:mkcol>"
            httpx.request("MKCOL", f"{base}/ana/", content=principal).raise_for_status()
            body = '<c:mkcalendar xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:d="DAV:">'
            body += (
                "<d:set><d:prop><d:displayname>ops</d:displayname></d:prop></d:set></c:mkcalendar>"
            )
            httpx.request("MKCALENDAR", f"{base}/ana/ops/", content=body).raise_for_status()
            client = DAVClient(
                url=f"{base}/ana/", username="ana", password="x", enable_rfc6764=False
            )
            ops = client.principal().calendars()[0]
            ops.save_event(DAILY)
            ops.save_event(HOLIDAY)
            client.close()
            return str(ops.url)

        ops = await asyncio.to_thread(prepare)
        cal.hub.creds["acc_d"] = {
            "kind": "password",
            "provider": "caldav",
            "address": "ana@example.com",
            "username": "ana",
            "password": "x",
            "caldav": {"url": f"{base}/ana/"},
        }
        yield Dav(CalDavCalendar("acc_d", cal.app.state.accounts), ops, None, base)


async def week(dav: Dav):
    return await dav.provider.events(dav.ops, T0, T0 + timedelta(days=10))


def timed(day: int, hour: int, title: str = "Standup") -> EventIn:
    start = datetime(2026, 12, day, hour, 30, tzinfo=UTC)
    return EventIn(title=title, start=start, end=start + timedelta(hours=1), all_day=False)


async def test_lists_calendars(dav):
    (info,) = await dav.provider.calendars()
    assert (info.name, info.id) == ("ops", dav.ops)


async def test_expands_recurring_event(dav):
    events = [e for e in await week(dav) if e.title == "Standup"]
    assert [e.start for e in events][:2] == [
        datetime(2026, 11, 30, 9, 30, tzinfo=UTC),
        datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
    ]
    assert len(events) == 5
    assert events[1].id.endswith("|20261201T093000Z") and events[1].series_id is not None


async def test_all_day_stays_on_date(dav):
    (holiday,) = [e for e in await week(dav) if e.title != "Standup"]
    assert holiday.all_day and holiday.start == date(2026, 12, 8)
    assert holiday.end == date(2026, 12, 9)


async def test_edit_this_adds_override(dav):
    second = [e for e in await week(dav) if e.title == "Standup"][1]
    await dav.provider.update(dav.ops, second.id, timed(1, 11, "Moved"), "this")
    events = [e for e in await week(dav) if e.title in ("Standup", "Moved")]
    assert len(events) == 5
    moved = [e for e in events if e.title == "Moved"]
    assert [e.start for e in moved] == [datetime(2026, 12, 1, 11, 30, tzinfo=UTC)]
    assert sum(e.title == "Standup" for e in events) == 4


async def test_delete_this_adds_exdate(dav):
    second = [e for e in await week(dav) if e.title == "Standup"][1]
    await dav.provider.delete(dav.ops, second.id, "this")
    assert len([e for e in await week(dav) if e.title == "Standup"]) == 4
    assert await dav.provider.get_event(dav.ops, second.id) is None


async def test_edit_all_changes_master_title(dav):
    second = [e for e in await week(dav) if e.title == "Standup"][1]
    await dav.provider.update(dav.ops, second.id, timed(1, 10, "Daily sync"), "all")
    events = [e for e in await week(dav) if e.title == "Daily sync"]
    assert len(events) == 5
    assert events[0].start == datetime(2026, 11, 30, 10, 30, tzinfo=UTC)


async def test_edit_all_to_other_day_refused(dav):
    second = [e for e in await week(dav) if e.title == "Standup"][1]
    with pytest.raises(ProviderError) as err:
        await dav.provider.update(dav.ops, second.id, timed(2, 9), "all")
    assert err.value.code == "series_move"


async def test_delete_all_removes_resource(dav):
    second = [e for e in await week(dav) if e.title == "Standup"][1]
    await dav.provider.delete(dav.ops, second.id, "all")
    assert [e for e in await week(dav) if e.title == "Standup"] == []


async def test_calendar_version_follows_its_events(dav):
    (before,) = await dav.provider.calendars()
    await dav.provider.create(dav.ops, timed(3, 14, "Review"))
    (after,) = await dav.provider.calendars()
    assert before.version and after.version and before.version != after.version


async def test_create_and_get(dav):
    made = await dav.provider.create(dav.ops, timed(3, 14, "Review"))
    got = await dav.provider.get_event(dav.ops, made.id)
    assert got is not None and got.title == "Review"


async def test_stale_etag_is_conflict(dav, monkeypatch):
    from caldav.calendarobjectresource import CalendarObjectResource

    original = CalendarObjectResource.save
    event = [e for e in await week(dav) if e.title == "Standup"][1]
    target = event.id.split("|")[0]

    def behind_the_back(self, *args, **kwargs):
        httpx.put(
            target,
            content=DAILY.replace("Standup", "Changed elsewhere"),
            headers={"Content-Type": "text/calendar"},
        ).raise_for_status()
        return original(self, *args, **kwargs)

    monkeypatch.setattr(CalendarObjectResource, "save", behind_the_back)
    with pytest.raises(ProviderError) as err:
        await dav.provider.update(dav.ops, event.id, timed(1, 9, "Mine"), "all")
    assert err.value.code == "conflict"


async def test_unreachable_server_is_plain(cal):
    cal.hub.creds["acc_x"] = {
        "kind": "password",
        "provider": "caldav",
        "username": "a",
        "password": "b",
        "caldav": {"url": "http://127.0.0.1:9/ana/"},
    }
    with pytest.raises(ProviderError) as err:
        await CalDavCalendar("acc_x", cal.app.state.accounts).calendars()
    assert err.value.code == "unreachable"


async def test_loopback_in_a_container_says_what_to_type(cal, monkeypatch):
    # X101 work-R3: the same words in Calendar as in the hub's Test
    monkeypatch.setattr("omnikrux.config.get_settings", lambda: Settings(in_container=True))
    cal.hub.creds["acc_x"] = {
        "kind": "password",
        "provider": "caldav",
        "username": "a",
        "password": "b",
        "caldav": {"url": "http://127.0.0.1:9/ana/"},
    }
    with pytest.raises(ProviderError) as err:
        await CalDavCalendar("acc_x", cal.app.state.accounts).calendars()
    assert (
        err.value.message
        == "Could not reach the CalDAV server. 127.0.0.1 is OmniKrux's own container, not this computer: to reach this computer, use host.docker.internal."
    )


async def test_moved_occurrence_can_be_found_and_moved_again(dav):
    second = [e for e in await week(dav) if e.title == "Standup"][1]
    await dav.provider.update(dav.ops, second.id, timed(1, 11, "Standup"), "this")
    found = await dav.provider.get_event(dav.ops, second.id)
    assert found is not None and found.start == datetime(2026, 12, 1, 11, 30, tzinfo=UTC)


async def test_keep_text_moves_without_touching_title(dav):
    second = [e for e in await week(dav) if e.title == "Standup"][1]
    data = timed(1, 11, "Stale title").model_copy(update={"keep_text": True})
    await dav.provider.update(dav.ops, second.id, data, "this")
    moved = await dav.provider.get_event(dav.ops, second.id)
    assert moved is not None and moved.title == "Standup"


async def test_a_repeat_too_dense_to_expand_is_left_out_quickly(dav):
    """SA-10: one event repeating every second never freezes a calendar view."""
    dense = DAILY.replace("daily-1", "dense-1").replace("Standup", "Flood")
    dense = dense.replace("DTSTART:20261130T093000Z", "DTSTART:20261130T000000Z")
    dense = dense.replace("RRULE:FREQ=DAILY;COUNT=5", "RRULE:FREQ=SECONDLY")

    def save() -> None:
        client = DAVClient(
            url=f"{dav.base}/ana/", username="ana", password="x", enable_rfc6764=False
        )
        client.calendar(url=dav.ops).save_event(dense)
        client.close()

    await asyncio.to_thread(save)
    started = asyncio.get_running_loop().time()
    events = await week(dav)
    assert asyncio.get_running_loop().time() - started < 3
    assert "Flood" not in {e.title for e in events}
    assert [e.title for e in events].count("Standup") == 5  # the others still show


EVERY_TEN_SECONDS = (
    "FREQ=YEARLY;BYDAY=MO,TU,WE,TH,FR,SA,SU;BYHOUR=0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,"
    "18,19,20,21,22,23;BYMINUTE=0,10,20,30,40,50;BYSECOND=0,10,20,30,40,50"
)


def rule_event(rule: str, start: str):
    text = f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:r\r\nDTSTART:{start}\r\n"
    text += f"RRULE:{rule}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    return next(iter(icalendar.Calendar.from_ical(text).walk("VEVENT")))


@pytest.mark.parametrize(
    ("rule", "start", "left_out"),
    [
        ("FREQ=DAILY;INTERVAL=0", "20261130T090000Z", True),  # never moves on
        ("FREQ=DAILY;COUNT=abc", "20261130T090000Z", True),  # can't be read
        (EVERY_TEN_SECONDS, "20261101T000000Z", True),
        ("FREQ=YEARLY;BYMONTH=5;BYMONTHDAY=3", "17000503T090000Z", False),  # an old birthday
        ("FREQ=MONTHLY;BYDAY=1MO", "19000101T090000Z", False),
        ("FREQ=DAILY", "19000101T090000Z", False),
        ("FREQ=HOURLY;COUNT=6", "20261130T090000Z", False),
        ("FREQ=MINUTELY;BYMONTH=2;BYYEARDAY=300", "20261130T090000Z", True),
        ("FREQ=SECONDLY;BYMONTH=2;BYWEEKNO=9", "20261130T090000Z", True),
    ],
)
def test_only_repeats_too_costly_to_expand_are_left_out(rule, start, left_out):
    """SA-10: a rule that never ends, can't be read or makes too many occurrences is left out
    before the library expands it; ordinary long-running repeats are kept."""
    started = time.monotonic()
    assert costly(rule_event(rule, start), datetime(2027, 1, 1, tzinfo=UTC)) is left_out
    assert time.monotonic() - started < 1


BERLIN = DAILY.replace("daily-1", "berlin-1").replace("Standup", "Berlin standup")
BERLIN = BERLIN.replace(
    "DTSTART:20261130T093000Z\nDTEND:20261130T103000Z\nRRULE:FREQ=DAILY;COUNT=5",
    "DTSTART;TZID=Europe/Berlin:20260706T090000\nDTEND;TZID=Europe/Berlin:20260706T100000\n"
    "RRULE:FREQ=WEEKLY",
)
JULY = datetime(2026, 7, 6, tzinfo=UTC)
JANUARY = datetime(2027, 1, 4, tzinfo=UTC)  # a Monday, after the clocks went back


async def put_raw(dav: Dav, text: str) -> None:
    def save() -> None:
        client = DAVClient(
            url=f"{dav.base}/ana/", username="ana", password="x", enable_rfc6764=False
        )
        client.calendar(url=dav.ops).save_event(text)
        client.close()

    await asyncio.to_thread(save)


def raw_of(dav: Dav, uid: str) -> str:
    return httpx.get(f"{dav.ops}{uid}.ics").text.replace("\r\n", "\n")


async def berlin_at(dav: Dav, start: datetime) -> list:
    found = await dav.provider.events(dav.ops, start, start + timedelta(days=7))
    return [e for e in found if e.title.startswith("Berlin") or e.title == "Renamed"]


async def test_renaming_a_series_keeps_its_zone_and_its_time_all_year(dav):
    """CA-7: a title-only edit of a TZID series must not turn it into a fixed UTC time."""
    await put_raw(dav, BERLIN)
    (second,) = await berlin_at(dav, JULY + timedelta(days=7))
    edit = EventIn(title="Renamed", start=second.start, end=second.end, all_day=False)
    await dav.provider.update(dav.ops, second.id, edit, "all")
    raw = raw_of(dav, "berlin-1")
    assert "DTSTART;TZID=Europe/Berlin:20260706T090000" in raw and "RRULE:FREQ=WEEKLY" in raw
    (july,) = await berlin_at(dav, JULY + timedelta(days=7))
    assert july.title == "Renamed" and july.start == datetime(2026, 7, 13, 7, 0, tzinfo=UTC)
    (winter,) = await berlin_at(dav, JANUARY)
    assert winter.start == datetime(2027, 1, 4, 8, 0, tzinfo=UTC)  # still 09:00 in Berlin


async def test_moving_a_series_keeps_its_zone(dav):
    await put_raw(dav, BERLIN)
    (second,) = await berlin_at(dav, JULY + timedelta(days=7))
    later = timedelta(minutes=30)
    edit = EventIn(
        title="Berlin standup", start=second.start + later, end=second.end + later, all_day=False
    )
    await dav.provider.update(dav.ops, second.id, edit, "all")
    assert "DTSTART;TZID=Europe/Berlin:20260706T093000" in raw_of(dav, "berlin-1")
    (winter,) = await berlin_at(dav, JANUARY)
    assert winter.start == datetime(2027, 1, 4, 8, 30, tzinfo=UTC)


async def test_a_repeating_event_is_created_in_its_zone(dav):
    """CA-8: weekly 09:00 in Berlin, made in July, is still 09:00 in Berlin in January."""
    start = datetime(2026, 7, 6, 7, 0, tzinfo=UTC)
    data = EventIn(
        title="Berlin weekly",
        start=start,
        end=start + timedelta(hours=1),
        all_day=False,
        repeat="weekly",
        zone="Europe/Berlin",
    )
    made = await dav.provider.create(dav.ops, data)
    assert made.id.endswith("|20260706T070000Z")
    (uid,) = [u for u in (made.id.split("|")[0].rsplit("/", 1)[-1][:-4],)]
    raw = raw_of(dav, uid)
    assert "DTSTART;TZID=Europe/Berlin:20260706T090000" in raw and "BEGIN:VTIMEZONE" in raw
    (winter,) = await berlin_at(dav, JANUARY)
    assert winter.start == datetime(2027, 1, 4, 8, 0, tzinfo=UTC)


async def test_an_event_that_can_not_be_read_does_not_hide_the_others(dav, monkeypatch):
    """CA-132: a resource with no DTSTART (a server may hold one) next to a good one."""
    from types import SimpleNamespace

    from omnikrux.calendar.providers import caldav

    broken = DAILY.replace("DTSTART:20261130T093000Z\n", "").replace("daily-1", "broken-1")
    objs = [
        SimpleNamespace(url=f"http://x/{n}.ics", icalendar_instance=icalendar.Calendar.from_ical(t))
        for n, t in (("broken", broken), ("good", HOLIDAY))
    ]
    monkeypatch.setattr(caldav, "_expanded", lambda cal, start, end: objs)
    assert [e.title for e in await week(dav)] == ["Holiday"]


async def test_events_carry_the_etag_and_it_follows_changes(dav):
    first = next(e for e in await week(dav) if e.title == "Standup")
    assert first.etag
    assert (await dav.provider.get_event(dav.ops, first.id)).etag == first.etag
    await dav.provider.update(
        dav.ops,
        first.id,
        timed(30, 10, "Changed").model_copy(update={"start": first.start, "end": first.end}),
        "all",
    )
    again = await dav.provider.get_event(dav.ops, first.id)
    assert again.etag and again.etag != first.etag


async def test_a_create_sent_again_with_the_same_id_adds_one_event(dav):
    """CA-267: the first attempt reached the server but the answer was lost."""
    data = timed(3, 14, "Review").model_copy(update={"uid": "a" * 32})
    first = await dav.provider.create(dav.ops, data)
    second = await dav.provider.create(dav.ops, data)
    assert first.id == second.id
    found = await dav.provider.events(
        dav.ops, datetime(2026, 12, 3, tzinfo=UTC), T0 + timedelta(days=4)
    )
    assert [e.title for e in found].count("Review") == 1


def berlin_series(*extra: str, count: int = 5) -> str:
    """A weekly 09:00 series in Berlin from Monday 6 July 2026, with extra lines (overrides come
    as whole VEVENTs after the master)."""
    master = (
        "BEGIN:VEVENT\nUID:berlin-2\nDTSTAMP:20260701T000000Z\n"
        "DTSTART;TZID=Europe/Berlin:20260706T090000\nDTEND;TZID=Europe/Berlin:20260706T100000\n"
        f"RRULE:FREQ=WEEKLY;COUNT={count}\nSUMMARY:Berlin weekly\n"
    )
    exdate = "EXDATE;TZID=Europe/Berlin:20260720T090000\n"
    head = "BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//test//EN\n"
    return head + master + exdate + "END:VEVENT\n" + "".join(extra) + "END:VCALENDAR\n"


def override(summary: str, start: str, end: str) -> str:
    return (
        "BEGIN:VEVENT\nUID:berlin-2\nDTSTAMP:20260701T000000Z\n"
        "RECURRENCE-ID;TZID=Europe/Berlin:20260713T090000\n"
        f"DTSTART;TZID=Europe/Berlin:{start}\nDTEND;TZID=Europe/Berlin:{end}\n"
        f"SUMMARY:{summary}\nEND:VEVENT\n"
    )


async def berlin_weeks(dav: Dav) -> list:
    start = datetime(2026, 7, 6, tzinfo=UTC)
    found = await dav.provider.events(dav.ops, start, start + timedelta(days=28))
    return sorted(
        (e for e in found if e.id.startswith(f"{dav.ops}berlin-2")), key=lambda e: e.start
    )


async def edit_last_week_to_ten(dav: Dav) -> None:
    last = (await berlin_weeks(dav))[-1]
    assert last.start == datetime(2026, 7, 27, 7, 0, tzinfo=UTC)
    later = timedelta(hours=1)
    edit = EventIn(
        title="Berlin weekly", start=last.start + later, end=last.end + later, all_day=False
    )
    await dav.provider.update(dav.ops, last.id, edit, "all")


async def test_a_series_move_takes_its_overrides_and_exdates_along(dav):
    """The moved week keeps its own 11:00, the excluded week stays empty, nothing is left at 09:00."""
    await put_raw(dav, berlin_series(override("Moved", "20260713T110000", "20260713T120000")))
    await edit_last_week_to_ten(dav)
    weeks = await berlin_weeks(dav)
    # 10:00 and 11:00 in Berlin (UTC+2 in July)
    assert [e.start.isoformat() for e in weeks] == [
        "2026-07-06T08:00:00+00:00",
        "2026-07-13T09:00:00+00:00",
        "2026-07-27T08:00:00+00:00",
    ]
    assert [e.title for e in weeks] == ["Berlin weekly", "Moved", "Berlin weekly"]
    raw = raw_of(dav, "berlin-2")
    assert "RECURRENCE-ID;TZID=Europe/Berlin:20260713T100000" in raw
    assert "EXDATE;TZID=Europe/Berlin:20260720T100000" in raw
    assert "T090000" not in raw


async def test_an_override_with_only_a_new_title_moves_with_the_series(dav):
    await put_raw(dav, berlin_series(override("Renamed", "20260713T090000", "20260713T100000")))
    await edit_last_week_to_ten(dav)
    weeks = await berlin_weeks(dav)
    assert [e.start.hour for e in weeks] == [8, 8, 8]  # all 10:00 in Berlin
    assert [e.title for e in weeks] == ["Berlin weekly", "Renamed", "Berlin weekly"]


async def test_a_series_just_after_midnight_can_move_within_its_local_day(dav):
    """The occurrence is on the previous day in UTC, the same day in Berlin."""
    text = berlin_series(count=3).replace("T090000", "T003000").replace("T100000", "T013000")
    await put_raw(dav, text)
    first = (await berlin_weeks(dav))[0]
    assert first.start == datetime(2026, 7, 12, 22, 30, tzinfo=UTC)  # 00:30 on the 13th in Berlin
    later = timedelta(hours=1)
    edit = EventIn(
        title="Berlin weekly", start=first.start + later, end=first.end + later, all_day=False
    )
    await dav.provider.update(dav.ops, first.id, edit, "all")
    assert "DTSTART;TZID=Europe/Berlin:20260706T013000" in raw_of(dav, "berlin-2")


async def test_a_series_across_a_clock_change_keeps_its_local_length(dav):
    text = berlin_series().replace("20260706T090000", "20261003T230000")
    text = text.replace(
        "DTEND;TZID=Europe/Berlin:20260706T100000", "DTEND;TZID=Europe/Berlin:20261004T030000"
    )
    await put_raw(dav, text.replace("EXDATE;TZID=Europe/Berlin:20260720T090000\n", ""))
    start = datetime(2026, 10, 24, tzinfo=UTC)
    found = await dav.provider.events(dav.ops, start, start + timedelta(days=2))
    (night,) = [e for e in found if e.id.startswith(f"{dav.ops}berlin-2")]
    assert night.end - night.start == timedelta(hours=5)  # 23:00 to 03:00 over the clock change
    later = timedelta(minutes=30)
    edit = EventIn(
        title="Berlin weekly", start=night.start + later, end=night.end + later, all_day=False
    )
    await dav.provider.update(dav.ops, night.id, edit, "all")
    raw = raw_of(dav, "berlin-2")
    assert "DTSTART;TZID=Europe/Berlin:20261003T233000" in raw
    assert "DTEND;TZID=Europe/Berlin:20261004T033000" in raw


# Where a series ends, the split ("this and following") and the location.

WEEKDAYS = (
    DAILY.replace("daily-1", "weekdays-1")
    .replace("Standup", "Weekdays")
    .replace("FREQ=DAILY;COUNT=5", "FREQ=WEEKLY;BYDAY=MO,WE;UNTIL=20261231T000000Z")
)


def standups(found: list, title: str = "Standup") -> list:
    return sorted((e for e in found if e.title == title), key=lambda e: e.start)


async def test_a_series_made_here_can_end_after_n_times_or_on_a_day(dav):
    start = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
    weekly = EventIn(
        title="Three", start=start, end=start + timedelta(hours=1), all_day=False, repeat="weekly"
    )
    counted = weekly.model_copy(update={"count": 3})
    dated = weekly.model_copy(update={"title": "Until", "until": date(2026, 12, 21)})
    first = await dav.provider.create(dav.ops, counted)
    second = await dav.provider.create(dav.ops, dated)
    found = await dav.provider.events(dav.ops, start, start + timedelta(days=60))
    assert len(standups(found, "Three")) == 3 and len(standups(found, "Until")) == 3
    assert "COUNT=3" in raw_of(dav, first.id.split("|")[0].rsplit("/", 1)[1][:-4])
    assert "UNTIL=20261221T235959Z" in raw_of(dav, second.id.split("|")[0].rsplit("/", 1)[1][:-4])
    got = await dav.provider.get_event(dav.ops, standups(found, "Three")[1].id, with_rule=True)
    assert (got.repeat, got.count, got.until) == ("weekly", 3, None)
    got = await dav.provider.get_event(dav.ops, standups(found, "Until")[1].id, with_rule=True)
    assert (got.repeat, got.count, got.until) == ("weekly", None, date(2026, 12, 21))


async def test_an_end_made_elsewhere_shows_and_survives_a_save(dav):
    await put_raw(dav, WEEKDAYS)
    start = datetime(2026, 11, 30, tzinfo=UTC)
    found = await dav.provider.events(dav.ops, start, start + timedelta(days=14))
    mine = standups(found, "Weekdays")
    got = await dav.provider.get_event(dav.ops, mine[0].id, with_rule=True)
    assert (got.repeat, got.until) == ("weekly", date(2026, 12, 31))
    save = EventIn(title="Renamed", start=mine[0].start, end=mine[0].end, all_day=False)
    await dav.provider.update(dav.ops, mine[0].id, save, "all")
    raw = raw_of(dav, "weekdays-1")
    assert "BYDAY=MO,WE" in raw and "UNTIL=20261231T000000Z" in raw
    # a changed end keeps the days
    again = save.model_copy(update={"repeat": "weekly", "count": 4})
    await dav.provider.update(dav.ops, mine[0].id, again, "all")
    raw = raw_of(dav, "weekdays-1")
    assert "BYDAY=MO,WE" in raw and "COUNT=4" in raw and "UNTIL" not in raw


async def test_this_and_following_splits_the_series_at_the_third_occurrence(dav):
    third = standups(await week(dav))[2]
    assert third.start == datetime(2026, 12, 2, 9, 30, tzinfo=UTC)
    edit = EventIn(
        title="New plan",
        start=third.start + timedelta(hours=1),
        end=third.end + timedelta(hours=1),
        all_day=False,
        location="Room 4",
    )
    made = await dav.provider.update(dav.ops, third.id, edit, "following")
    assert made.id.endswith("|20261202T103000Z") and made.series_id
    found = await week(dav)
    assert [e.start.day for e in standups(found)] == [30, 1]
    assert [e.start.day for e in standups(found, "New plan")] == [2, 3, 4]
    assert {e.start.hour for e in standups(found, "New plan")} == {10}
    assert {e.location for e in standups(found, "New plan")} == {"Room 4"}
    old = raw_of(dav, "daily-1")
    assert "COUNT" not in old and "UNTIL=20261202T092959Z" in old  # the instant before


async def test_splitting_the_first_occurrence_replaces_the_series(dav):
    first = standups(await week(dav))[0]
    edit = EventIn(title="All new", start=first.start, end=first.end, all_day=False)
    await dav.provider.update(dav.ops, first.id, edit, "following")
    found = await week(dav)
    assert standups(found) == [] and len(standups(found, "All new")) == 5


async def test_a_split_that_fails_in_the_second_write_leaves_the_calendar_as_it_was(
    dav, monkeypatch
):
    third = standups(await week(dav))[2]

    def refuse(*args):
        raise ProviderError("rejected", "no")

    monkeypatch.setattr(CalDavCalendar, "_cut", staticmethod(refuse))
    edit = EventIn(title="New plan", start=third.start, end=third.end, all_day=False)
    with pytest.raises(ProviderError) as err:
        await dav.provider.update(dav.ops, third.id, edit, "following")
    assert err.value.code == "split_failed" and "Nothing was changed" in err.value.message
    found = await week(dav)
    assert len(standups(found)) == 5 and standups(found, "New plan") == []


async def test_deleting_this_and_following_ends_the_series_before_it(dav):
    third = standups(await week(dav))[2]
    await dav.provider.delete(dav.ops, third.id, "following")
    assert [e.start.day for e in standups(await week(dav))] == [30, 1]


async def test_location_round_trips_and_clears(dav):
    event = timed(3, 14, "Review").model_copy(update={"location": "Hall B"})
    made = await dav.provider.create(dav.ops, event)
    assert (await dav.provider.get_event(dav.ops, made.id)).location == "Hall B"
    await dav.provider.update(dav.ops, made.id, event.model_copy(update={"location": None}), "all")
    assert (await dav.provider.get_event(dav.ops, made.id)).location is None


MOVED = (
    DAILY.replace("daily-1", "moved-1")
    .replace("Standup", "Moved")
    .replace("COUNT=5", "COUNT=6")
    .replace("T093000Z", "T100000Z")
    .replace("T103000Z", "T110000Z")
    .replace(
        "END:VEVENT\nEND:VCALENDAR",
        "EXDATE:20261203T100000Z\n"
        "END:VEVENT\nBEGIN:VEVENT\nUID:moved-1\nDTSTAMP:20261101T000000Z\n"
        "RECURRENCE-ID:20261201T100000Z\nDTSTART:20261201T140000Z\nDTEND:20261201T150000Z\n"
        "SUMMARY:Moved\nEND:VEVENT\nEND:VCALENDAR",
    )
)


async def test_splitting_at_a_moved_occurrence_keeps_the_series_slot_and_exceptions(dav):
    await put_raw(dav, MOVED)
    found = await dav.provider.events(dav.ops, T0, T0 + timedelta(days=10))
    moved = standups(found, "Moved")[1]
    assert moved.start == datetime(2026, 12, 1, 14, 0, tzinfo=UTC)
    edit = EventIn(title="Fresh", start=moved.start, end=moved.end, all_day=False)
    await dav.provider.update(dav.ops, moved.id, edit, "following")
    found = standups(await dav.provider.events(dav.ops, T0, T0 + timedelta(days=10)), "Fresh")
    assert [(e.start.day, e.start.hour) for e in found] == [(1, 14), (2, 10), (4, 10), (5, 10)]


async def test_a_file_holding_only_a_changed_occurrence_can_still_be_read(dav):
    only = (
        DAILY.replace("daily-1", "lone-1")
        .replace(
            "DTSTART:20261130T093000Z", "RECURRENCE-ID:20261201T093000Z\nDTSTART:20261201T110000Z"
        )
        .replace("DTEND:20261130T103000Z", "DTEND:20261201T120000Z")
        .replace("RRULE:FREQ=DAILY;COUNT=5\n", "")
    )
    await put_raw(dav, only)
    got = await dav.provider.get_event(dav.ops, f"{dav.ops}lone-1.ics|", with_rule=True)
    assert got is None  # no master: absent, not an error
    got = await dav.provider.get_event(
        dav.ops, f"{dav.ops}lone-1.ics|20261201T093000Z", with_rule=True
    )
    assert got is not None and got.start == datetime(2026, 12, 1, 11, 0, tzinfo=UTC)


async def test_a_single_event_made_to_repeat_keeps_its_zone(dav):
    made = await dav.provider.create(dav.ops, timed(8, 22, "Late"))
    edit = timed(8, 22, "Late").model_copy(update={"repeat": "weekly", "zone": "Europe/Berlin"})
    await dav.provider.update(dav.ops, made.id, edit, "all")
    assert "TZID=Europe/Berlin" in raw_of(dav, made.id.split("|")[0].rsplit("/", 1)[1][:-4])


class _Odd:
    """A server that answers too much, or sends the client to another host."""

    def __init__(self, other: str):
        import http.server
        import threading

        outer = self
        outer.other, outer.asked_elsewhere = other, []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_ANY(self):
                if self.path.startswith("/big/"):
                    self.send_response(207)
                    self.send_header("Content-Length", str(21_000_000))
                    self.end_headers()
                    try:
                        self.wfile.write(b" " * 21_000_000)
                    except OSError:
                        pass
                else:
                    self.send_response(302)
                    self.send_header("Location", f"{outer.other}/elsewhere/")
                    self.send_header("Content-Length", "0")
                    self.end_headers()

            do_PROPFIND = do_REPORT = do_GET = do_ANY

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def _provider(cal, url: str) -> CalDavCalendar:
    cal.hub.creds["acc_x"] = {
        "kind": "password",
        "provider": "caldav",
        "address": "ana@example.com",
        "username": "ana",
        "password": "x",
        "caldav": {"url": url},
    }
    return CalDavCalendar("acc_x", cal.app.state.accounts)


async def test_an_answer_over_20_mb_is_refused(cal):
    import http.server
    import threading

    seen = []

    class Elsewhere(http.server.BaseHTTPRequestHandler):
        def do_PROPFIND(self):
            seen.append(self.path)
            self.send_response(207)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    odd = _Odd(f"http://127.0.0.1:{other.server_port}")
    try:
        with pytest.raises(ProviderError) as err:
            await _provider(cal, f"{odd.url}/big/").calendars()
        assert "too large" in err.value.message
    finally:
        odd.server.shutdown()
        other.shutdown()


async def test_a_redirect_to_another_host_is_not_followed(cal):
    import http.server
    import threading

    seen = []

    class Elsewhere(http.server.BaseHTTPRequestHandler):
        def do_PROPFIND(self):
            seen.append(self.path)
            self.send_response(207)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_PROPFIND

        def log_message(self, *args):
            pass

    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    odd = _Odd(f"http://127.0.0.1:{other.server_port}")
    try:
        with pytest.raises(ProviderError):
            await _provider(cal, f"{odd.url}/moved/").calendars()
        assert seen == []
    finally:
        odd.server.shutdown()
        other.shutdown()


async def test_connect_refuses_host_that_now_resolves_to_blocked_address(dav):
    from unittest.mock import patch

    from omnikrux import blocked_hosts

    async def moved(host):
        return ["169.254.169.254"]

    with patch.object(blocked_hosts, "_addresses", moved), pytest.raises(ProviderError) as got:
        await dav.provider.calendars()
    assert got.value.message == blocked_hosts.REFUSED


async def test_connect_goes_to_the_address_that_was_checked(cal, dav, monkeypatch):
    from omnikrux import blocked_hosts

    calls = []

    async def lookup(
        host,
    ):  # a second lookup through here would get metadata; a real one, the guard
        calls.append(host)
        return ["127.0.0.1"] if len(calls) == 1 else ["169.254.169.254"]

    monkeypatch.setattr(blocked_hosts, "_addresses", lookup)
    named = dav.base.replace("127.0.0.1", "dav.rebind.test")  # the test guard refuses real DNS
    (info,) = await _provider(cal, f"{named}/ana/").calendars()
    assert info.name == "ops" and info.id.startswith(named)  # the name stayed in the URL
    assert calls == ["dav.rebind.test"]


def test_other_hosts_the_server_names_are_checked_too(monkeypatch):
    import socket

    from omnikrux import blocked_hosts
    from omnikrux.calendar.providers.caldav import _Checked

    checked = _Checked("Dav.Example.com", ["::1", "127.0.0.1"])
    found = checked.getaddrinfo("dav.example.com", 443, socket.AF_UNSPEC, socket.SOCK_STREAM)
    assert [info[4][0] for info in found] == ["::1", "127.0.0.1"]  # each checked address, in turn
    found = checked.getaddrinfo("dav.example.com", 443, socket.AF_INET, socket.SOCK_STREAM)
    assert [info[4][0] for info in found] == ["127.0.0.1"]
    metadata = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 80))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: metadata)
    with pytest.raises(socket.gaierror, match=blocked_hosts.REFUSED):
        checked.getaddrinfo("p01.rebind.test", 80, socket.AF_UNSPEC, socket.SOCK_STREAM)


async def test_a_save_says_it_is_newer_in_the_stored_file(dav, monkeypatch):
    """X128 F10: DTSTAMP moves to now and SEQUENCE goes up on every save, invited or not."""
    # DTSTAMP has whole seconds: give the two saves their own times
    clock = iter(datetime(2026, 12, 1, 9, 0, s, tzinfo=UTC) for s in range(60))
    monkeypatch.setattr("omnikrux.calendar.providers.caldav.now", lambda: next(clock))
    made = await dav.provider.create(dav.ops, timed(1, 14, "Retro"))
    path = made.id.partition("|")[0]

    def text() -> str:
        return httpx.get(path, auth=("ana", "x")).text.replace("\r\n ", "")

    first = await asyncio.to_thread(text)
    await dav.provider.update(dav.ops, made.id, timed(1, 15, "Retro moved"), "this")
    second = await asyncio.to_thread(text)
    seq = lambda t: int(
        next((l for l in t.splitlines() if l.startswith("SEQUENCE:")), "SEQUENCE:0")[9:]
    )
    stamp = lambda t: next(l for l in t.splitlines() if l.startswith("DTSTAMP"))
    assert seq(second) == seq(first) + 1
    assert stamp(second) != "DTSTAMP:20261201T000000Z"
    assert stamp(second) != stamp(first)


def test_a_calendar_is_writable_only_when_the_server_says_so():
    """X128 F2: read from the privilege set; a server that does not say keeps it usable."""
    from caldav.elements.dav import CurrentUserPrivilegeSet

    from omnikrux.calendar.providers.caldav import _can_write

    tag = CurrentUserPrivilegeSet.tag

    class Cal:
        def __init__(self, got):
            self.got = got

        def get_properties(self, _):
            if isinstance(self.got, Exception):
                raise self.got
            return self.got

    assert _can_write(Cal({tag: ["{DAV:}read", "{DAV:}write"]}))
    assert _can_write(Cal({tag: ["{DAV:}all"]}))
    assert not _can_write(
        Cal({tag: ["{DAV:}read", "{urn:ietf:params:xml:ns:caldav}read-free-busy"]})
    )
    assert _can_write(Cal({}))
    assert _can_write(Cal(OSError("no answer")))


def test_a_403_is_not_the_password():
    """X128 F2: 403 means the account may not do it; only 401 means sign in again."""
    from caldav.lib import error

    from omnikrux.calendar.providers.caldav import _mapped

    denied, wrong = error.AuthorizationError(), error.AuthorizationError()
    denied.status, wrong.status = 403, 401
    assert _mapped(denied).code == "rejected" and "password" not in _mapped(denied).message
    assert _mapped(wrong).code == "sign_in_expired"


@pytest.mark.parametrize("end", ["\r\n", "\n"], ids=["crlf", "lf"])
def test_many_blank_lines_do_not_hold_up_the_zone_check(end):
    began = time.perf_counter()
    assert not oversized_zone("BEGIN:VCALENDAR" + end * 128_000 + "x")
    assert time.perf_counter() - began < 1
