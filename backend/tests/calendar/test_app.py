import time
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from omnikrux.calendar.zones import local_to_utc
from tests.calendar.conftest import table_names


async def test_heartbeat_says_who_and_needs(cal):
    beat = cal.hub.heartbeats[0]
    assert (beat["id"], beat["title"], beat["prefixes"]) == (
        "calendar",
        "Calendar",
        ["/api/calendar"],
    )
    assert beat["needs"] == ["calendar"]
    assert beat["ui_entry"] == "/apps/calendar/entry.js"


async def test_database_has_own_version_table(cal):
    tables = await table_names(cal.app)
    assert "alembic_version_calendar" in tables and "calendar_tasks" in tables
    assert "alembic_version_monitoring" not in tables


async def test_zone_put_is_audited_and_kept(cal):
    assert (
        await cal.client.put("/api/calendar/zone", json={"zone": "Europe/Berlin"})
    ).status_code == 200
    assert (await cal.client.get("/api/calendar/zone")).json() == {"zone": "Europe/Berlin"}
    want = {
        "app": "calendar",
        "action": "calendar_zone_set",
        "kind": "zone",
        "name": "Europe/Berlin",
    }
    assert cal.hub.audits[-1].items() >= want.items()


async def test_zone_can_go_back_to_utc_and_a_browser_report_never_moves_it(cal):
    put = cal.client.put
    assert (
        await put("/api/calendar/zone", json={"zone": "Europe/Berlin", "explicit": True})
    ).status_code == 200
    assert (await put("/api/calendar/zone", json={"zone": "UTC", "explicit": True})).json() == {
        "zone": "UTC"
    }
    assert (await cal.client.get("/api/calendar/zone")).json() == {"zone": "UTC"}
    assert (await cal.client.get("/api/calendar/status")).json()["zone"] == "UTC"
    # a browser only reports its zone: once one is stored, the report is ignored
    assert (await put("/api/calendar/zone", json={"zone": "Asia/Tokyo"})).json() == {"zone": "UTC"}


async def test_bad_zone_refused(cal):
    r = await cal.client.put("/api/calendar/zone", json={"zone": "Mars/Base"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_zone"


async def test_hub_down_means_no_change(cal):
    cal.hub.audit_down = True
    r = await cal.client.put("/api/calendar/zone", json={"zone": "Europe/Berlin"})
    assert r.status_code == 503 and r.json()["detail"]["code"] == "audit_unavailable"
    assert (await cal.client.get("/api/calendar/zone")).json() == {"zone": "UTC"}


async def test_forget_answers_204_fast(cal):
    started = time.monotonic()
    assert (await cal.client.post("/internal/accounts/acc_1/forget")).status_code == 204
    assert time.monotonic() - started < 3


async def test_status_starts_empty(cal):
    body = (await cal.client.get("/api/calendar/status")).json()
    assert body == {"zone": "UTC", "dropped": [], "reminder_problems": []}


def test_local_to_utc_across_dst():
    berlin = ZoneInfo("Europe/Berlin")
    assert local_to_utc(date(2027, 3, 27), "09:00", berlin) == datetime(
        2027, 3, 27, 8, 0, tzinfo=UTC
    )
    assert local_to_utc(date(2027, 3, 28), "09:00", berlin) == datetime(
        2027, 3, 28, 7, 0, tzinfo=UTC
    )


async def test_two_saves_of_a_new_note_both_answer_200(cal):
    import asyncio

    body = {"kind": "day", "key": "2026-12-04", "text": "hello"}
    answers = await asyncio.gather(
        cal.client.put("/api/calendar/notes", json=body),
        cal.client.put("/api/calendar/notes", json=body),
    )
    assert [a.status_code for a in answers] == [200, 200]


async def test_start_forgets_accounts_the_hub_removed_while_away(tmp_path):
    """The hub asks once; an app that was down then catches up from the hub's list (CA-158)."""
    import asyncio
    from contextlib import AsyncExitStack

    from sqlalchemy import select

    from omnikrux.calendar.models import Note
    from tests.calendar.conftest import start_cal

    kept, gone = ({"id": i, "provider": "google", "address": f"{i}@example.com"} for i in "kg")
    async with AsyncExitStack() as stack:
        first = await start_cal(stack, tmp_path, accounts=[kept, gone])
        async with first.app.state.sessionmaker() as session:
            for key in ("k/e1", "g/e2"):
                session.add(Note(id=key, target_kind="event", target_key=key, text="Bring cake"))
            await session.commit()

    async def keys(app) -> set[str]:
        async with app.state.sessionmaker() as session:
            return set((await session.execute(select(Note.target_key))).scalars())

    async with AsyncExitStack() as stack:
        second = await start_cal(stack, tmp_path, accounts=[kept])
        for _ in range(100):
            if await keys(second.app) == {"k/e1"}:
                break
            await asyncio.sleep(0.05)
        assert await keys(second.app) == {"k/e1"}
        status = (await second.client.get("/api/calendar/status")).json()
        assert [d["text"] for d in status["dropped"]] == ["Removed with the account: 1 note"]
