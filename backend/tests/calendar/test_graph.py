from datetime import UTC, date, datetime, timedelta

import aiohttp
import pytest
import pytest_asyncio

from omnikrux.calendar.providers import EventIn, ProviderError
from omnikrux.calendar.providers.graph import GraphCalendar
from tests.calendar.conftest import NOW
from tests.calendar.fake_graph import TOKEN, FakeGraph
from tests.hub.split import bind, serving

WEEK = datetime(2026, 12, 8, 9, tzinfo=UTC)


def lent(token: str = TOKEN) -> dict:
    return {
        "kind": "oauth",
        "provider": "microsoft",
        "access_token": token,
        "expires_at": (NOW + timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "address": "ana@example.com",
    }


@pytest_asyncio.fixture
async def graph(cal):
    fake = FakeGraph()
    sock = bind()
    cal.hub.creds["acc_m"] = lent()
    async with serving(fake.app(), [sock]), aiohttp.ClientSession() as http:
        port = sock.getsockname()[1]
        fake.port = port
        yield (
            GraphCalendar("acc_m", cal.app.state.accounts, http, f"http://127.0.0.1:{port}"),
            fake,
            cal,
        )


def raw(eid: str, hour: int, day: int = 8, **more) -> dict:
    return {
        "id": eid,
        "subject": eid,
        "isAllDay": False,
        "start": {"dateTime": f"2026-12-{day:02d}T{hour:02d}:00:00.0000000", "timeZone": "UTC"},
        "end": {"dateTime": f"2026-12-{day:02d}T{hour + 1:02d}:00:00.0000000", "timeZone": "UTC"},
        **more,
    }


def series(fake: FakeGraph) -> None:
    fake.events["m1"] = raw("m1", 9, 1, _master=True)
    fake.events["m1_8"] = raw("m1_8", 9, 8, seriesMasterId="m1")


async def test_lists_calendars_and_pages(graph):
    provider, fake, _ = graph
    fake.calendars = [
        {"id": "a", "name": "Calendar", "canEdit": True, "hexColor": "#abcdef"},
        {"id": "b", "name": "Birthdays", "canEdit": False, "canShare": False, "hexColor": ""},
        {"id": "c", "name": "Team", "canEdit": True},
    ]
    calendars = await provider.calendars()
    assert [(c.name, c.writable) for c in calendars] == [
        ("Calendar", True),
        ("Birthdays", False),
        ("Team", True),
    ]
    assert [c.own for c in calendars] == [True, False, True]  # a missing canShare is own
    assert calendars[0].colour == "#abcdef"
    series(fake)
    fake.events["x"] = raw("x", 12, 9)
    fake.events["y"] = raw("y", 13, 10)
    got = await provider.events("a", NOW, NOW + timedelta(days=30))
    assert [e.id for e in got] == ["m1_8", "x", "y"]
    assert got[0].series_id == "m1"
    assert got[0].start == WEEK
    assert fake.calls[-1][4]["prefer"] == 'outlook.timezone="UTC", outlook.body-content-type="text"'


async def test_all_day_event_keeps_dates(graph):
    provider, fake, _ = graph
    fake.events["d"] = raw("d", 0, 25, isAllDay=True)
    fake.events["d"]["end"]["dateTime"] = "2026-12-26T00:00:00.0000000"
    (event,) = await provider.events("a", NOW, NOW + timedelta(days=30))
    assert event.all_day and event.start == date(2026, 12, 25) and event.end == date(2026, 12, 26)


async def test_never_follows_foreign_next_link(graph):
    provider, fake, _ = graph
    fake.calendars = [{"id": "a", "name": "A", "canEdit": True}]
    fake.foreign_link = f"http://localhost:{fake.port}/foreign/x"
    assert len(await provider.calendars()) == 1
    assert fake.foreign_hits == 0


async def test_scope_all_uses_series_master(graph):
    provider, fake, _ = graph
    series(fake)
    data = EventIn(
        title="Standup",
        start=WEEK + timedelta(hours=1),
        end=WEEK + timedelta(hours=2),
        all_day=False,
    )
    await provider.update("a", "m1_8", data, "all")
    assert fake.events["m1"]["start"]["dateTime"] == "2026-12-01T10:00:00"
    assert fake.events["m1"]["subject"] == "Standup"
    assert fake.events["m1_8"]["start"]["dateTime"].startswith("2026-12-08T09:00")


async def test_scope_this_changes_only_the_occurrence(graph):
    provider, fake, _ = graph
    series(fake)
    data = EventIn(
        title="Moved",
        start=WEEK + timedelta(days=1),
        end=WEEK + timedelta(days=1, hours=1),
        all_day=False,
    )
    await provider.update("a", "m1_8", data, "this")
    assert fake.events["m1_8"]["start"]["dateTime"] == "2026-12-09T09:00:00"
    assert fake.events["m1"]["subject"] == "m1"


async def test_edit_all_to_other_day_refused(graph):
    provider, fake, _ = graph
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


async def test_create_weekly_sends_pattern(graph):
    provider, fake, _ = graph
    data = EventIn(
        title="Review", start=WEEK, end=WEEK + timedelta(hours=1), all_day=False, repeat="weekly"
    )
    await provider.create("a", data)
    recurrence = fake.calls[-1][3]["recurrence"]
    assert recurrence["pattern"] == {"type": "weekly", "interval": 1, "daysOfWeek": ["tuesday"]}
    assert recurrence["range"] == {"type": "noEnd", "startDate": "2026-12-08"}


async def test_delete_all_removes_the_series(graph):
    provider, fake, _ = graph
    series(fake)
    await provider.delete("a", "m1_8", "all")
    assert "m1" not in fake.events


async def test_missing_event_is_not_found(graph):
    provider, _, _ = graph
    assert await provider.get_event("a", "nope") is None
    with pytest.raises(ProviderError) as err:
        await provider.delete("a", "nope", "this")
    assert err.value.code == "not_found"


async def test_bad_token_is_sign_in_expired_after_one_retry(graph):
    provider, _, cal = graph
    cal.hub.creds["acc_m"] = lent("tok-bad")
    with pytest.raises(ProviderError) as err:
        await provider.calendars()
    assert err.value.code == "sign_in_expired"
    assert len(cal.hub.credential_calls) == 2


async def test_provider_error_body_never_surfaces(graph):
    provider, fake, _ = graph
    fake.down = True
    with pytest.raises(ProviderError) as err:
        await provider.calendars()
    assert err.value.code == "unreachable"
    assert "secret" not in err.value.message


def berlin_series(fake: FakeGraph) -> None:
    def local(hour: int) -> dict:
        return {"dateTime": f"2026-07-06T{hour:02d}:00:00.0000000", "timeZone": "Europe/Berlin"}

    def utc(day: int) -> dict:
        return {"dateTime": f"2026-07-{day:02d}T07:00:00.0000000", "timeZone": "UTC"}

    fake.events["m1"] = {
        "id": "m1",
        "subject": "Standup",
        "isAllDay": False,
        "_master": True,
        "originalStartTimeZone": "Europe/Berlin",
        "start": utc(6),
        "end": {**utc(6), "dateTime": "2026-07-06T08:00:00.0000000"},
        "_views": {"Europe/Berlin": {"start": local(9), "end": local(10)}},
    }
    fake.events["m1_13"] = {
        "id": "m1_13",
        "subject": "Standup",
        "isAllDay": False,
        "seriesMasterId": "m1",
        "start": utc(13),
        "end": {**utc(13), "dateTime": "2026-07-13T08:00:00.0000000"},
    }


def occurrence(title: str, minutes: int = 0) -> EventIn:
    start = datetime(2026, 7, 13, 7, 0, tzinfo=UTC) + timedelta(minutes=minutes)
    return EventIn(title=title, start=start, end=start + timedelta(hours=1), all_day=False)


async def test_renaming_a_series_does_not_rewrite_its_times(graph):
    """CA-7: only the text goes to Graph, so the series keeps its zone and its local time."""
    provider, fake, _ = graph
    berlin_series(fake)
    await provider.update("a", "m1_13", occurrence("Renamed"), "all")
    patch = [c for c in fake.calls if c[0] == "PATCH"][-1]
    assert patch[3]["subject"] == "Renamed" and "start" not in patch[3] and "end" not in patch[3]


async def test_moving_a_series_keeps_the_zone_it_was_made_in(graph):
    provider, fake, _ = graph
    berlin_series(fake)
    await provider.update("a", "m1_13", occurrence("Standup", 30), "all")
    assert fake.events["m1"]["start"] == {
        "dateTime": "2026-07-06T09:30:00",
        "timeZone": "Europe/Berlin",
    }
    assert fake.events["m1"]["end"] == {
        "dateTime": "2026-07-06T10:30:00",
        "timeZone": "Europe/Berlin",
    }


async def test_a_repeating_event_is_created_in_its_zone(graph):
    """CA-8: Monday 00:30 in Berlin is Sunday in UTC, but the series is a Monday series."""
    provider, fake, _ = graph
    data = EventIn(
        title="Early",
        start=datetime(2026, 7, 5, 22, 30, tzinfo=UTC),
        end=datetime(2026, 7, 5, 23, 30, tzinfo=UTC),
        all_day=False,
        repeat="weekly",
        zone="Europe/Berlin",
        uid="b" * 32,
    )
    await provider.create("a", data)
    body = [c for c in fake.calls if c[0] == "POST"][-1][3]
    assert body["start"] == {"dateTime": "2026-07-06T00:30:00", "timeZone": "Europe/Berlin"}
    assert body["recurrence"]["pattern"]["daysOfWeek"] == ["monday"]
    assert body["recurrence"]["range"]["startDate"] == "2026-07-06"
    assert body["recurrence"]["range"]["recurrenceTimeZone"] == "Europe/Berlin"
    assert body["transactionId"] == "b" * 32


async def test_an_event_that_can_not_be_read_does_not_hide_the_others(graph):
    provider, fake, _ = graph
    fake.events["bad"] = {"id": "bad", "subject": "No times"}
    fake.events["ok"] = raw("ok", 9)
    assert [e.id for e in await provider.events("a", WEEK - timedelta(days=9), WEEK)] == ["ok"]


def _series(**more) -> dict:
    return {
        **raw("m1", 9, 1, _master=True),
        "originalStartTimeZone": "UTC",
        "recurrence": {
            "pattern": {"type": "daily", "interval": 1},
            "range": {"type": "noEnd", "startDate": "2026-12-01"},
        },
        **more,
    }


def _from_day_4() -> EventIn:
    return EventIn(
        title="Later",
        start=datetime(2026, 12, 4, 9, tzinfo=UTC),
        end=datetime(2026, 12, 4, 10, tzinfo=UTC),
        all_day=False,
    )


async def _refused(provider, fake) -> str:
    with pytest.raises(ProviderError) as err:
        await provider.update("a", "m1_4", _from_day_4(), "following")
    assert not [c for c in fake.calls if c[0] in ("POST", "PATCH", "DELETE")]
    return err.value.code


async def test_split_of_a_counted_series_is_refused(graph):
    provider, fake, _ = graph
    fake.events["m1"] = _series(
        recurrence={
            "pattern": {"type": "daily", "interval": 1},
            "range": {"type": "numbered", "numberOfOccurrences": 5, "startDate": "2026-12-01"},
        }
    )
    fake.events["m1_4"] = raw("m1_4", 9, 4, seriesMasterId="m1")
    assert await _refused(provider, fake) == "rejected"


@pytest.mark.parametrize(
    "more",
    [
        {"attendees": [{"emailAddress": {"address": "x@example.com"}}]},
        {"isOnlineMeeting": True},
        {"hasAttachments": True},
        {"cancelledOccurrences": ["OID.m1.2026-12-05"]},
    ],
)
async def test_split_with_guests_a_meeting_or_later_changes_is_refused(graph, more):
    provider, fake, _ = graph
    fake.events["m1"] = _series(**more)
    fake.events["m1_4"] = raw("m1_4", 9, 4, seriesMasterId="m1")
    assert await _refused(provider, fake) == "rejected"


async def test_split_copies_reminders_and_colour(graph):
    provider, fake, _ = graph
    fake.events["m1"] = _series(
        isReminderOn=True, reminderMinutesBeforeStart=15, categories=["Red category"]
    )
    fake.events["m1_4"] = raw("m1_4", 9, 4, seriesMasterId="m1")
    await provider.update("a", "m1_4", _from_day_4(), "following")
    made = [c for c in fake.calls if c[0] == "POST"][-1][3]
    assert made["reminderMinutesBeforeStart"] == 15 and made["categories"] == ["Red category"]
    assert "attendees" not in made


LONG = "Runbook line. " * 40  # well past the 255 characters of bodyPreview


async def test_an_html_description_is_read_whole_and_a_title_change_leaves_it_alone(graph):
    """CB-11: asked for text, Outlook gives the full description; an untouched one is not sent back."""
    provider, fake, _ = graph
    fake.events["h1"] = raw(
        "h1",
        9,
        8,
        body={"contentType": "html", "content": f"<html><body><p>{LONG}</p></body></html>"},
        bodyPreview=LONG[:255],
        _html=LONG,
    )
    event = await provider.get_event("a", "h1")
    assert event.description == LONG
    await provider.update(
        "a",
        "h1",
        EventIn(
            title="Renamed",
            start=WEEK,
            end=WEEK + timedelta(hours=1),
            all_day=False,
            description=LONG,
        ),
        "this",
    )
    patch = [c for c in fake.calls if c[0] == "PATCH"][-1]
    assert patch[3]["subject"] == "Renamed" and "body" not in patch[3]
    assert fake.events["h1"]["body"]["content"].startswith("<html>")  # the HTML copy survived


async def test_a_changed_description_is_sent(graph):
    provider, fake, _ = graph
    fake.events["h2"] = raw(
        "h2", 9, 8, body={"contentType": "html", "content": f"<p>{LONG}</p>"}, _html=LONG
    )
    data = EventIn(
        title="h2",
        start=WEEK,
        end=WEEK + timedelta(hours=1),
        all_day=False,
        description="New words",
    )
    await provider.update("a", "h2", data, "this")
    patch = [c for c in fake.calls if c[0] == "PATCH"][-1]
    assert patch[3]["body"] == {"contentType": "text", "content": "New words"}


async def test_split_keeps_the_html_description_of_the_series(graph):
    provider, fake, _ = graph
    html = f"<p>{LONG}</p>"
    fake.events["m1"] = _series(body={"contentType": "html", "content": html}, _html=LONG)
    fake.events["m1_4"] = raw("m1_4", 9, 4, seriesMasterId="m1")
    data = _from_day_4()
    data.keep_text = True
    await provider.update("a", "m1_4", data, "following")
    made = [c for c in fake.calls if c[0] == "POST"][-1][3]
    assert made["body"] == {"contentType": "html", "content": html}


async def test_a_series_description_that_is_unchanged_is_not_sent_back(graph):
    provider, fake, _ = graph
    fake.events["m1"] = _series(
        body={"contentType": "html", "content": f"<p>{LONG}</p>"}, _html=LONG
    )
    fake.events["m1_4"] = raw("m1_4", 9, 4, seriesMasterId="m1")
    data = EventIn(
        title="Renamed",
        start=datetime(2026, 12, 4, 9, tzinfo=UTC),
        end=datetime(2026, 12, 4, 10, tzinfo=UTC),
        all_day=False,
        description=LONG,
    )
    await provider.update("a", "m1_4", data, "all")
    patch = [c for c in fake.calls if c[0] == "PATCH"][-1]
    assert patch[1].endswith("/m1") and "body" not in patch[3]


async def test_a_description_is_sent_when_the_event_can_not_be_read_back(graph):
    provider, fake, _ = graph
    data = EventIn(
        title="x",
        start=WEEK,
        end=WEEK + timedelta(hours=1),
        all_day=False,
        description="Words",
    )
    fake.events["gone"] = raw("gone", 9, 8)
    real = provider._raw

    async def blind(event_id, *a, **k):
        return None

    provider._raw = blind
    await provider.update("a", "gone", data, "this")
    provider._raw = real
    patch = [c for c in fake.calls if c[0] == "PATCH"][-1]
    assert patch[3]["body"]["content"] == "Words"


async def test_split_with_only_a_new_title_carries_the_html_body_and_a_new_text_replaces_it(graph):
    provider, fake, _ = graph
    html = {"contentType": "html", "content": f"<p><a href='https://x.example'>{LONG}</a></p>"}
    fake.events["m1"] = _series(body=html, _html=LONG)
    fake.events["m1_4"] = raw("m1_4", 9, 4, seriesMasterId="m1")
    same = _from_day_4()
    same.description = LONG
    await provider.update("a", "m1_4", same, "following")
    assert [c for c in fake.calls if c[0] == "POST"][-1][3]["body"] == html
    fake.events["m1"] = _series(body=html, _html=LONG)
    changed = _from_day_4()
    changed.description = "New words"
    await provider.update("a", "m1_4", changed, "following")
    assert [c for c in fake.calls if c[0] == "POST"][-1][3]["body"] == {
        "contentType": "text",
        "content": "New words",
    }
