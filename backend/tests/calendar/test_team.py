"""The built-in Team calendar: no account connected, events kept in Calendar's own database."""

import asyncio
from contextlib import AsyncExitStack

from sqlalchemy import create_engine, text

from omnikrux.calendar.app import held_accounts
from omnikrux.db import CALENDAR_CHAIN, upgrade_chain
from tests.calendar.conftest import start_cal
from tests.signin import as_person

API = "/api/calendar"
RANGE = f"{API}/events?start=2026-11-30T00:00:00Z&end=2026-12-28T00:00:00Z"
TEAM = {"account_id": "team", "calendar_id": "team"}


def meeting(title="Plan", start="2026-12-03T10:00:00Z", end="2026-12-03T11:00:00Z", **more):
    return {"title": title, "start": start, "end": end, "all_day": False, **more}


async def make(cal, event: dict) -> dict:
    answer = await cal.client.post(f"{API}/events", json=TEAM | {"event": event})
    assert answer.status_code == 200, answer.text
    return answer.json()


async def shown(cal) -> list[dict]:
    await cal.app.state.events.settled()
    cal.app.state.events.forget("team")  # read the stored files again, not what is kept
    return (await cal.client.get(RANGE)).json()["events"]


async def test_make_move_find_and_delete_without_any_account(cal):
    body = (await cal.client.get(RANGE)).json()
    assert [(c["key"], c["name"], c["writable"], c["invites"]) for c in body["calendars"]] == [
        ("team/team", "Team calendar", True, False)
    ]
    made = await make(cal, meeting())
    assert cal.hub.audits[-1]["action"] == "calendar_event_add"
    moved = await cal.client.put(
        f"{API}/events",
        json=TEAM
        | {
            "event_id": made["id"],
            "etag": made["etag"],
            "event": meeting(start="2026-12-04T10:00:00Z", end="2026-12-04T11:00:00Z"),
        },
    )
    assert moved.status_code == 200, moved.text
    [event] = await shown(cal)
    assert (event["key"], event["start"]) == (made["key"], "2026-12-04T10:00:00Z")
    stale = await cal.client.post(
        f"{API}/events/delete", json=TEAM | {"event_id": made["id"], "etag": made["etag"]}
    )
    assert stale.json()["detail"]["code"] == "event_changed"
    found = await cal.client.get("/internal/hub/search?q=plan")
    assert [f["title"] for f in found.json()["items"]] == ["Plan"]
    agenda = await cal.client.get(
        "/internal/hub/agenda?start=2026-12-04T00:00:00Z&end=2026-12-05T00:00:00Z"
    )
    assert [(i["title"], i["shared"]) for i in agenda.json()["items"]] == [("Plan", True)]
    gone = await cal.client.post(f"{API}/events/delete", json=TEAM | {"event_id": made["id"]})
    assert gone.status_code == 204
    assert await shown(cal) == []


async def test_a_series_changes_one_the_rest_or_all(cal):
    await make(cal, meeting("Sync", repeat="weekly", count=4, zone="Europe/Berlin"))
    starts = [e["start"] for e in await shown(cal)]
    assert starts == [f"2026-12-{d}T10:00:00Z" for d in ("03", "10", "17", "24")]

    async def change(index: int, scope: str, title: str):
        event = (await shown(cal))[index]
        answer = await cal.client.put(
            f"{API}/events",
            json=TEAM
            | {
                "event_id": event["id"],
                "scope": scope,
                "event": meeting(title, event["start"], event["end"]),
            },
        )
        assert answer.status_code == 200, answer.text

    await change(1, "this", "Once")
    assert [e["title"] for e in await shown(cal)] == ["Sync", "Once", "Sync", "Sync"]
    await change(2, "following", "Later")
    assert [e["title"] for e in await shown(cal)] == ["Sync", "Once", "Later", "Later"]
    first = (await shown(cal))[0]
    one = await cal.client.get(f"{API}/events/one", params=TEAM | {"event_id": first["id"]})
    assert one.json()["repeat"] == "weekly"

    async def remove(index: int, scope: str):
        event = (await shown(cal))[index]
        body = TEAM | {"event_id": event["id"], "scope": scope}
        assert (await cal.client.post(f"{API}/events/delete", json=body)).status_code == 204

    await remove(1, "this")
    assert [e["title"] for e in await shown(cal)] == ["Sync", "Later", "Later"]
    await remove(2, "following")
    assert [e["title"] for e in await shown(cal)] == ["Sync", "Later"]
    await remove(0, "all")
    assert [e["title"] for e in await shown(cal)] == ["Later"]


async def test_two_saves_at_once_keep_both(cal):
    await make(cal, meeting("Sync", repeat="weekly", count=3, zone="Europe/Berlin"))
    events = await shown(cal)

    def change(event: dict, title: str):
        new = meeting(title, start=event["start"], end=event["end"])
        body = TEAM | {"event_id": event["id"], "scope": "this", "event": new}
        return cal.client.put(f"{API}/events", json=body)

    answers = await asyncio.gather(change(events[0], "First"), change(events[1], "Second"))
    assert [a.status_code for a in answers] == [200, 200], [a.text for a in answers]
    assert [e["title"] for e in await shown(cal)] == ["First", "Second", "Sync"]


async def test_all_day_guests_and_rights(cal):
    await make(cal, meeting("Offsite", "2026-12-07", "2026-12-09", all_day=True))
    [event] = await shown(cal)
    assert (event["start"], event["end"], event["all_day"]) == ("2026-12-07", "2026-12-09", True)
    asked = await cal.client.post(
        f"{API}/events", json=TEAM | {"event": meeting(guests=["ana@example.com"])}
    )
    assert asked.status_code >= 400
    viewer = as_person("calendar", role="viewer")
    refused = await cal.client.post(
        f"{API}/events", json=TEAM | {"event": meeting()}, headers=viewer
    )
    assert refused.status_code == 403
    seen = (await cal.client.get(RANGE, headers=viewer)).json()
    assert [e["title"] for e in seen["events"]] == ["Offsite"]


async def test_reminders_stay_when_the_hub_lists_no_such_account(tmp_path):
    async with AsyncExitStack() as stack:
        cal = await start_cal(stack, tmp_path)
        made = await make(cal, meeting())
        saved = await cal.client.put(
            f"{API}/reminders",
            json={"target_kind": "event", "target_key": made["key"], "when": "hour_before"},
        )
        assert saved.status_code == 200, saved.text
        assert await held_accounts(cal.app.state) == set()


def test_migration_keeps_old_rows(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, CALENDAR_CHAIN, "c0007")
        conn.execute(text("INSERT INTO calendar_settings (key, value) VALUES ('pto_days', '21')"))
        upgrade_chain(conn, CALENDAR_CHAIN)
        kept = conn.execute(text("SELECT value FROM calendar_settings")).all()
        events = conn.execute(text("SELECT id, ics FROM calendar_team_events")).all()
    assert ([r[0] for r in kept], events) == (["21"], [])
