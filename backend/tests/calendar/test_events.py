import asyncio
import json
import time
from contextlib import AsyncExitStack
from datetime import timedelta
from types import SimpleNamespace

import pytest_asyncio

from omnikrux.calendar.providers import Endpoints
from tests.calendar.conftest import NOW, start_cal
from tests.calendar.fake_google import TOKEN, FakeGoogle
from tests.calendar.fake_graph import FakeGraph
from tests.hub.split import bind, serving

RANGE = "/api/calendar/events?start=2026-11-30T00:00:00Z&end=2026-12-14T00:00:00Z"


def account(account_id: str, provider: str, **more) -> dict:
    return {
        "id": account_id,
        "provider": provider,
        "address": f"{account_id}@example.com",
        "name": "Work",
        "state": "connected",
        "needs": ["calendar"],
        "missing": [],
        **more,
    }


def lent(provider: str) -> dict:
    return {
        "kind": "oauth",
        "provider": provider,
        "access_token": TOKEN,
        "expires_at": (NOW + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "address": "ana@example.com",
    }


@pytest_asyncio.fixture
async def cal_two(tmp_path):
    async with AsyncExitStack() as stack:
        google, graph = FakeGoogle(), FakeGraph()
        socks = [bind(), bind()]
        await stack.enter_async_context(serving(google.app(), [socks[0]]))
        await stack.enter_async_context(serving(graph.app(), [socks[1]]))
        endpoints = Endpoints(
            google=f"http://127.0.0.1:{socks[0].getsockname()[1]}",
            graph=f"http://127.0.0.1:{socks[1].getsockname()[1]}",
        )
        cal = await start_cal(
            stack,
            tmp_path,
            endpoints=endpoints,
            accounts=[account("acc_g", "google"), account("acc_m", "microsoft")],
        )
        cal.hub.creds["acc_g"], cal.hub.creds["acc_m"] = lent("google"), lent("microsoft")
        google.calendars = [{"id": "ops", "summary": "Ops team", "accessRole": "owner"}]
        google.events["standup_20261202T093000Z"] = {
            "id": "standup_20261202T093000Z",
            "summary": "Standup",
            "start": {"dateTime": "2026-12-02T09:30:00Z"},
            "end": {"dateTime": "2026-12-02T10:00:00Z"},
        }
        graph.calendars = [{"id": "cal1", "name": "Calendar", "canEdit": True}]
        graph.events["m1"] = {
            "id": "m1",
            "subject": "Dentist",
            "isAllDay": False,
            "start": {"dateTime": "2026-12-03T08:00:00.0000000", "timeZone": "UTC"},
            "end": {"dateTime": "2026-12-03T09:00:00.0000000", "timeZone": "UTC"},
        }
        yield SimpleNamespace(
            client=cal.client, hub=cal.hub, app=cal.app, google=google, graph=graph
        )


def cal_of(body: dict, key: str) -> dict:
    return next(c for c in body["calendars"] if c["key"] == key)


def titles(body: dict, key: str) -> list[str]:
    return [e["title"] for e in body["events"] if e["calendar"] == key]


def edit(title: str, **more) -> dict:
    return {
        "account_id": "acc_g",
        "calendar_id": "ops",
        "event_id": "standup_20261202T093000Z",
        "scope": "this",
        "event": {
            "title": title,
            "start": "2026-12-02T09:30:00Z",
            "end": "2026-12-02T10:00:00Z",
            "all_day": False,
            **{k: v for k, v in more.items() if k != "scope"},
        },
        **({"scope": more["scope"]} if "scope" in more else {}),
    }


async def test_events_from_two_providers_in_one_answer(cal_two):
    body = (await cal_two.client.get(RANGE)).json()
    assert cal_of(body, "acc_g/ops")["state"] == "ok"
    assert cal_of(body, "acc_m/cal1")["state"] == "ok"
    assert cal_of(body, "acc_g/ops")["updated_at"] == "2026-12-02T10:00:00Z"
    keys = [e["key"] for e in body["events"]]
    assert keys == ["acc_g/ops/standup_20261202T093000Z", "acc_m/cal1/m1"]


async def test_slow_provider_does_not_hold_the_others(cal_two):
    cal_two.graph.delay = 20
    started = time.monotonic()
    body = (await cal_two.client.get(RANGE)).json()
    assert time.monotonic() - started < 17
    assert cal_of(body, "acc_g/ops")["state"] == "ok"
    assert titles(body, "acc_g/ops") == ["Standup"]
    assert [c["state"] for c in body["calendars"] if c["account_id"] == "acc_m"] == ["unreachable"]


async def test_unreachable_keeps_last_good_with_its_time(cal_two):
    first = (await cal_two.client.get(RANGE)).json()
    await cal_two.app.state.events.settled()
    cal_two.graph.down = True
    cal_two.app.state.clock = lambda: NOW + timedelta(seconds=200)
    await cal_two.client.get(RANGE)  # served from memory, a sync starts
    await cal_two.app.state.events.settled()
    again = (await cal_two.client.get(RANGE)).json()
    assert cal_of(again, "acc_m/cal1")["updated_at"] == cal_of(first, "acc_m/cal1")["updated_at"]
    assert cal_of(again, "acc_m/cal1")["message"] == "Could not reach Microsoft 365."
    assert cal_of(again, "acc_m/cal1")["state"] == "unreachable"
    assert titles(again, "acc_m/cal1") == titles(first, "acc_m/cal1") == ["Dentist"]


async def test_a_failing_calendar_is_not_asked_again_at_once(cal_two):
    await cal_two.client.get(RANGE)
    cal_two.graph.down = True
    await settle_then_later(cal_two, 200)
    await cal_two.client.get(RANGE)  # a sync starts and fails
    await cal_two.app.state.events.settled()
    assert (await cal_two.client.get(RANGE)).json()["syncing"] is False
    cal_two.app.state.clock = lambda: NOW + timedelta(seconds=240)
    assert (await cal_two.client.get(RANGE)).json()["syncing"] is True


async def test_expired_sign_in_hides_events(cal_two):
    await cal_two.client.get(RANGE)
    cal_two.hub.accounts[1]["state"] = "sign_in_expired"
    body = (await cal_two.client.get(RANGE)).json()
    assert titles(body, "acc_m/cal1") == []
    assert cal_of(body, "acc_m/cal1")["state"] == "sign_in_expired"
    assert "Sign in again in Settings" in cal_of(body, "acc_m/cal1")["message"]
    assert titles(body, "acc_g/ops") == ["Standup"]


async def test_missing_need_is_said(cal_two):
    cal_two.hub.accounts[1]["missing"] = ["calendar"]
    body = (await cal_two.client.get(RANGE)).json()
    (problem,) = [c for c in body["calendars"] if c["account_id"] == "acc_m"]
    assert problem["state"] == "need_missing"
    assert problem["message"] == "Sign in again in Settings to let Calendar use this account."
    assert not [e for e in body["events"] if e["key"].startswith("acc_m")]


async def test_edit_audits_calendar_name_not_title_or_description(cal_two):
    answer = await cal_two.client.put(
        "/api/calendar/events", json=edit("Secret meeting", description="private words")
    )
    assert answer.status_code == 200
    record = cal_two.hub.audits[-1]
    assert (record["kind"], record["name"], record["details"]) == (
        "event",
        "Ops team",
        {"account": "acc_g", "scope": "this"},
    )
    assert "Secret" not in json.dumps(record) and "private" not in json.dumps(record)
    assert cal_two.hub.finished[-1]["outcome"] == "succeeded"
    assert cal_two.google.events["standup_20261202T093000Z"]["summary"] == "Secret meeting"


async def test_create_and_delete_are_audited(cal_two):
    body = {
        "account_id": "acc_m",
        "calendar_id": "cal1",
        "event": {
            "title": "Review",
            "start": "2026-12-09T10:00:00Z",
            "end": "2026-12-09T11:00:00Z",
            "all_day": False,
            "repeat": "weekly",
        },
    }
    made = (await cal_two.client.post("/api/calendar/events", json=body)).json()
    assert cal_two.hub.audits[-1]["details"] == {"account": "acc_m", "repeat": "weekly"}
    gone = await cal_two.client.post(
        "/api/calendar/events/delete",
        json={"account_id": "acc_m", "calendar_id": "cal1", "event_id": made["id"], "scope": "all"},
    )
    assert gone.status_code == 204
    assert made["id"] not in cal_two.graph.events
    assert cal_two.hub.audits[-1]["action"] == "calendar_event_remove"


async def test_provider_refusal_is_plain_and_audited_failed(cal_two):
    body = edit("x")
    body["event_id"] = "missing"
    answer = await cal_two.client.put("/api/calendar/events", json=body)
    assert answer.status_code == 404
    assert answer.json()["detail"]["code"] == "not_found"
    assert cal_two.hub.finished[-1]["outcome"] == "failed"


async def test_hub_down_leaves_provider_untouched(cal_two):
    cal_two.hub.audit_down = True
    answer = await cal_two.client.put("/api/calendar/events", json=edit("x"))
    assert answer.status_code == 503
    assert answer.json()["detail"]["code"] == "audit_unavailable"
    assert not [c for c in cal_two.google.calls if c[0] == "PATCH"]


async def test_range_over_62_days_refused(cal_two):
    answer = await cal_two.client.get(
        "/api/calendar/events?start=2026-01-01T00:00:00Z&end=2026-04-01T00:00:00Z"
    )
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "range_too_long"


async def test_forget_drops_last_good(cal_two):
    await cal_two.client.get(RANGE)
    await cal_two.app.state.events.settled()
    assert (await cal_two.client.post("/internal/accounts/acc_m/forget")).status_code == 204
    cal_two.graph.down = True
    body = (await cal_two.client.get(RANGE)).json()
    assert not [e for e in body["events"] if e["key"].startswith("acc_m")]


async def test_edit_with_stale_seen_is_a_conflict_and_changes_nothing(cal_two):
    body = edit("Moved")
    body["seen"] = {"start": "2026-12-02T08:00:00Z", "end": "2026-12-02T08:30:00Z"}
    answer = await cal_two.client.put("/api/calendar/events", json=body)
    assert answer.status_code == 409
    assert cal_two.google.events["standup_20261202T093000Z"]["summary"] == "Standup"


async def test_edit_with_current_seen_goes_through(cal_two):
    body = edit("Moved")
    body["seen"] = {"start": "2026-12-02T09:30:00Z", "end": "2026-12-02T10:00:00Z"}
    answer = await cal_two.client.put("/api/calendar/events", json=body)
    assert answer.status_code == 200
    assert cal_two.google.events["standup_20261202T093000Z"]["summary"] == "Moved"


async def test_declined_events_carry_a_status(cal_two):
    cal_two.google.events["standup_20261202T093000Z"]["attendees"] = [
        {"self": True, "responseStatus": "declined"}
    ]
    cal_two.graph.events["m1"]["responseStatus"] = {"response": "declined"}
    body = (await cal_two.client.get(RANGE)).json()
    by_title = {e["title"]: e["status"] for e in body["events"]}
    assert by_title["Standup"] == "declined"
    assert by_title["Dentist"] == "declined"


def listed(fake) -> int:
    return len([c for c in fake.calls if c[0] == "GET" and c[1].endswith("/events")])


async def settle_then_later(cal_two, seconds: int) -> None:
    await cal_two.app.state.events.settled()
    cal_two.app.state.clock = lambda: NOW + timedelta(seconds=seconds)


async def test_second_open_comes_from_memory(cal_two):
    await cal_two.client.get(RANGE)
    await settle_then_later(cal_two, 10)
    asked = listed(cal_two.google)
    body = (await cal_two.client.get(RANGE)).json()
    assert titles(body, "acc_g/ops") == ["Standup"]
    assert listed(cal_two.google) == asked and body["syncing"] is False


async def test_next_page_was_fetched_ahead(cal_two):
    await cal_two.client.get(RANGE)
    await settle_then_later(cal_two, 10)
    asked = listed(cal_two.google)
    later = "/api/calendar/events?start=2027-01-04T00:00:00Z&end=2027-01-11T00:00:00Z"
    assert (await cal_two.client.get(later)).status_code == 200
    assert listed(cal_two.google) == asked


async def test_deleted_in_the_calendar_is_gone_after_the_next_sync(cal_two):
    await cal_two.client.get(RANGE)
    await settle_then_later(cal_two, 200)
    del cal_two.google.events["standup_20261202T093000Z"]
    stale = (await cal_two.client.get(RANGE)).json()
    assert stale["syncing"] is True  # the browser asks again shortly
    await cal_two.app.state.events.settled()
    body = (await cal_two.client.get(RANGE)).json()
    assert titles(body, "acc_g/ops") == []
    assert cal_of(body, "acc_g/ops")["updated_at"] == "2026-12-02T10:03:20Z"


async def test_google_is_not_asked_again_within_two_minutes(cal_two):
    await cal_two.client.get(RANGE)
    await settle_then_later(cal_two, 100)
    asked = listed(cal_two.google)
    body = (await cal_two.client.get(RANGE)).json()
    assert listed(cal_two.google) == asked and body["syncing"] is False


async def test_a_move_made_here_shows_at_once(cal_two):
    await cal_two.client.get(RANGE)
    await settle_then_later(cal_two, 10)
    body = edit("Standup", start="2026-12-02T12:00:00Z", end="2026-12-02T12:30:00Z")
    assert (await cal_two.client.put("/api/calendar/events", json=body)).status_code == 200
    asked = listed(cal_two.google)
    after = (await cal_two.client.get(RANGE)).json()
    (moved,) = [e for e in after["events"] if e["calendar"] == "acc_g/ops"]
    assert (moved["start"], moved["end"]) == ("2026-12-02T12:00:00Z", "2026-12-02T12:30:00Z")
    assert listed(cal_two.google) == asked


async def test_an_answer_read_before_a_change_does_not_undo_it(cal_two):
    service = cal_two.app.state.events
    await cal_two.client.get(RANGE)
    await settle_then_later(cal_two, 200)
    cal_two.google.delay = 1
    asked = listed(cal_two.google)
    await cal_two.client.get(RANGE)  # a sync starts and reads the standup as it was
    while listed(cal_two.google) == asked:
        await asyncio.sleep(0.05)
    service.changed("acc_g", "ops", gone="acc_g/ops/standup_20261202T093000Z")
    await service.settled()
    cal_two.google.delay = 0
    body = (await cal_two.client.get(RANGE)).json()
    assert titles(body, "acc_g/ops") == []


async def test_an_edit_with_the_loaded_etag_goes_through_and_a_stale_one_does_not(cal_two):
    """CA-130: the panel sends the etag it loaded; a change made elsewhere since is refused."""
    cal_two.google.events["standup_20261202T093000Z"]["etag"] = '"v1"'
    listed = (await cal_two.client.get(RANGE)).json()
    (mine,) = [e for e in listed["events"] if e["id"] == "standup_20261202T093000Z"]
    assert mine["etag"] == '"v1"'
    cal_two.google.events["standup_20261202T093000Z"]["etag"] = '"v2"'  # changed elsewhere
    stale = await cal_two.client.put("/api/calendar/events", json={**edit("Mine"), "etag": '"v1"'})
    detail = stale.json()["detail"]
    assert stale.status_code == 409 and detail["code"] == "event_changed"
    assert detail["message"] == "This event was changed somewhere else. Reload it and try again."
    assert cal_two.google.events["standup_20261202T093000Z"]["summary"] == "Standup"
    fresh = await cal_two.client.put("/api/calendar/events", json={**edit("Mine"), "etag": '"v2"'})
    assert fresh.status_code == 200
    assert cal_two.google.events["standup_20261202T093000Z"]["summary"] == "Mine"


async def test_one_slow_or_broken_calendar_costs_the_others_nothing(cal_two, monkeypatch):
    """CA-131 and CA-132: the answers that came back are kept; only the bad calendars fail."""
    from omnikrux.calendar import events as service
    from omnikrux.calendar.providers.google import GoogleCalendar

    monkeypatch.setattr(service, "PROVIDER_SECONDS", 1)
    cal_two.google.calendars = [
        {"id": "ops", "summary": "Ops team", "accessRole": "owner"},
        {"id": "slow", "summary": "Slow", "accessRole": "owner"},
        {"id": "odd", "summary": "Odd", "accessRole": "owner"},
    ]
    original = GoogleCalendar.events

    async def events(self, calendar_id, start, end):
        if calendar_id == "slow":
            await asyncio.sleep(30)
        if calendar_id == "odd":
            raise KeyError("start")
        return await original(self, calendar_id, start, end)

    monkeypatch.setattr(GoogleCalendar, "events", events)
    body = (await cal_two.client.get(RANGE)).json()
    states = {c["key"]: c["state"] for c in body["calendars"] if c["account_id"] == "acc_g"}
    assert states == {"acc_g/ops": "ok", "acc_g/slow": "unreachable", "acc_g/odd": "unreachable"}
    assert titles(body, "acc_g/ops") == ["Standup"]
    assert titles(body, "acc_m/cal1") == ["Dentist"]  # the other account is not touched


async def test_many_calendars_do_not_evict_each_other(cal_two):
    """CA-269: with 120 calendars every month stays kept, so a settled view starts no sync."""
    cal_two.google.page_size = 250
    cal_two.google.calendars = [
        {"id": f"c{n}", "summary": f"Calendar {n}", "accessRole": "owner"} for n in range(120)
    ]
    await cal_two.client.get(RANGE)
    await cal_two.app.state.events.settled()
    calls = len(cal_two.google.calls)
    body = (await cal_two.client.get(RANGE)).json()
    await cal_two.app.state.events.settled()
    assert body["syncing"] is False and len(cal_two.google.calls) == calls


async def test_a_create_that_may_have_reached_the_calendar_is_sent_again_with_the_same_id(
    cal_two, monkeypatch
):
    """CA-267: the first attempt fails after the provider stored it; the retry reuses its id."""
    from omnikrux.calendar.providers import ProviderError
    from omnikrux.calendar.providers.google import GoogleCalendar

    original, seen = GoogleCalendar.create, []

    async def create(self, calendar_id, data):
        seen.append(data.uid)
        if len(seen) == 1:
            await original(self, calendar_id, data)  # stored, but the answer is lost
            raise ProviderError("unreachable", "Could not reach Google Calendar.")
        return await original(self, calendar_id, data)

    monkeypatch.setattr(GoogleCalendar, "create", create)
    body = {
        "account_id": "acc_g",
        "calendar_id": "ops",
        "event": {
            "title": "Review",
            "start": "2026-12-04T09:00:00Z",
            "end": "2026-12-04T10:00:00Z",
            "all_day": False,
        },
    }
    assert (await cal_two.client.post("/api/calendar/events", json=body)).status_code == 502
    assert (await cal_two.client.post("/api/calendar/events", json=body)).status_code == 200
    assert seen[0] == seen[1] and len(seen[0]) == 32
    other = {**body, "event": {**body["event"], "title": "Another"}}  # a different event: new id
    await cal_two.client.post("/api/calendar/events", json=other)
    assert seen[2] != seen[0]


async def test_a_repeating_event_without_a_zone_uses_the_saved_one(cal_two):
    """CA-8: the browser's zone (saved by the app) is the one a new series repeats in."""
    assert (
        await cal_two.client.put("/api/calendar/zone", json={"zone": "Europe/Berlin"})
    ).is_success
    body = {
        "account_id": "acc_g",
        "calendar_id": "ops",
        "event": {
            "title": "Daily",
            "start": "2026-07-06T07:00:00Z",
            "end": "2026-07-06T08:00:00Z",
            "all_day": False,
            "repeat": "daily",
        },
    }
    assert (await cal_two.client.post("/api/calendar/events", json=body)).status_code == 200
    sent = [c for c in cal_two.google.calls if c[0] == "POST"][-1][3]
    assert sent["start"]["timeZone"] == "Europe/Berlin"


async def test_an_account_with_no_calendars_yet_is_asked_again(cal_two):
    cal_two.google.calendars = []
    body = (await cal_two.client.get(RANGE)).json()
    assert [c for c in body["calendars"] if c["account_id"] == "acc_g"] == []
    cal_two.google.calendars = [{"id": "ops", "summary": "Ops team", "accessRole": "owner"}]
    await settle_then_later(cal_two, 200)
    assert (await cal_two.client.get(RANGE)).json()["syncing"] is True
    await cal_two.app.state.events.settled()
    body = (await cal_two.client.get(RANGE)).json()
    assert cal_of(body, "acc_g/ops")["state"] == "ok"


async def test_events_name_the_accounts_they_could_not_read(cal_two):
    assert (await cal_two.client.get(RANGE)).json()["partial"] == []
    cal_two.hub.accounts[1]["state"] = "sign_in_expired"
    partial = (await cal_two.client.get(RANGE)).json()["partial"]
    assert [p["name"] for p in partial] == ["acc_m@example.com"]
    assert "Sign in again" in partial[0]["why"]
