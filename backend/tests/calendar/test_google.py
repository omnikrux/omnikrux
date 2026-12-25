from datetime import UTC, date, datetime, timedelta

import aiohttp
import pytest
import pytest_asyncio

from omnikrux.calendar.providers import EventIn, ProviderError
from omnikrux.calendar.providers.google import GoogleCalendar
from tests.calendar.conftest import NOW
from tests.calendar.fake_google import TOKEN, FakeGoogle
from tests.hub.split import bind, serving

WEEK = datetime(2026, 12, 8, 9, tzinfo=UTC)


def lent(token: str = TOKEN) -> dict:
    return {
        "kind": "oauth",
        "provider": "google",
        "access_token": token,
        "expires_at": (NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "address": "ana@example.com",
    }


@pytest_asyncio.fixture
async def google(cal):
    fake = FakeGoogle()
    sock = bind()
    cal.hub.creds["acc_g"] = lent()
    async with serving(fake.app(), [sock]), aiohttp.ClientSession() as http:
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        yield GoogleCalendar("acc_g", cal.app.state.accounts, http, base), fake, cal


def raw(eid: str, hour: int, day: int = 8, **more) -> dict:
    return {
        "id": eid,
        "summary": eid,
        "start": {"dateTime": f"2026-12-{day:02d}T{hour:02d}:00:00Z"},
        "end": {"dateTime": f"2026-12-{day:02d}T{hour + 1:02d}:00:00Z"},
        **more,
    }


def series(fake: FakeGoogle) -> None:
    master = raw("m1", 9, 1, _master=True)
    master["start"]["timeZone"] = "Europe/Berlin"
    fake.events["m1"] = master
    fake.events["m1_8"] = raw("m1_8", 9, 8, recurringEventId="m1")


async def test_lists_all_pages_and_occurrences(google):
    provider, fake, _ = google
    fake.calendars = [
        {"id": "a", "summary": "Work", "accessRole": "owner", "backgroundColor": "#112233"},
        {"id": "b", "summary": "Holidays", "accessRole": "reader"},
        {"id": "c", "summary": "Team", "summaryOverride": "Mine", "accessRole": "writer"},
    ]
    calendars = await provider.calendars()
    assert [(c.name, c.writable) for c in calendars] == [
        ("Work", True),
        ("Holidays", False),
        ("Mine", True),
    ]
    assert [c.own for c in calendars] == [True, False, False]
    assert calendars[0].colour == "#112233"
    series(fake)
    fake.events["x"] = raw("x", 12, 9)
    fake.events["y"] = raw("y", 13, 10)
    got = await provider.events("a", NOW, NOW + timedelta(days=30))
    assert [e.id for e in got] == ["m1_8", "x", "y"]
    assert got[0].series_id == "m1"
    assert fake.calls[-1][2]["singleEvents"] == "true"


async def test_all_day_event_keeps_dates(google):
    provider, fake, _ = google
    fake.events["d"] = {
        "id": "d",
        "summary": "Holiday",
        "start": {"date": "2026-12-25"},
        "end": {"date": "2026-12-26"},
    }
    (event,) = await provider.events("a", NOW, NOW + timedelta(days=30))
    assert event.all_day and event.start == date(2026, 12, 25)


async def test_edit_all_shifts_master_time(google):
    provider, fake, _ = google
    series(fake)
    data = EventIn(
        title="Standup",
        start=WEEK + timedelta(hours=1),
        end=WEEK + timedelta(hours=2),
        all_day=False,
    )
    await provider.update("a", "m1_8", data, "all")
    master = fake.events["m1"]
    assert master["start"] == {"dateTime": "2026-12-01T10:00:00Z", "timeZone": "Europe/Berlin"}
    assert master["summary"] == "Standup"
    assert fake.events["m1_8"]["start"]["dateTime"] == "2026-12-08T09:00:00Z"


async def test_edit_this_changes_only_the_occurrence(google):
    provider, fake, _ = google
    series(fake)
    data = EventIn(
        title="Moved",
        start=WEEK + timedelta(days=1),
        end=WEEK + timedelta(days=1, hours=1),
        all_day=False,
    )
    await provider.update("a", "m1_8", data, "this")
    assert fake.events["m1_8"]["start"]["dateTime"] == "2026-12-09T09:00:00Z"
    assert fake.events["m1"]["summary"] == "m1"


async def test_edit_all_to_other_day_refused(google):
    provider, fake, _ = google
    series(fake)
    data = EventIn(
        title="x",
        start=WEEK + timedelta(days=1),
        end=WEEK + timedelta(days=1, hours=1),
        all_day=False,
    )
    with pytest.raises(ProviderError) as err:
        await provider.update("a", "m1_8", data, "all")
    assert err.value.code == "series_move"
    assert not [c for c in fake.calls if c[0] == "PATCH"]


async def test_create_weekly_sends_rule(google):
    provider, fake, _ = google
    data = EventIn(
        title="Review", start=WEEK, end=WEEK + timedelta(hours=1), all_day=False, repeat="weekly"
    )
    await provider.create("a", data)
    assert fake.calls[-1][3]["recurrence"] == ["RRULE:FREQ=WEEKLY"]


async def test_delete_all_removes_the_series(google):
    provider, fake, _ = google
    series(fake)
    await provider.delete("a", "m1_8", "all")
    assert "m1" not in fake.events


async def test_missing_event_is_not_found(google):
    provider, _, _ = google
    assert await provider.get_event("a", "nope") is None
    with pytest.raises(ProviderError) as err:
        await provider.delete("a", "nope", "this")
    assert err.value.code == "not_found"


async def test_401_asks_hub_once_then_works(google):
    provider, fake, cal = google
    fake.reject_first = 1
    await provider.calendars()
    assert len(cal.hub.credential_calls) == 2


async def test_401_twice_is_sign_in_expired(google):
    provider, fake, cal = google
    fake.reject_first = 5
    with pytest.raises(ProviderError) as err:
        await provider.calendars()
    assert err.value.code == "sign_in_expired"
    assert len(cal.hub.credential_calls) == 2


async def test_provider_error_body_never_surfaces(google):
    provider, fake, _ = google
    fake.down = True
    with pytest.raises(ProviderError) as err:
        await provider.calendars()
    assert err.value.code == "unreachable"
    assert "secret" not in err.value.message


async def test_a_repeating_event_is_created_with_its_zone(google):
    """CA-8: Google repeats it at the same local time all year; CA-267: a retry reuses the id."""
    provider, fake, _ = google
    data = EventIn(
        title="Daily",
        start=datetime(2026, 7, 6, 7, 0, tzinfo=UTC),
        end=datetime(2026, 7, 6, 8, 0, tzinfo=UTC),
        all_day=False,
        repeat="daily",
        zone="Europe/Berlin",
        uid="c" * 32,
    )
    await provider.create("a", data)
    body = [c for c in fake.calls if c[0] == "POST"][-1][3]
    assert body["start"] == {"dateTime": "2026-07-06T07:00:00Z", "timeZone": "Europe/Berlin"}
    assert body["end"]["timeZone"] == "Europe/Berlin" and body["id"] == "c" * 32


async def test_an_event_that_can_not_be_read_does_not_hide_the_others(google):
    provider, fake, _ = google
    fake.events["bad"] = {"id": "bad", "summary": "No times"}
    fake.events["ok"] = raw("ok", 9)
    # the fake sorts by start, so the broken one is kept out of its list
    fake.events["bad"]["start"] = {"dateTime": "not a time"}
    fake.events["bad"]["end"] = {"dateTime": "not a time"}
    assert [e.id for e in await provider.events("a", WEEK - timedelta(days=9), WEEK)] == ["ok"]


async def test_create_writes_the_end_of_a_repeat_and_the_location(google):
    provider, fake, _ = google
    data = EventIn(
        title="Review",
        start=WEEK,
        end=WEEK + timedelta(hours=1),
        all_day=False,
        repeat="weekly",
        count=3,
        location="Room 4",
    )
    await provider.create("a", data)
    body = fake.calls[-1][3]
    assert body["recurrence"] == ["RRULE:FREQ=WEEKLY;COUNT=3"] and body["location"] == "Room 4"
    made = fake.events["ev1"]
    until = data.model_copy(update={"count": None, "until": date(2026, 12, 22)})
    await provider.create("a", until)
    assert fake.calls[-1][3]["recurrence"] == ["RRULE:FREQ=WEEKLY;UNTIL=20261222T235959Z"]
    assert made["location"] == "Room 4"


async def test_an_end_set_elsewhere_shows_and_stays_on_a_save(google):
    provider, fake, _ = google
    series(fake)
    fake.events["m1"]["recurrence"] = ["RRULE:FREQ=WEEKLY;BYDAY=TU;COUNT=4", "EXDATE:20261215"]
    got = await provider.get_event("a", "m1_8", with_rule=True)
    assert (got.repeat, got.count, got.until) == ("weekly", 4, None)
    data = EventIn(title="Same", start=WEEK, end=WEEK + timedelta(hours=1), all_day=False)
    await provider.update("a", "m1_8", data, "all")
    assert fake.events["m1"]["recurrence"][0] == "RRULE:FREQ=WEEKLY;BYDAY=TU;COUNT=4"


async def test_this_and_following_starts_a_new_series_and_cuts_the_old_one(google):
    provider, fake, _ = google
    series(fake)
    fake.events["m1"]["recurrence"] = ["RRULE:FREQ=WEEKLY;COUNT=4"]
    data = EventIn(title="New", start=WEEK, end=WEEK + timedelta(hours=1), all_day=False)
    made = await provider.update("a", "m1_8", data, "following")
    new = fake.events[made.id]
    assert new["summary"] == "New" and new["recurrence"] == ["RRULE:FREQ=WEEKLY;COUNT=3"]
    assert new["start"] == {"dateTime": "2026-12-08T09:00:00Z", "timeZone": "Europe/Berlin"}
    assert fake.events["m1"]["recurrence"] == ["RRULE:FREQ=WEEKLY;UNTIL=20261208T085959Z"]


async def test_a_failed_cut_takes_the_new_series_back(google):
    provider, fake, _ = google
    series(fake)
    fake.events["m1"]["recurrence"] = ["RRULE:FREQ=WEEKLY;COUNT=4"]

    async def refuse(*args):
        raise ProviderError("rejected", "no")

    provider._cut = refuse
    data = EventIn(title="New", start=WEEK, end=WEEK + timedelta(hours=1), all_day=False)
    with pytest.raises(ProviderError) as err:
        await provider.update("a", "m1_8", data, "following")
    assert err.value.code == "split_failed" and "Nothing was changed" in err.value.message
    assert [e["id"] for e in fake.events.values() if e["summary"] == "New"] == []


async def test_an_unclear_cut_keeps_both_series_and_says_to_check(google):
    provider, fake, _ = google
    series(fake)
    fake.events["m1"]["recurrence"] = ["RRULE:FREQ=WEEKLY;COUNT=4"]

    async def timed_out(*args):
        raise ProviderError("unreachable", "no answer")

    provider._cut = timed_out
    data = EventIn(title="New", start=WEEK, end=WEEK + timedelta(hours=1), all_day=False)
    with pytest.raises(ProviderError) as err:
        await provider.update("a", "m1_8", data, "following")
    assert err.value.code == "split_failed" and "check" in err.value.message.lower()
    assert [e["id"] for e in fake.events.values() if e["summary"] == "New"] != []


@pytest.mark.parametrize(
    "more",
    [
        {"attendees": [{"email": "x@example.com"}]},
        {"hangoutLink": "https://meet.example.com/x"},
        {"attachments": [{"fileUrl": "https://example.com/f"}]},
    ],
)
async def test_a_split_with_guests_a_meeting_link_or_attachments_is_refused(google, more):
    provider, fake, _ = google
    series(fake)
    fake.events["m1"].update(more, recurrence=["RRULE:FREQ=WEEKLY"])
    data = EventIn(title="New", start=WEEK, end=WEEK + timedelta(hours=1), all_day=False)
    before = len(fake.events)
    with pytest.raises(ProviderError) as err:
        await provider.update("a", "m1_8", data, "following")
    assert err.value.code == "rejected" and "all events or this event only" in err.value.message
    assert len(fake.events) == before


async def test_a_split_keeps_reminders_and_colour_in_the_new_series(google):
    provider, fake, _ = google
    series(fake)
    fake.events["m1"]["recurrence"] = ["RRULE:FREQ=WEEKLY"]
    fake.events["m1"]["colorId"] = "5"
    fake.events["m1"]["reminders"] = {"useDefault": False, "overrides": [{"minutes": 10}]}
    data = EventIn(title="New", start=WEEK, end=WEEK + timedelta(hours=1), all_day=False)
    made = await provider.update("a", "m1_8", data, "following")
    new = fake.events[made.id]
    assert new["colorId"] == "5" and new["reminders"]["overrides"] == [{"minutes": 10}]


async def test_split_count_is_taken_in_the_series_zone_across_a_clock_change(google):
    provider, fake, _ = google
    series(fake)
    fake.events["m1"]["start"] = {
        "dateTime": "2026-10-20T09:00:00+02:00",
        "timeZone": "Europe/Berlin",
    }
    fake.events["m1"]["recurrence"] = ["RRULE:FREQ=WEEKLY;COUNT=8"]
    fake.events["m1_8"]["start"] = {"dateTime": "2026-11-10T09:00:00+01:00"}
    start = datetime(2026, 11, 10, 8, 0, tzinfo=UTC)
    data = EventIn(title="New", start=start, end=start + timedelta(hours=1), all_day=False)
    made = await provider.update("a", "m1_8", data, "following")
    assert fake.events[made.id]["recurrence"] == ["RRULE:FREQ=WEEKLY;COUNT=5"]
