import asyncio
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from omnikrux.calendar.reminders import fire_at
from tests.calendar.test_events import cal_two  # noqa: F401 (fixture)

BERLIN = ZoneInfo("Europe/Berlin")
NOTES = "secret notes about the zone"


def z(*args) -> datetime:
    return datetime(*args, tzinfo=UTC)


def test_fire_at_reads_nine_in_the_users_zone_across_dst():
    assert fire_at("day_before", "09:00", None, date(2027, 3, 29), None, BERLIN) == z(
        2027, 3, 28, 7
    )
    assert fire_at("day_before", "09:00", None, date(2027, 3, 28), None, BERLIN) == z(
        2027, 3, 27, 8
    )
    anchor = z(2026, 12, 3, 10)
    assert fire_at("hour_before", None, None, None, anchor, BERLIN) == z(2026, 12, 3, 9)
    assert fire_at("15_min_before", None, None, None, anchor, BERLIN) == z(2026, 12, 3, 9, 45)
    assert fire_at("at_due", None, None, date(2026, 12, 3), None, BERLIN) == z(2026, 12, 3, 8)
    at = z(2026, 12, 5, 7)
    assert fire_at("at", None, at, None, None, BERLIN) == at


async def task(cal, **more) -> dict:
    body = {"title": "Renew cert", "column": "todo", "notes": NOTES, **more}
    return (await cal.client.post("/api/calendar/tasks", json=body)).json()


async def remind(cal, kind, key, reminder):
    return await cal.client.put(
        "/api/calendar/reminders",
        json={"target_kind": kind, "target_key": key, "reminder": reminder},
    )


async def fire(cal, minutes=0):
    cal.app.state.clock = lambda: z(2026, 12, 3, 9) + timedelta(minutes=minutes)
    await cal.app.state.scheduler.tick()


async def stored(cal, task_id) -> dict:
    tasks = (await cal.client.get("/api/calendar/tasks")).json()["tasks"]
    return next(t for t in tasks if t["id"] == task_id)["reminder"]


async def test_due_reminder_sends_title_only_and_is_marked_sent(cal):
    t = await task(cal, due_date="2026-12-04")
    answer = await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["fire_at"] == "2026-12-03T09:00:00Z"
    await fire(cal)
    (notice,) = cal.hub.notices
    assert set(notice) == {"app", "title", "when", "link", "level", "channels", "bell_only", "late"}
    assert notice["title"] == "Renew cert" and notice["late"] is False
    assert notice["bell_only"] is False  # no channels picked: the default one
    assert notice["link"] == f"/#/calendar/task/{t['id']}"
    assert NOTES not in str(notice)
    assert (await stored(cal, t["id"]))["state"] == "sent"
    await fire(cal, 1)
    assert len(cal.hub.notices) == 1


async def test_a_reminder_with_every_channel_unticked_stays_in_the_bell(cal):
    t = await task(cal, due_date="2026-12-04")
    when = {"when": "day_before", "time": "09:00", "channels": []}
    assert (await remind(cal, "task", t["id"], when)).status_code == 200
    await fire(cal)
    assert cal.hub.notices[0]["bell_only"] is True


async def test_missed_reminder_goes_out_late(cal):
    t = await task(cal, due_date="2026-12-04")
    await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    await fire(cal, 600)
    assert cal.hub.notices[0]["late"] is True
    assert (await stored(cal, t["id"]))["late"] is True


async def test_failed_channel_is_visible(cal):
    t = await task(cal, due_date="2026-12-04")
    await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    cal.hub.notify_results = [
        {"channel_id": "ch_default", "kind": "slack", "ok": False, "message": "Timed out"}
    ]
    await fire(cal)
    r = await stored(cal, t["id"])
    assert r["state"] == "failed" and r["message"] == "slack Ops alerts: Timed out"


async def test_hub_down_keeps_it_pending_for_the_next_tick(cal):
    t = await task(cal, due_date="2026-12-04")
    await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    cal.hub.notify_down = True
    await fire(cal)
    assert (await stored(cal, t["id"]))["state"] == "pending"
    cal.hub.notify_down = False
    await fire(cal, 1)
    assert (await stored(cal, t["id"]))["state"] == "sent"


async def test_sending_at_start_becomes_failed_and_is_not_resent(cal):
    t = await task(cal, due_date="2026-12-04")
    await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    async with cal.app.state.sessionmaker() as session:
        from sqlalchemy import update

        from omnikrux.calendar.models import Reminder

        await session.execute(update(Reminder).values(state="sending"))
        await session.commit()
    await cal.app.state.scheduler.recover()
    await fire(cal)
    r = await stored(cal, t["id"])
    assert r["state"] == "failed" and "may not have gone out" in r["message"]
    assert cal.hub.notices == []


async def test_done_task_cancels_and_due_date_change_follows(cal):
    t = await task(cal, due_date="2026-12-04")
    await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    body = {"title": "Renew cert", "column": "todo", "due_date": "2026-12-06"}
    moved = (await cal.client.put(f"/api/calendar/tasks/{t['id']}", json=body)).json()
    assert moved["reminder"]["fire_at"] == "2026-12-05T09:00:00Z"
    done = await cal.client.post(f"/api/calendar/tasks/{t['id']}/move", json={"column": "done"})
    assert done.json()["reminder"]["state"] == "cancelled"
    await fire(cal)
    assert cal.hub.notices == []


async def test_task_without_due_date_needs_a_time_and_past_is_refused(cal):
    t = await task(cal)
    answer = await remind(cal, "task", t["id"], {"when": "day_before"})
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "needs_due_date"
    past = await remind(cal, "task", t["id"], {"when": "at", "at": "2026-12-01T09:00:00Z"})
    assert past.json()["detail"]["code"] == "in_the_past"
    ok = await remind(cal, "task", t["id"], {"when": "at", "at": "2026-12-03T09:00:00Z"})
    assert ok.status_code == 200
    cleared = await remind(cal, "task", t["id"], None)
    assert cleared.status_code == 200 and (await stored(cal, t["id"])) is None


async def test_zone_change_recomputes(cal):
    t = await task(cal, due_date="2026-12-04")
    await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    await cal.client.put("/api/calendar/zone", json={"zone": "Europe/Berlin"})
    assert (await stored(cal, t["id"]))["fire_at"] == "2026-12-03T08:00:00Z"


async def test_event_reminder_follows_a_move_and_stops_when_removed(cal_two):  # noqa: F811
    eid = "standup_20261202T093000Z"
    event = cal_two.google.events[eid]
    event["start"], event["end"] = (
        {"dateTime": "2026-12-04T09:30:00Z"},
        {"dateTime": "2026-12-04T10:00:00Z"},
    )
    r = await remind(cal_two, "event", f"acc_g/ops/{eid}", {"when": "hour_before"})
    assert r.status_code == 200, r.text
    assert r.json()["fire_at"] == "2026-12-04T08:30:00Z"
    event["start"], event["end"] = (
        {"dateTime": "2026-12-05T09:30:00Z"},
        {"dateTime": "2026-12-05T10:00:00Z"},
    )
    cal_two.app.state.clock = lambda: z(2026, 12, 4, 8, 31)
    await cal_two.app.state.scheduler.tick()
    assert cal_two.hub.notices == []
    assert (await rows(cal_two))[0].fire_at.isoformat().startswith("2026-12-05T08:30")
    del cal_two.google.events[eid]
    cal_two.app.state.clock = lambda: z(2026, 12, 5, 8, 31)
    await cal_two.app.state.scheduler.tick()
    row = (await rows(cal_two))[0]
    assert cal_two.hub.notices == [] and row.state == "cancelled"


async def rows(cal):
    from sqlalchemy import select

    from omnikrux.calendar.models import Reminder

    async with cal.app.state.sessionmaker() as session:
        return list((await session.scalars(select(Reminder))).all())


async def test_a_reminder_can_be_read_back_by_its_target(cal):
    t = await task(cal, due_date="2026-12-04")
    url = "/api/calendar/reminders"
    params = {"target_kind": "task", "target_key": t["id"]}
    assert (await cal.client.get(url, params=params)).json() is None
    await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    assert (await cal.client.get(url, params=params)).json()["when"] == "day_before"
    bad = await cal.client.get(url, params={**params, "target_kind": "mail"})
    assert bad.status_code == 422


async def test_browser_zone_does_not_move_reminders_once_one_is_saved(cal):
    t = await task(cal, due_date="2026-12-04")
    await remind(cal, "task", t["id"], {"when": "day_before", "time": "09:00"})
    first = await cal.client.put("/api/calendar/zone", json={"zone": "Europe/Berlin"})
    assert first.json() == {"zone": "Europe/Berlin"}
    other = await cal.client.put("/api/calendar/zone", json={"zone": "America/New_York"})
    assert other.json() == {"zone": "Europe/Berlin"}
    assert (await stored(cal, t["id"]))["fire_at"] == "2026-12-03T08:00:00Z"
    chosen = await cal.client.put(
        "/api/calendar/zone", json={"zone": "America/New_York", "explicit": True}
    )
    assert chosen.json() == {"zone": "America/New_York"}
    assert (await stored(cal, t["id"]))["fire_at"] == "2026-12-03T14:00:00Z"


async def _due(cal, kind, key, minutes):
    from omnikrux.calendar.models import Reminder

    async with cal.app.state.sessionmaker() as session:
        session.add(
            Reminder(
                id=f"r_{key}",
                target_kind=kind,
                target_key=key,
                when_kind="at",
                channels=None,
                fire_at=z(2026, 12, 3, 8, minutes),
                state="pending",
            )
        )
        await session.commit()


async def test_hanging_event_lookup_does_not_hold_back_other_reminders(cal, monkeypatch):
    import time

    from omnikrux.calendar import reminders

    real = reminders.resolve

    async def slow(state, session, kind, key):
        if kind == "event":
            await asyncio.sleep(60)
        return await real(state, session, kind, key)

    monkeypatch.setattr(reminders, "resolve", slow)
    monkeypatch.setattr(reminders, "RESOLVE_SECONDS", 0.2)
    a = await task(cal, title="First")
    b = await task(cal, title="Second")
    await _due(cal, "event", "acc/cal/ev", 0)  # the earliest, so it used to go first
    await _due(cal, "task", a["id"], 1)
    await _due(cal, "task", b["id"], 2)
    started = time.monotonic()
    await fire(cal)
    assert time.monotonic() - started < 5
    assert [n["title"] for n in cal.hub.notices] == ["First", "Second", "Event reminder"]


async def test_reminder_edited_while_it_is_being_sent_keeps_the_new_time(cal, monkeypatch):
    from omnikrux.calendar import reminders

    real = reminders.resolve
    reached, release = asyncio.Event(), asyncio.Event()

    async def blocked(state, session, kind, key):
        target = await real(state, session, kind, key)
        if not reached.is_set():  # only the scheduler's lookup waits, not the edit's
            reached.set()
            await release.wait()
        return target

    t = await task(cal)
    r = await remind(cal, "task", t["id"], {"when": "at", "at": "2026-12-03T09:00:00Z"})
    assert r.status_code == 200
    monkeypatch.setattr(reminders, "resolve", blocked)
    cal.app.state.clock = lambda: z(2026, 12, 3, 9)
    ticking = asyncio.create_task(cal.app.state.scheduler.tick())
    await reached.wait()
    moved = await remind(cal, "task", t["id"], {"when": "at", "at": "2026-12-03T11:00:00Z"})
    assert moved.status_code == 200
    release.set()
    await ticking
    assert cal.hub.notices == []
    after = await stored(cal, t["id"])
    assert after["state"] == "pending" and after["fire_at"] == "2026-12-03T11:00:00Z"


async def test_hub_failing_for_ever_ends_in_failed_after_a_few_tries(cal):
    t = await task(cal)
    await remind(cal, "task", t["id"], {"when": "at", "at": "2026-12-03T09:00:00Z"})
    cal.hub.notify_down = True
    for _ in range(4):
        await fire(cal)
        assert (await stored(cal, t["id"]))["state"] == "pending"
    await fire(cal)
    after = await stored(cal, t["id"])
    assert after["state"] == "failed" and "hub" in after["message"].lower()


async def test_two_identical_reminder_puts_both_answer_200(cal):
    t = await task(cal)
    body = {"when": "at", "at": "2026-12-03T09:00:00Z"}
    answers = await asyncio.gather(
        remind(cal, "task", t["id"], body), remind(cal, "task", t["id"], body)
    )
    assert [a.status_code for a in answers] == [200, 200]


async def test_reminder_check_refuses_before_a_task_exists(cal):
    check = lambda body: cal.client.post("/api/calendar/reminders/check", json=body)
    nodate = await check({"reminder": {"when": "hour_before"}})
    assert nodate.status_code == 422 and nodate.json()["detail"]["code"] == "needs_due_date"
    past = await check({"reminder": {"when": "hour_before"}, "due_date": "2026-12-01"})
    assert past.json()["detail"]["code"] == "in_the_past"
    assert (
        await check({"reminder": {"when": "day_before"}, "due_date": "2026-12-20"})
    ).status_code == 204


def test_the_notice_says_how_long_to_go_and_uses_24_hour_time():
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from omnikrux.calendar.reminders import Target, notice_title

    berlin = ZoneInfo("Europe/Berlin")
    now = datetime(2026, 12, 5, 8, 45, tzinfo=UTC)
    soon = Target("Standup", "/x", "ops", anchor=datetime(2026, 12, 5, 9, 0, tzinfo=UTC))
    later = Target("Review", "/x", "ops", anchor=datetime(2026, 12, 5, 14, 5, tzinfo=UTC))
    tomorrow = Target("Demo", "/x", "ops", anchor=datetime(2026, 12, 6, 14, 5, tzinfo=UTC))
    assert notice_title(soon, now, berlin) == "Standup starts in 15 min"
    assert notice_title(later, now, berlin) == "Review starts at 15:05"
    assert notice_title(tomorrow, now, berlin) == "Demo starts Sun 6 Dec at 15:05"
    assert notice_title(Target("Task", "/x", "ops"), now, berlin) == "Task"


def test_a_late_notice_says_it_started_rather_than_starts_now():
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    from omnikrux.calendar.reminders import Target, notice_title

    zone = ZoneInfo("Europe/Berlin")
    now = datetime(2026, 12, 5, 9, 12, tzinfo=UTC)
    target = Target("Standup", "/x", "ops", anchor=datetime(2026, 12, 5, 9, 0, tzinfo=UTC))
    assert notice_title(target, now, zone) == "Standup started 12 min ago"
    assert (
        notice_title(target, datetime(2026, 12, 5, 9, 1, tzinfo=UTC), zone) == "Standup starts now"
    )


async def test_an_account_i_may_not_use_shows_no_reminder_problem(cal_two):  # noqa: F811
    from sqlalchemy import update

    from omnikrux.calendar.models import Reminder

    eid = "standup_20261202T093000Z"
    event = cal_two.google.events[eid]
    event["start"], event["end"] = (
        {"dateTime": "2026-12-04T09:30:00Z"},
        {"dateTime": "2026-12-04T10:00:00Z"},
    )
    r = await remind(cal_two, "event", f"acc_g/ops/{eid}", {"when": "hour_before"})
    assert r.status_code == 200, r.text
    async with cal_two.app.state.sessionmaker() as session:
        await session.execute(update(Reminder).values(state="failed", message="No channel"))
        await session.commit()
    url = "/api/calendar/status"
    [problem] = (await cal_two.client.get(url)).json()["reminder_problems"]
    cal_two.hub.reach["acc_g"] = {"someone-else"}
    assert (await cal_two.client.get(url)).json()["reminder_problems"] == []
    seen = await cal_two.client.post(f"/api/calendar/reminders/{problem['id']}/seen")
    assert seen.status_code == 404, seen.text
    del cal_two.hub.reach["acc_g"]
    assert len((await cal_two.client.get(url)).json()["reminder_problems"]) == 1
