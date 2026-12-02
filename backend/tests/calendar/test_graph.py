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
        {"id": "b", "name": "Birthdays", "canEdit": False, "hexColor": ""},
        {"id": "c", "name": "Team", "canEdit": True},
    ]
    calendars = await provider.calendars()
    assert [(c.name, c.writable) for c in calendars] == [
        ("Calendar", True),
        ("Birthdays", False),
        ("Team", True),
    ]
    assert calendars[0].colour == "#abcdef"
    series(fake)
    fake.events["x"] = raw("x", 12, 9)
    fake.events["y"] = raw("y", 13, 10)
    got = await provider.events("a", NOW, NOW + timedelta(days=30))
    assert [e.id for e in got] == ["m1_8", "x", "y"]
    assert got[0].series_id == "m1"
    assert got[0].start == WEEK
    assert fake.calls[-1][4]["prefer"] == 'outlook.timezone="UTC"'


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
