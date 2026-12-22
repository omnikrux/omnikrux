from datetime import UTC, date, datetime, timedelta

from omnikrux.calendar.checklists import latest_due, next_due, task_title
from tests.calendar.conftest import NOW

MONTHLY = {"every": "month", "day": 1, "due_after_days": 8}


def test_weekly_monday():
    s = {"every": "week", "day": 0, "due_after_days": 2}
    assert latest_due(s, date(2026, 12, 2)) == date(2026, 11, 30)
    assert next_due(s, date(2026, 12, 2)) == date(2026, 12, 7)
    assert latest_due(s, date(2026, 12, 7)) == date(2026, 12, 7)


def test_monthly_day_1_and_clamped_day_31():
    assert latest_due(MONTHLY, date(2026, 12, 2)) == date(2026, 12, 1)
    assert next_due(MONTHLY, date(2026, 12, 2)) == date(2027, 1, 1)
    s = {"every": "month", "day": 31, "due_after_days": 0}
    assert latest_due(s, date(2027, 2, 28)) == date(2027, 2, 28)
    assert latest_due(s, date(2027, 2, 27)) == date(2027, 1, 31)
    assert next_due(s, date(2027, 1, 31)) == date(2027, 2, 28)


def test_quarterly():
    s = {"every": "quarter", "day": 1, "due_after_days": 0}
    assert latest_due(s, date(2026, 12, 2)) == date(2026, 10, 1)
    assert next_due(s, date(2026, 12, 2)) == date(2027, 1, 1)


def test_daily():
    s = {"every": "day", "day": 0, "due_after_days": 0}
    assert latest_due(s, date(2026, 12, 2)) == date(2026, 12, 2)
    assert next_due(s, date(2026, 12, 2)) == date(2026, 12, 3)


def custom(unit, n=1, weekdays=None, start=date(2026, 12, 1)):
    return {
        "every": "custom",
        "every_unit": unit,
        "every_n": n,
        "weekdays": weekdays,
        "start_on": start,
        "day": 0,
        "due_after_days": 0,
    }


def test_custom_every_n_days_weeks_months():
    s = custom("day", 3)
    assert latest_due(s, date(2026, 12, 8)) == date(2026, 12, 7)
    assert next_due(s, date(2026, 12, 8)) == date(2026, 12, 10)
    s = custom("week", 2)
    assert latest_due(s, date(2026, 12, 20)) == date(2026, 12, 15)
    assert next_due(s, date(2026, 12, 20)) == date(2026, 12, 29)
    s = custom("month", 2, start=date(2026, 1, 31))
    assert latest_due(s, date(2026, 3, 30)) == date(2026, 1, 31)
    assert latest_due(s, date(2026, 3, 31)) == date(2026, 3, 31)
    assert next_due(s, date(2026, 3, 31)) == date(2026, 5, 31)


def test_custom_weekdays():
    s = custom("weekdays", weekdays=[0, 3])  # Monday and Thursday
    assert latest_due(s, date(2026, 12, 2)) == date(2026, 11, 30)
    assert next_due(s, date(2026, 12, 2)) == date(2026, 12, 3)
    assert next_due(s, date(2026, 12, 3)) == date(2026, 12, 7)
    assert latest_due(s, date(2026, 12, 7)) == date(2026, 12, 7)


def test_titles():
    assert (
        task_title("Monthly patching", "month", date(2026, 12, 1)) == "Monthly patching: December"
    )
    assert (
        task_title("Weekly backup restore check", "week", date(2026, 12, 7))
        == "Weekly backup restore check: week of Mon 7 Dec"
    )
    assert (
        task_title("Quarterly access review", "quarter", date(2027, 1, 1))
        == "Quarterly access review: Q1"
    )


async def add(cal, **more) -> dict:
    body = {
        "title": "Monthly patching",
        "label": "patching",
        "steps": [{"text": "Snapshot", "done": True}, {"text": "Patch"}],
        "schedule": MONTHLY,
        **more,
    }
    answer = await cal.client.post("/api/calendar/checklists", json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def tick(cal, at: datetime = NOW):
    cal.app.state.clock = lambda: at
    await cal.app.state.scheduler.tick()


async def tasks(cal) -> list[dict]:
    return (await cal.client.get("/api/calendar/tasks")).json()["tasks"]


async def start_before(cal, days=40):
    """The checklist exists from `days` ago, so its latest occurrence is not before start_on."""
    cal.app.state.clock = lambda: NOW - timedelta(days=days)
    made = await add(cal)
    cal.app.state.clock = lambda: NOW
    return made


async def test_due_checklist_creates_one_task_with_steps_and_reminder(cal):
    await start_before(cal)
    await tick(cal)
    (task,) = await tasks(cal)
    assert task["title"] == "Monthly patching: December"
    assert task["due_date"] == "2026-12-09" and task["label"] == "patching"
    assert task["steps"] == [{"text": "Snapshot", "done": False}, {"text": "Patch", "done": False}]
    assert task["reminder"]["when"] == "day_before" and task["reminder"]["time"] == "09:00"
    assert task["reminder"]["fire_at"] == "2026-12-08T09:00:00Z"
    audit = next(a for a in cal.hub.audits if a["action"] == "calendar_task_add")
    assert audit["actor"] == "scheduler" and "Snapshot" not in str(audit)


async def test_restart_makes_no_second_task(cal):
    await start_before(cal)
    await tick(cal)
    await cal.app.state.scheduler.recover()
    await tick(cal, NOW + timedelta(minutes=1))
    assert [t["title"] for t in await tasks(cal)].count("Monthly patching: December") == 1


async def test_down_for_three_weeks_makes_only_the_latest(cal):
    cal.app.state.clock = lambda: NOW - timedelta(days=30)
    await add(cal, schedule={"every": "week", "day": 0, "due_after_days": 0})
    await tick(cal, NOW + timedelta(days=21))
    (task,) = await tasks(cal)
    assert task["title"] == "Monthly patching: week of Mon 21 Dec"


async def test_freeze_skips_unless_allowed(cal):
    freeze = {
        "kind": "code_freeze",
        "title": "Holiday",
        "start_date": "2026-11-28",
        "end_date": "2026-12-03",
    }
    await cal.client.post("/api/calendar/windows", json=freeze)
    await start_before(cal)
    await tick(cal)
    assert await tasks(cal) == []
    listed = (await cal.client.get("/api/calendar/checklists")).json()
    assert listed[0]["last"]["state"] == "skipped"
    await cal.client.put(
        f"/api/calendar/checklists/{listed[0]['id']}",
        json={
            **{k: listed[0][k] for k in ("title", "label", "steps", "schedule")},
            "during_freeze": True,
        },
    )
    await tick(cal, NOW + timedelta(minutes=1))
    assert await tasks(cal) == []  # the skipped occurrence stays skipped


async def test_freeze_allowed_creates_it(cal):
    freeze = {
        "kind": "code_freeze",
        "title": "Holiday",
        "start_date": "2026-11-28",
        "end_date": "2026-12-03",
    }
    await cal.client.post("/api/calendar/windows", json=freeze)
    await start_before(cal)
    cal.app.state.clock = lambda: NOW - timedelta(days=40)
    await add(cal, title="Allowed", during_freeze=True)
    await tick(cal)
    assert [t["title"] for t in await tasks(cal)] == ["Allowed: December"]


async def test_audit_down_creates_nothing_then_retries(cal):
    await start_before(cal)
    cal.hub.audit_down = True
    await tick(cal)
    assert await tasks(cal) == []
    cal.hub.audit_down = False
    await tick(cal, NOW + timedelta(minutes=1))
    assert len(await tasks(cal)) == 1


async def test_not_before_start_on(cal):
    await add(cal)  # created 2026-12-02: its December occurrence already passed
    await tick(cal)
    assert await tasks(cal) == []
    await tick(cal, datetime(2027, 1, 1, 10, tzinfo=UTC))
    assert [t["title"] for t in await tasks(cal)] == ["Monthly patching: January"]


async def test_delete_keeps_the_tasks_already_made(cal):
    made = await start_before(cal)
    await tick(cal)
    assert (await cal.client.delete(f"/api/calendar/checklists/{made['id']}")).status_code == 204
    assert len(await tasks(cal)) == 1


async def test_custom_schedule_is_checked_and_saved(cal):
    body = {
        "title": "Rounds",
        "steps": [{"text": "Walk the racks"}],
        "schedule": {"every": "custom", "every_unit": "weekdays"},
    }
    bad = await cal.client.post("/api/calendar/checklists", json=body)
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "bad_cycle"
    body["schedule"]["weekdays"] = [4, 0]
    made = (await cal.client.post("/api/calendar/checklists", json=body)).json()
    assert made["schedule"]["weekdays"] == [0, 4] and made["next"] == "2026-12-04"
    daily = await cal.client.post(
        "/api/calendar/checklists", json={**body, "schedule": {"every": "day"}}
    )
    assert daily.status_code == 200 and daily.json()["next"] == "2026-12-03"


async def test_a_checklist_needs_at_least_one_step(cal):
    body = {"title": "Rounds", "steps": [], "schedule": {"every": "day"}}
    bad = await cal.client.post("/api/calendar/checklists", json=body)
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "no_steps"
    made = (
        await cal.client.post(
            "/api/calendar/checklists", json={**body, "steps": [{"text": "Walk the racks"}]}
        )
    ).json()
    cleared = await cal.client.put(f"/api/calendar/checklists/{made['id']}", json=body)
    assert cleared.status_code == 422 and cleared.json()["detail"]["code"] == "no_steps"


async def test_checklist_audit_holds_the_title_and_never_the_steps(cal):
    body = {"title": "Rounds", "steps": [{"text": "SECRET step"}], "schedule": {"every": "day"}}
    assert (await cal.client.post("/api/calendar/checklists", json=body)).status_code == 200
    mine = [a for a in cal.hub.audits if a["action"] == "calendar_checklist_add"]
    assert mine and mine[0]["name"] == "Rounds" and all("SECRET" not in str(a) for a in mine)
