import asyncio
import time
from datetime import UTC, date, datetime, timedelta

import httpx
import icalendar
import pytest
import pytest_asyncio
from caldav import DAVClient

from omnikrux.calendar.providers import EventIn, ProviderError
from omnikrux.calendar.providers.caldav import CalDavCalendar, costly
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
