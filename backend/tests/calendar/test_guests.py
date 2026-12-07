"""Guests and answers: what each provider is sent, who may change what, and what is recorded."""

# ruff: noqa: F811, FLY002 (imported fixtures; calendar text reads best a line each)
import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import icalendar
import pytest
from pydantic import ValidationError

from omnikrux.calendar.providers import NO_INVITES, EventIn, ProviderError, caldav
from tests.calendar.test_caldav import dav  # noqa: F401 (fixture)
from tests.calendar.test_events import cal_two  # noqa: F401 (fixture)

START = datetime(2026, 12, 9, 10, tzinfo=UTC)


def event(**more) -> dict:
    return {
        "title": "Release planning",
        "start": "2026-12-09T10:00:00Z",
        "end": "2026-12-09T11:00:00Z",
        "all_day": False,
        **more,
    }


def where(account: str, calendar: str, **more) -> dict:
    return {"account_id": account, "calendar_id": calendar, **more}


def invitation(eid: str) -> dict:
    return {
        "id": eid,
        "summary": "Incident review",
        "start": {"dateTime": "2026-12-09T15:00:00Z"},
        "end": {"dateTime": "2026-12-09T16:00:00Z"},
        "organizer": {"email": "mara@example.com"},
        "attendees": [
            {"email": "mara@example.com", "organizer": True, "responseStatus": "accepted"},
            {"email": "ana@example.com", "self": True, "responseStatus": "needsAction"},
        ],
    }


def test_guest_addresses_are_checked_and_deduplicated():
    data = EventIn(**event(guests=[" Dev@Example.com", "dev@example.com"]))
    assert data.guests == ["dev@example.com"]
    for bad in ("not an address", "a@b", "a@example.com,b@example.com", "x@y.com>\r\nZ:1"):
        with pytest.raises(ValidationError):
            EventIn(**event(guests=[bad]))


async def test_google_gets_both_guests_with_sending_on(cal_two):
    guests = ["dev@example.com", "ioana@example.com"]
    got = await cal_two.client.post(
        "/api/calendar/events", json=where("acc_g", "ops", event=event(guests=guests))
    )
    assert got.status_code == 200
    method, _, query, body = cal_two.google.calls[-1]
    assert method == "POST" and query["sendUpdates"] == "all"
    assert [a["email"] for a in body["attendees"]] == guests
    assert [(g["address"], g["answer"]) for g in got.json()["guests"]] == [
        ("dev@example.com", None),
        ("ioana@example.com", None),
    ]
    # the record says how many, never who or what
    recorded = str(cal_two.hub.audits)
    assert "'guests': 2" in recorded
    assert "dev@example.com" not in recorded and "Release planning" not in recorded

    seen = await cal_two.client.get(
        "/api/calendar/events?start=2026-12-07T00:00:00Z&end=2026-12-14T00:00:00Z"
    )
    assert seen.status_code == 200
    found = await cal_two.client.post("/api/calendar/guests/suggest", json={"query": "io"})
    assert found.json() == {"guests": [{"address": "ioana@example.com", "events": 1}]}


async def test_decline_then_accept_reaches_google_in_order(cal_two):
    cal_two.google.events["inv1"] = invitation("inv1")
    for answer in ("declined", "accepted"):
        got = await cal_two.client.post(
            "/api/calendar/events/answer",
            json=where("acc_g", "ops", event_id="inv1", answer=answer),
        )
        assert got.status_code == 200 and got.json()["my_answer"] == answer
    patches = [c for c in cal_two.google.calls if c[0] == "PATCH"]
    assert [c[3]["attendees"][1]["responseStatus"] for c in patches] == ["declined", "accepted"]
    assert all(c[2]["sendUpdates"] == "all" for c in patches)


async def test_a_guest_cannot_change_time_or_guest_list(cal_two):
    cal_two.google.events["inv1"] = invitation("inv1")
    for change in (
        {"start": "2026-12-09T12:00:00Z", "end": "2026-12-09T13:00:00Z"},
        {"guests": []},
    ):
        got = await cal_two.client.put(
            "/api/calendar/events",
            json=where("acc_g", "ops", event_id="inv1", event=event(**change)),
        )
        assert got.status_code == 403
        assert got.json()["detail"]["message"].startswith("Only the organizer")
    assert not [c for c in cal_two.google.calls if c[0] == "PATCH"]


async def test_microsoft_answers_through_its_own_calls(cal_two):
    cal_two.graph.events["m2"] = {
        "id": "m2",
        "subject": "Vendor call",
        "start": {"dateTime": "2026-12-09T08:00:00", "timeZone": "UTC"},
        "end": {"dateTime": "2026-12-09T09:00:00", "timeZone": "UTC"},
        "isOrganizer": False,
        "organizer": {"emailAddress": {"address": "mara@example.com", "name": "Mara"}},
        "attendees": [{"emailAddress": {"address": "acc_m@example.com"}, "type": "required"}],
        "responseStatus": {"response": "notResponded"},
    }
    got = await cal_two.client.post(
        "/api/calendar/events/answer",
        json=where("acc_m", "cal1", event_id="m2", answer="maybe"),
    )
    assert got.status_code == 200 and got.json()["my_answer"] == "maybe"
    sent = [c for c in cal_two.graph.calls if c[0] == "POST"]
    assert sent[-1][1] == "/me/events/m2/tentativelyAccept"
    assert sent[-1][3] == {"sendResponse": True}


async def test_a_server_without_scheduling_takes_no_guests(dav):
    found = await dav.provider.calendars()
    assert [c.invites for c in found] == [False]
    assert "does not send invites" in NO_INVITES


async def test_caldav_with_scheduling_saves_attendees(dav, monkeypatch):
    monkeypatch.setattr(caldav, "_schedules", lambda client, principal: True)
    assert [c.invites for c in await dav.provider.calendars()] == [True]
    data = EventIn(**event(guests=["dev@example.com", "ioana@example.com"]))
    made = await dav.provider.create(dav.ops, data)
    assert [(g.address, g.organizer) for g in made.guests] == [
        ("ana@example.com", True),
        ("dev@example.com", False),
        ("ioana@example.com", False),
    ]
    assert not made.invited
    text = await stored(made.id)
    assert "ORGANIZER:mailto:ana@example.com" in text
    assert text.count("ATTENDEE;") == 2 and "PARTSTAT=NEEDS-ACTION" in text

    changed = EventIn(**event(guests=["dev@example.com"]))
    after = await dav.provider.update(dav.ops, made.id, changed, "this")
    assert [g.address for g in after.guests] == ["ana@example.com", "dev@example.com"]
    assert "SEQUENCE:1" in await stored(made.id)


async def test_caldav_answer_for_one_event_of_a_series(dav):
    ics = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//test//EN",
            "BEGIN:VEVENT",
            "UID:invited-series",
            "DTSTAMP:20261201T000000Z",
            "DTSTART:20261209T100000Z",
            "DTEND:20261209T110000Z",
            "RRULE:FREQ=WEEKLY;COUNT=3",
            "SUMMARY:Weekly review",
            "ORGANIZER:mailto:mara@example.com",
            "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:ana@example.com",
            "END:VEVENT",
            "END:VCALENDAR",
            "",
        ]
    )
    await dav.provider.put_invite(dav.ops, "invited-series", ics)
    window = (START, START + timedelta(days=15))
    first = [e for e in await dav.provider.events(dav.ops, *window) if e.title == "Weekly review"]
    assert {(e.invited, e.my_answer) for e in first} == {(True, "none")}

    got = await dav.provider.answer(dav.ops, first[1].id, "declined", "this")
    assert got.my_answer == "declined" and got.start == first[1].start
    after = [e for e in await dav.provider.events(dav.ops, *window) if e.title == "Weekly review"]
    assert [e.my_answer for e in after][:2] == ["none", "declined"]

    # guests are never copied into a split series
    with pytest.raises(ProviderError) as refusal:
        data = EventIn(**event(start="2026-12-16T10:00:00Z", end="2026-12-16T11:00:00Z"))
        await dav.provider.update(dav.ops, first[1].id, data, "following")
    assert refusal.value.code == "rejected"


def test_replacing_guests_keeps_the_lines_the_panel_never_shows():
    comp = icalendar.Event()
    comp.add("ORGANIZER", icalendar.vCalAddress("mailto:ana@example.com"))
    for who in ("mailto:ana@example.com", "urn:uuid:room", "mailto:old@example.com"):
        comp.add("ATTENDEE", icalendar.vCalAddress(who), encode=False)
    caldav._set_guests(comp, ["new@example.com"], {"ana@example.com"}, "ana@example.com")
    assert [str(w) for w in comp["ATTENDEE"]] == [
        "urn:uuid:room",
        "mailto:ana@example.com",
        "mailto:new@example.com",
    ]
    path = icalendar.vCalAddress("/principals/mara/")
    path.params["EMAIL"] = "Mara@example.com"
    assert caldav._address(path) == "mara@example.com"


async def test_a_guest_cannot_cut_a_series(cal_two):
    cal_two.google.events["inv1"] = invitation("inv1")
    got = await cal_two.client.post(
        "/api/calendar/events/delete",
        json=where("acc_g", "ops", event_id="inv1", scope="following"),
    )
    assert got.status_code == 403
    assert not [c for c in cal_two.google.calls if c[0] in ("PATCH", "DELETE")]


async def stored(event_id: str) -> str:
    def work():
        return httpx.get(event_id.partition("|")[0], auth=("ana", "x")).text.replace("\r\n ", "")

    return await asyncio.to_thread(work)
