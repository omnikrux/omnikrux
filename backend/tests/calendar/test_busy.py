"""C20: busy-only accounts show blocks of time and nothing else; find a time."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from omnikrux.calendar.busy import blocks
from tests.calendar.test_events import RANGE, cal_two  # noqa: F401 (fixture)

BUSY = "/api/calendar/busy?start=2026-12-01T00:00:00Z&end=2026-12-08T00:00:00Z"
UTC_ZONE = ZoneInfo("UTC")


def lend_busy(cal) -> None:
    """acc_m belongs to Bo; Ada sees it as busy times only."""
    cal.hub.reach["acc_m"] = {"u-bo"}
    cal.hub.busy["acc_m"] = {"u-ada"}


def find(**more) -> dict:
    return {
        "accounts": ["acc_g", "acc_m"],
        "start": "2026-12-03T00:00:00Z",
        "end": "2026-12-04T00:00:00Z",
        "minutes": 60,
        "from_hour": 8,
        "to_hour": 12,
        "zone": "UTC",
        **more,
    }


def ev(start, end, all_day=False, **more):
    return {"start": start, "end": end, "all_day": all_day, **more}


def at(h, d=3):
    return datetime(2026, 12, d, h, tzinfo=UTC)


def test_blocks_join_clip_and_skip_what_is_not_busy():
    got = blocks(
        [
            ev("2026-12-03T08:00:00Z", "2026-12-03T09:00:00Z"),
            ev("2026-12-03T09:00:00Z", "2026-12-03T10:00:00Z"),
            ev("2026-12-03T11:00:00Z", "2026-12-03T12:00:00Z", free=True),
            ev("2026-12-03T13:00:00Z", "2026-12-03T14:00:00Z", status="declined"),
            ev("2026-12-03T15:00:00Z", "2026-12-03T16:00:00Z", status="cancelled"),
            ev("2026-12-02T23:00:00Z", "2026-12-03T01:00:00Z"),
        ],
        at(0),
        at(0, 4),
        UTC_ZONE,
    )
    assert got == [(at(0), at(1)), (at(8), at(10))]


def test_all_day_covers_the_day_in_calendars_zone():
    oslo = ZoneInfo("Europe/Oslo")
    got = blocks([ev("2026-12-03", "2026-12-04", all_day=True)], at(0, 1), at(0, 8), oslo)
    assert got == [(datetime(2026, 12, 2, 23, tzinfo=UTC), datetime(2026, 12, 3, 23, tzinfo=UTC))]


async def test_busy_answer_has_only_blocks(cal_two):  # noqa: F811
    lend_busy(cal_two)
    body = (await cal_two.client.get(BUSY)).json()
    (one,) = body["accounts"]
    assert set(one) == {"id", "name", "owner_name", "unknown", "blocks"}
    assert one["unknown"] is False and one["owner_name"] == "Bo"
    assert one["blocks"] == [
        {"start": "2026-12-03T08:00:00Z", "end": "2026-12-03T09:00:00Z", "all_day": False}
    ]
    assert "Dentist" not in str(body) and "m1" not in str(body)


async def test_other_screens_stay_closed_for_a_busy_account(cal_two):  # noqa: F811
    lend_busy(cal_two)
    listed = (await cal_two.client.get(RANGE)).json()
    assert all(not e["key"].startswith("acc_m/") for e in listed["events"])
    assert all(c["account_id"] != "acc_m" for c in listed["calendars"])
    one = await cal_two.client.get(
        "/api/calendar/events/one?account_id=acc_m&calendar_id=cal1&event_id=m1"
    )
    assert one.status_code in (403, 404)
    found = (await cal_two.client.get("/internal/hub/search?q=dentist")).json()
    assert found["items"] == []
    agenda = "/internal/hub/agenda?start=2026-12-01T00:00:00Z&end=2026-12-08T00:00:00Z"
    assert "Dentist" not in str((await cal_two.client.get(agenda)).json())


async def test_find_time_gives_slots_that_suit_everybody(cal_two):  # noqa: F811
    lend_busy(cal_two)
    body = (await cal_two.client.post("/api/calendar/find-time", json=find())).json()
    assert body["unknown"] == []
    # Bo is busy 08:00 to 09:00; first free hour in 08:00 to 12:00 starts at 09:00
    assert body["slots"][0] == {"start": "2026-12-03T09:00:00Z", "end": "2026-12-03T10:00:00Z"}


async def test_find_time_names_an_unreadable_account(cal_two):  # noqa: F811
    lend_busy(cal_two)
    cal_two.graph.down = True
    body = (await cal_two.client.post("/api/calendar/find-time", json=find())).json()
    assert body["unknown"] == ["acc_m"]
    assert body["slots"][0]["start"] == "2026-12-03T08:00:00Z"
    busy = (await cal_two.client.get(BUSY)).json()["accounts"][0]
    assert busy["unknown"] is True and busy["blocks"] == []


async def test_find_time_refuses_a_stranger_and_bad_input(cal_two):  # noqa: F811
    cal_two.hub.reach["acc_m"] = {"u-bo"}  # shared with nobody
    gone = await cal_two.client.post("/api/calendar/find-time", json=find())
    assert gone.status_code == 404
    bad = await cal_two.client.post(
        "/api/calendar/find-time", json=find(accounts=["acc_g"], from_hour=12, to_hour=8)
    )
    assert bad.status_code == 422


def test_free_slots_edges():
    from omnikrux.calendar.busy import FindIn, free_slots

    def find(taken, **kw):
        body = FindIn(accounts=["a"], start=at(0), end=at(0, 8), zone="UTC", **kw)
        return [s["start"] for s in free_slots(taken, body, at(0), at(0, 8), UTC_ZONE)]

    # Friday 2026-12-04 only: Thursday busy all day, weekend skipped, a 09:10 start rounds to 09:15.
    taken = [(at(0), at(0, 4)), (at(9, 4), datetime(2026, 12, 4, 9, 10, tzinfo=UTC))]
    assert find(taken, minutes=30, from_hour=9, to_hour=12)[:2] == [
        "2026-12-04T09:15:00Z",
        "2026-12-07T09:00:00Z",
    ]
    assert find([], minutes=60, from_hour=9, to_hour=24, weekends=True)[0] == "2026-12-03T09:00:00Z"
    # A zero length event keeps nobody busy.
    assert (
        blocks([ev("2026-12-03T10:00:00Z", "2026-12-03T10:00:00Z")], at(0), at(0, 4), UTC_ZONE)
        == []
    )


def lend_google(cal) -> None:
    cal.hub.reach["acc_g"] = {"u-bo"}
    cal.hub.busy["acc_g"] = {"u-ada"}


async def test_a_followed_calendar_adds_no_block_and_its_failure_is_not_unknown(
    cal_two,  # noqa: F811
    monkeypatch,
):
    from omnikrux.calendar.providers.google import GoogleCalendar

    lend_google(cal_two)
    cal_two.google.calendars = [
        {"id": "ops", "summary": "Ops team", "accessRole": "owner"},
        {"id": "odd", "summary": "Followed", "accessRole": "reader"},
    ]
    original = GoogleCalendar.events

    async def events(self, calendar_id, start, end):
        if calendar_id == "odd":
            raise KeyError("start")
        return await original(self, calendar_id, start, end)

    monkeypatch.setattr(GoogleCalendar, "events", events)
    (one,) = (await cal_two.client.get(BUSY)).json()["accounts"]
    assert one["unknown"] is False
    assert one["blocks"] == [
        {"start": "2026-12-02T09:30:00Z", "end": "2026-12-02T10:00:00Z", "all_day": False}
    ]


async def test_an_account_with_no_own_calendar_is_unknown_not_free(cal_two):  # noqa: F811
    lend_google(cal_two)
    cal_two.google.calendars = [{"id": "ops", "summary": "Followed", "accessRole": "reader"}]
    (one,) = (await cal_two.client.get(BUSY)).json()["accounts"]
    assert one["unknown"] is True and one["blocks"] == []


async def test_calendars_say_whose_account_they_are(cal_two):  # noqa: F811
    cal_two.hub.accounts[1]["mine"] = False  # acc_m is shared with Ada in full
    body = (await cal_two.client.get(RANGE)).json()
    assert {c["account_id"]: c["mine"] for c in body["calendars"] if c["provider"] != "team"} == {
        "acc_g": True,
        "acc_m": False,
    }
