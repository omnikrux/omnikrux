"""C19: renewals and key dates, the task they make for their owner, and what finishing it does.
Now is Wednesday 2 December 2026. Ana owns, Vic only looks."""

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select, text

from omnikrux.calendar import key_dates
from omnikrux.calendar.models import KeyDateRun, Reminder
from omnikrux.db import CALENDAR_CHAIN, upgrade_chain
from omnikrux.security.identity import HEADER
from tests.signin import as_person

API = "/api/calendar"


def who(name, role="operator"):
    return as_person("calendar", role, f"u-{name}")


@pytest.fixture
def team(cal):
    for name in ("Ana", "Vic"):
        cal.hub.join(name)
    return cal


def body(**over):
    # 60 days notice on a date 67 days away: the last day to act is in a week, so the task is due
    return {
        "name": "Accounting software",
        "date": "2027-02-07",
        "repeats": "yearly",
        "notice_days": 60,
        "owner_id": "u-ana",
        "amount": "SECRET-AMOUNT",
        "link": "https://example.test/contract",
        "note": "SECRET-NOTE",
    } | over


async def add(cal, **over):
    got = await cal.client.post(f"{API}/key-dates", json=body(**over))
    assert got.status_code == 200, got.text
    return got.json()


async def tasks(cal):
    return (await cal.client.get(f"{API}/tasks")).json()["tasks"]


async def listed(cal):
    return (await cal.client.get(f"{API}/key-dates")).json()


async def rows(cal, model):
    async with cal.app.state.sessionmaker() as session:
        return list((await session.scalars(select(model))).all())


async def test_the_task_is_made_for_the_owner_once(team):
    made = await add(team)
    assert made["last_day"] == "2026-12-09"
    [task] = await tasks(team)
    assert task["title"] == "Decide: keep or cancel Accounting software, last day 9 December 2026"
    assert task["due_date"] == "2026-12-09"
    assert task["owner"] == {"id": "u-ana", "name": "Ana"}
    assert task["key_date"] == {"id": made["id"], "name": "Accounting software"}
    assert made["task"] == {"id": task["id"]}
    assert task["reminder"]["state"] == "pending"
    state = team.app.state
    assert await key_dates.run_due(state, state.clock()) == 0  # after a restart, or a second worker
    assert len(await tasks(team)) == 1
    assert "SECRET" not in str(team.hub.audits)


async def test_no_task_until_14_days_before_the_last_day(team):
    await add(team, date="2027-03-01")  # last day 31 December
    assert await tasks(team) == []
    state = team.app.state
    assert await key_dates.run_due(state, datetime(2026, 12, 16, 9, tzinfo=UTC)) == 0
    assert await key_dates.run_due(state, datetime(2026, 12, 17, 9, tzinfo=UTC)) == 1


async def test_a_date_already_close_reminds_at_once(team):
    await add(
        team, date="2026-12-03", notice_days=1
    )  # last day today, 09:00 the day before is gone
    [reminder] = await rows(team, Reminder)
    assert reminder.when_kind == "at"
    assert reminder.fire_at == team.app.state.clock().replace(tzinfo=None)


async def test_kept_moves_a_yearly_date_on_one_year(team):
    made = await add(team)
    [task] = await tasks(team)
    got = await team.client.post(
        f"{API}/key-dates/{made['id']}/decide", json={"task_id": task["id"], "answer": "kept"}
    )
    assert got.status_code == 200, got.text
    assert got.json()["date"] == "2028-02-07"
    assert got.json()["state"] == "active"
    assert got.json()["task"] is None  # the next one is a year away
    [task] = await tasks(team)
    assert task["done"] and task["key_date"] is None
    again = await team.client.post(
        f"{API}/key-dates/{made['id']}/decide", json={"task_id": task["id"], "answer": "kept"}
    )
    assert again.status_code == 409


async def test_finishing_the_task_counts_as_kept_and_only_once(team):
    await add(team)
    [task] = await tasks(team)
    for column in ("done", "todo", "done"):
        got = await team.client.post(f"{API}/tasks/{task['id']}/move", json={"column": column})
        assert got.status_code == 200, got.text
    assert (await listed(team))[0]["date"] == "2028-02-07"


async def test_cancelled_stops_the_repeating(team):
    made = await add(team)
    [task] = await tasks(team)
    got = await team.client.post(
        f"{API}/key-dates/{made['id']}/decide", json={"task_id": task["id"], "answer": "cancelled"}
    )
    assert (got.json()["state"], got.json()["date"]) == ("cancelled", "2027-02-07")
    state = team.app.state
    assert await key_dates.run_due(state, state.clock() + timedelta(days=800)) == 0


async def test_a_one_time_date_is_done(team):
    await add(team, repeats="never")
    [task] = await tasks(team)
    await team.client.post(f"{API}/tasks/{task['id']}/move", json={"column": "done"})
    assert (await listed(team))[0]["state"] == "done"


async def test_month_ends_go_to_february_and_back(team):
    made = await add(team, date="2027-01-31", repeats="monthly", notice_days=200)
    seen = []
    for _ in range(3):
        [open_task] = [t for t in await tasks(team) if not t["done"]]
        got = await team.client.post(
            f"{API}/key-dates/{made['id']}/decide",
            json={"task_id": open_task["id"], "answer": "kept"},
        )
        seen.append(got.json()["date"])
        state = team.app.state
        await key_dates.run_due(state, state.clock())
    assert seen == ["2027-02-28", "2027-03-31", "2027-04-30"]


async def test_a_change_moves_the_open_task(team):
    made = await add(team)
    got = await team.client.put(
        f"{API}/key-dates/{made['id']}",
        json=body(name="Books", date="2027-02-10", owner_id="u-vic", version=made["version"]),
    )
    assert got.status_code == 200, got.text
    [task] = await tasks(team)
    assert task["title"].startswith("Decide: keep or cancel Books")
    assert (task["due_date"], task["owner"]["name"]) == ("2026-12-12", "Vic")
    stale = await team.client.put(
        f"{API}/key-dates/{made['id']}", json=body(version=made["version"])
    )
    assert stale.status_code == 409


async def test_deleting(team):
    made = await add(team)
    [task] = await tasks(team)
    refused = await team.client.delete(f"{API}/tasks/{task['id']}")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "key_date_task"
    assert (await team.client.delete(f"{API}/key-dates/{made['id']}")).status_code == 204
    assert await tasks(team) == [] and await listed(team) == []
    assert await rows(team, Reminder) == [] and await rows(team, KeyDateRun) == []


@pytest.mark.parametrize(
    ("over", "code"),
    [
        ({"link": "javascript:alert(1)"}, "bad_link"),
        ({"link": "example.test"}, "bad_link"),
        ({"link": "http://[abc"}, "bad_link"),
        ({"name": "  "}, "blank_name"),
        ({"date": "1999-01-01"}, "bad_date"),
        ({"owner_id": None}, "no_owner"),
        ({"owner_id": "u-nobody"}, "unknown_owner"),
    ],
)
async def test_what_is_refused(team, over, code):
    got = await team.client.post(f"{API}/key-dates", json=body(**over))
    assert got.status_code == 422 and got.json()["detail"]["code"] == code
    assert await listed(team) == []


async def test_a_viewer_reads_and_does_not_change(team):
    await add(team)
    assert (
        await team.client.get(f"{API}/key-dates", headers=who("vic", "viewer"))
    ).status_code == 200
    got = await team.client.post(f"{API}/key-dates", json=body(), headers=who("vic", "viewer"))
    assert got.status_code == 403


async def test_no_audit_no_change(team):
    team.hub.audit_down = True
    got = await team.client.post(f"{API}/key-dates", json=body())
    assert got.status_code == 503
    assert await listed(team) == []


async def test_my_work_holds_only_my_tasks(team):
    await add(team)
    await team.client.post(f"{API}/tasks", json={"title": "Nobody's"})

    async def work(name):
        got = await team.client.get("/internal/hub/work", headers=who(name, "viewer"))
        return got.json()["items"]

    [mine] = await work("ana")
    assert (mine["app"], mine["mine"], mine["state"]) == ("calendar", True, "open")
    assert mine["link"].startswith("#/calendar/task/")
    assert await work("vic") == []


async def test_today_gets_a_key_date_task_once(team):
    await add(team)  # due 9 December, so the agenda of that week would be where it doubles
    url = "/internal/hub/agenda?start=2026-12-07T00:00:00Z&end=2026-12-14T00:00:00Z"
    got = await team.client.get(url, headers=who("ana", "viewer"))
    assert [i for i in got.json()["items"] if i["kind"] == "task"] == []


async def test_two_workers_make_one_task(team, monkeypatch):
    await add(team, date="2027-03-01")  # not due yet
    state = team.app.state
    begin, waiting = key_dates.begin_as, asyncio.Barrier(2)

    async def together(*args):
        record = await begin(*args)
        await waiting.wait()  # both have seen no run yet
        return record

    monkeypatch.setattr(key_dates, "begin_as", together)
    moment = datetime(2026, 12, 17, 9, tzinfo=UTC)
    made = await asyncio.gather(key_dates.run_due(state, moment), key_dates.run_due(state, moment))
    assert sorted(made) == [0, 1]
    assert len(await tasks(team)) == len(await rows(team, Reminder)) == 1


async def test_a_done_date_made_to_repeat_warns_again(team):
    made = await add(team, repeats="never")
    [task] = await tasks(team)
    answer = {"task_id": task["id"], "answer": "kept"}
    await team.client.post(f"{API}/key-dates/{made['id']}/decide", json=answer)
    got = await team.client.put(f"{API}/key-dates/{made['id']}", json=body(repeats="yearly"))
    assert got.status_code == 200, got.text
    assert got.json()["task"] and got.json()["task"]["id"] != task["id"]


@pytest.mark.parametrize("first", ["2026-12-03", "2027-02-07"])  # reminder gone or still ahead
async def test_a_new_last_day_gets_its_reminder(team, first):
    made = await add(team, date=first, notice_days=1 if first < "2027" else 60)
    async with team.app.state.sessionmaker() as session:
        (await session.scalars(select(Reminder))).one().state = "sent"
        await session.commit()
    await team.client.put(
        f"{API}/key-dates/{made['id']}", json=body(date="2026-12-12", notice_days=1)
    )
    [reminder] = await rows(team, Reminder)
    assert reminder.state == "pending"


async def test_a_task_keeps_its_owner_unless_told(team):
    made = await team.client.post(f"{API}/tasks", json={"title": "T", "owner_id": "u-ana"})
    task = made.json()
    assert task["owner"]["name"] == "Ana"
    kept = await team.client.put(f"{API}/tasks/{task['id']}", json={"title": "T2"})
    assert kept.json()["owner"]["name"] == "Ana"
    cleared = await team.client.put(
        f"{API}/tasks/{task['id']}", json={"title": "T2", "owner_id": None}
    )
    assert cleared.json()["owner"] is None


def test_old_tasks_stay_without_an_owner(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, CALENDAR_CHAIN, "c0008")
        conn.execute(
            text(
                "INSERT INTO calendar_tasks (id, title, lane, position, due_date, notes, steps, "
                "created_at, updated_at) VALUES ('t1', 'Old', 'todo', 1, :d, '', '[]', "
                "'2026-11-01 10:00:00', '2026-11-01 10:00:00')"
            ),
            {"d": date(2026, 11, 5)},
        )
        upgrade_chain(conn, CALENDAR_CHAIN)
        kept = conn.execute(text("SELECT title, owner_id, owner FROM calendar_tasks")).all()
    assert [tuple(r) for r in kept] == [("Old", None, None)]


# X231: Monitoring keeps a certificate's end date here

MANAGED = "/internal/managed-dates"


def cert(source_id="chk1", **over):
    return {"source_id": source_id, "name": "Certificate of shop", "date": "2026-12-20",
            "owner_id": "u-ana", "link": "#/monitoring/alerts"} | over  # fmt: skip


async def send(cal, *items, person="Ana", role="operator"):
    if person:
        return await cal.client.post(
            MANAGED, json={"items": list(items)}, headers=who(person, role)
        )
    saved = cal.client.headers.pop(HEADER)  # Monitoring's own call: no person goes along
    try:
        return await cal.client.post(MANAGED, json={"items": list(items)})
    finally:
        cal.client.headers[HEADER] = saved


async def test_a_person_turns_it_on_and_the_date_is_a_key_date_with_an_owner(team):
    got = await send(team, cert())
    assert got.json() == {"saved": ["chk1"]}
    [made] = await listed(team)
    assert (made["name"], made["date"], made["notice_days"], made["repeats"]) == (
        "Certificate of shop", "2026-12-20", 14, "never",
    )  # fmt: skip
    assert made["managed"] is True and made["owner"] == {"id": "u-ana", "name": "Ana"}
    [task] = await tasks(team)  # the last day to act (6 December) is near
    assert task["owner"]["id"] == "u-ana"


async def test_only_an_operator_makes_one_and_monitoring_alone_may(team):
    assert (await send(team, cert(), person="Vic", role="viewer")).status_code == 403
    assert await listed(team) == []
    assert (await send(team, cert(), person=None)).json() == {"saved": ["chk1"]}
    assert len(await listed(team)) == 1


async def test_a_renewed_certificate_moves_the_date_and_closes_the_old_task(team):
    await send(team, cert())
    [old] = await tasks(team)
    got = await send(team, cert(date="2027-03-10", owner_id=None), person=None)
    assert got.json() == {"saved": ["chk1"]}
    [moved] = await listed(team)  # no second key date
    assert moved["date"] == "2027-03-10" and moved["task"] is None
    assert moved["owner"]["id"] == "u-ana"  # no owner sent: it keeps its owner
    [closed] = await tasks(team)
    assert closed["id"] == old["id"] and closed["done"] is True and "Renewed" in closed["notes"]
    assert all(r.settled for r in await rows(team, KeyDateRun))


async def test_an_owner_or_note_a_person_set_is_kept_but_not_the_date(team):
    await send(team, cert())
    [made] = await listed(team)
    edit = body(name="Mine", date="2030-01-01", repeats="yearly", link="https://x.test/a",
                owner_id="u-vic", note="my note", version=made["version"])  # fmt: skip
    got = await team.client.put(f"{API}/key-dates/{made['id']}", json=edit, headers=who("Ana"))
    assert got.status_code == 200, got.text
    kept = got.json()
    assert (kept["name"], kept["date"], kept["repeats"], kept["link"]) == (
        "Certificate of shop", "2026-12-20", "never", "#/monitoring/alerts",
    )  # fmt: skip
    assert kept["owner"]["id"] == "u-vic" and kept["note"] == "my note"
    await send(team, cert(date="2027-03-10", owner_id=None), person=None)
    assert (await listed(team))[0]["owner"]["id"] == "u-vic"


async def test_removing_it_deletes_the_key_date_but_a_finished_task_stays(team):
    await send(team, cert())
    await send(team, cert(date="2027-03-10", owner_id=None), person=None)  # closes the task
    assert (await send(team, {"source_id": "chk1", "date": None}, person=None)).json() == {
        "saved": ["chk1"]
    }
    assert await listed(team) == []
    assert len(await tasks(team)) == 1
    again = await send(team, {"source_id": "chk1", "date": None}, person=None)
    assert again.json() == {"saved": ["chk1"]}  # nothing there is also done


async def test_one_gone_owner_does_not_hold_back_the_other_dates(team):
    got = await send(team, cert("bad", owner_id="u-nobody"), cert("good"), person=None)
    assert got.json() == {"saved": ["good"]}
    assert [k["name"] for k in await listed(team)] == ["Certificate of shop"]


async def test_a_date_a_person_deleted_stays_gone_until_the_owner_is_sent_again(team):
    await send(team, cert())
    [made] = await listed(team)
    assert (await team.client.delete(f"/api/calendar/key-dates/{made['id']}")).status_code == 204
    got = await send(team, cert(date="2027-12-20", owner_id=None), person=None)
    assert got.json() == {"saved": ["chk1"]} and await listed(team) == []


async def test_monitoring_cannot_touch_a_key_date_a_person_made(team):
    mine = await add(team)
    for item in ({"source_id": mine["id"], "date": None}, cert(mine["id"], date="2030-01-01")):
        await send(team, item, person=None)
    [still] = [k for k in await listed(team) if k["id"] == mine["id"]]
    assert (still["name"], still["date"], still["managed"]) == (mine["name"], mine["date"], False)


async def test_the_audit_names_the_action_and_holds_no_text(team):
    await send(team, cert(name="Certificate of SECRET-SHOP"))
    [sync] = [a for a in team.hub.audits if a.get("action") == "calendar_key_date_sync"]
    assert "SECRET" not in str(sync) and sync["details"] == {"count": 1}


async def test_a_gone_owner_alone_saves_nothing_and_records_nothing(team):
    got = await send(team, cert("bad", owner_id="u-nobody"), person=None)
    assert got.json() == {"saved": []} and await listed(team) == []
    assert not [a for a in team.hub.audits if a.get("action") == "calendar_key_date_sync"]


async def test_a_repeating_date_far_in_the_past_starts_at_its_next_time(team):
    made = await add(team, date="2026-01-15", repeats="monthly", notice_days=0)
    assert made["date"] == "2026-12-15"  # NOW is 2 December 2026
    [task] = await tasks(team)  # one task, for this month, not one for every missed month
    assert "15 December 2026" in task["title"]
