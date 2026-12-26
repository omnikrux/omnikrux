import asyncio
import json

from tests.calendar.test_events import cal_two  # noqa: F401 (fixture)

NOTES = "zone access from Dan"


async def make(cal, title="Cert renewal: api.example.com", **more) -> dict:
    body = {"title": title, "column": "todo", **more}
    answer = await cal.client.post("/api/calendar/tasks", json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_task_with_due_date_is_listed_for_that_day(cal):
    task = await make(cal, due_date="2026-12-04", label="certs")
    day = "/api/calendar/tasks?due_from=2026-12-04&due_to=2026-12-04"
    body = (await cal.client.get(day)).json()
    assert [t["id"] for t in body["tasks"]] == [task["id"]]
    assert body["labels"] == ["certs"]
    later = (await cal.client.get("/api/calendar/tasks?due_from=2026-12-05")).json()
    assert later["tasks"] == []


async def test_move_goes_to_end_of_column_and_is_audited(cal):
    a = await make(cal)
    other = await make(cal, "Other", column="doing")
    moved = (
        await cal.client.post(f"/api/calendar/tasks/{a['id']}/move", json={"column": "doing"})
    ).json()
    assert moved["column"] == "doing" and moved["position"] > other["position"]
    assert (
        cal.hub.audits[-1].items()
        >= {
            "kind": "task",
            "action": "calendar_task_move",
            "name": "Cert renewal: api.example.com",
            "details": {"column": "doing"},
        }.items()
    )


async def test_unknown_column_refused(cal):
    task = await make(cal)
    answer = await cal.client.post(
        f"/api/calendar/tasks/{task['id']}/move", json={"column": "later"}
    )
    assert answer.status_code == 422


async def test_task_audit_never_holds_notes_or_steps(cal):
    task = await make(cal, notes=NOTES, steps=[{"text": "Generate CSR"}])
    await cal.client.put(
        f"/api/calendar/tasks/{task['id']}",
        json={
            "title": "Renew",
            "column": "doing",
            "notes": NOTES,
            "steps": [{"text": "Generate CSR"}],
        },
    )
    await cal.client.delete(f"/api/calendar/tasks/{task['id']}")
    everything = json.dumps([cal.hub.audits, cal.hub.finished])
    assert NOTES not in everything and "Generate CSR" not in everything
    assert [a["action"] for a in cal.hub.audits] == [
        "calendar_task_add",
        "calendar_task_change",
        "calendar_task_remove",
    ]


async def test_change_keeps_steps_and_moves_column(cal):
    task = await make(cal)
    changed = (
        await cal.client.put(
            f"/api/calendar/tasks/{task['id']}",
            json={"title": "x", "column": "waiting", "steps": [{"text": "a", "done": True}]},
        )
    ).json()
    assert changed["column"] == "waiting" and changed["steps"] == [{"text": "a", "done": True}]


async def test_missing_task_is_plain_404(cal):
    answer = await cal.client.delete("/api/calendar/tasks/t_nope")
    assert answer.status_code == 404 and answer.json()["detail"]["code"] == "not_found"


async def test_hub_down_changes_nothing(cal):
    cal.hub.audit_down = True
    answer = await cal.client.post("/api/calendar/tasks", json={"title": "x"})
    assert answer.status_code == 503
    cal.hub.audit_down = False
    assert (await cal.client.get("/api/calendar/tasks")).json()["tasks"] == []


async def test_day_note_round_trip_and_audit_has_no_text(cal):
    saved = await cal.client.put(
        "/api/calendar/notes", json={"kind": "day", "key": "2026-12-02", "text": NOTES}
    )
    assert saved.json()["text"] == NOTES
    got = (await cal.client.get("/api/calendar/notes?kind=day&key=2026-12-02")).json()
    assert got["text"] == NOTES and got["updated_at"]
    record = cal.hub.audits[-1]
    assert (record["kind"], record["name"], record["details"]) == ("note", "2026-12-02", None)
    assert NOTES not in json.dumps(cal.hub.audits)


async def test_empty_note_deletes(cal):
    put = {"kind": "day", "key": "2026-12-02"}
    await cal.client.put("/api/calendar/notes", json={**put, "text": "x"})
    await cal.client.put("/api/calendar/notes", json={**put, "text": "  "})
    got = (await cal.client.get("/api/calendar/notes?kind=day&key=2026-12-02")).json()
    assert (got["text"], got["updated_at"]) == ("", None)


async def test_bad_day_key_refused(cal):
    answer = await cal.client.put(
        "/api/calendar/notes", json={"kind": "day", "key": "monday", "text": "x"}
    )
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "bad_key"


async def test_forget_drops_event_notes_of_that_account(cal_two):  # noqa: F811
    for key in ("acc_m/cal1/e1", "acc_g/ops/e2"):
        await cal_two.client.put(
            "/api/calendar/notes", json={"kind": "event", "key": key, "text": "x"}
        )
    assert (await cal_two.client.post("/internal/accounts/acc_m/forget")).status_code == 204
    status = (await cal_two.client.get("/api/calendar/status")).json()
    assert [d["text"] for d in status["dropped"]] == ["Removed with the account: 1 note"]
    left = (await cal_two.client.get("/api/calendar/notes?kind=event&key=acc_g/ops/e2")).json()
    assert left["text"] == "x"
    gone = (await cal_two.client.get("/api/calendar/notes?kind=event&key=acc_m/cal1/e1")).json()
    assert gone["text"] == ""


async def test_stale_form_is_refused_and_keeps_the_newer_column(cal):
    task = await make(cal)
    assert task["version"] >= 1
    moved = (
        await cal.client.post(f"/api/calendar/tasks/{task['id']}/move", json={"column": "doing"})
    ).json()
    assert moved["version"] > task["version"]
    form = {"title": "Typo fixed", "column": "todo", "version": task["version"]}
    stale = await cal.client.put(f"/api/calendar/tasks/{task['id']}", json=form)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "task_changed"
    tasks = (await cal.client.get("/api/calendar/tasks")).json()["tasks"]
    assert [t["column"] for t in tasks] == ["doing"]
    fresh = await cal.client.put(
        f"/api/calendar/tasks/{task['id']}", json={**form, "version": moved["version"]}
    )
    assert fresh.status_code == 200 and fresh.json()["version"] > moved["version"]
    without = await cal.client.put(f"/api/calendar/tasks/{task['id']}", json={"title": "Again"})
    assert without.status_code == 200


async def test_done_tasks_older_than_30_days_sit_behind_done_older(cal):
    from datetime import timedelta

    from omnikrux.calendar.models import Task, now

    open_one = await make(cal, "Open")
    async with cal.app.state.sessionmaker() as session:
        for i in range(250):
            session.add(
                Task(
                    id=f"t_old{i:03}",
                    title=f"old {i}",
                    lane="done",
                    position=i,
                    steps=[],
                    updated_at=now() - timedelta(days=40, minutes=i),
                )
            )
        session.add(
            Task(id="t_new", title="new", lane="done", position=1, steps=[], updated_at=now())
        )
        await session.commit()
    cal.app.state.clock = lambda: now()
    body = (await cal.client.get("/api/calendar/tasks")).json()
    assert sorted(t["id"] for t in body["tasks"]) == sorted([open_one["id"], "t_new"])
    page = (await cal.client.get("/api/calendar/tasks?done=older")).json()
    assert len(page["tasks"]) == 200 and page["more"] is True
    assert page["tasks"][0]["id"] == "t_old000"
    rest = (await cal.client.get("/api/calendar/tasks?done=older&offset=200")).json()
    assert len(rest["tasks"]) == 50 and rest["more"] is False


async def test_two_tasks_made_at_once_keep_a_stable_order(cal):
    import asyncio

    answers = await asyncio.gather(
        cal.client.post("/api/calendar/tasks", json={"title": "A"}),
        cal.client.post("/api/calendar/tasks", json={"title": "B"}),
    )
    assert [a.status_code for a in answers] == [200, 200]
    one = (await cal.client.get("/api/calendar/tasks")).json()["tasks"]
    two = (await cal.client.get("/api/calendar/tasks")).json()["tasks"]
    assert [t["id"] for t in one] == [t["id"] for t in two]


async def two_at_once(cal, monkeypatch, send):
    """Both requests read the task before either saves."""
    from omnikrux.calendar import tasks

    real, gate = tasks.find, asyncio.Barrier(2)

    async def find(session, task_id):
        task = await real(session, task_id)
        await gate.wait()
        return task

    monkeypatch.setattr(tasks, "find", find)
    return await asyncio.gather(send("One"), send("Two"))


async def test_two_saves_of_one_task_at_once_give_one_conflict_not_an_error(cal, monkeypatch):
    task = await make(cal)
    url = f"/api/calendar/tasks/{task['id']}"

    def send(title):
        return cal.client.put(
            url, json={"title": title, "column": "todo", "version": task["version"]}
        )

    answers = await two_at_once(cal, monkeypatch, send)
    assert sorted(a.status_code for a in answers) == [200, 409]
    loser = next(a for a in answers if a.status_code == 409)
    assert loser.json()["detail"]["code"] == "task_changed"
    winner = next(a for a in answers if a.status_code == 200).json()
    (now,) = (await cal.client.get("/api/calendar/tasks")).json()["tasks"]
    assert (now["title"], now["version"]) == (winner["title"], task["version"] + 1)


async def test_two_moves_of_one_task_at_once_give_one_conflict_not_an_error(cal, monkeypatch):
    task = await make(cal)
    url = f"/api/calendar/tasks/{task['id']}/move"

    def send(_):
        return cal.client.post(url, json={"column": "doing"})

    answers = await two_at_once(cal, monkeypatch, send)
    assert sorted(a.status_code for a in answers) == [200, 409]
    loser = next(a for a in answers if a.status_code == 409)
    assert loser.json()["detail"]["code"] == "task_changed"
    (now,) = (await cal.client.get("/api/calendar/tasks")).json()["tasks"]
    assert (now["column"], now["version"]) == ("doing", task["version"] + 1)


async def test_task_from_a_mail_keeps_its_link_and_only_a_mail_link(cal):
    link = "#/email/inbox?open=acc_1%7Cthread-1"
    task = await make(cal, link=link)
    assert task["link"] == link
    # a save from the panel does not send the link: it stays
    saved = await cal.client.put(
        f"/api/calendar/tasks/{task['id']}", json={"title": "Renamed", "version": task["version"]}
    )
    assert saved.json()["link"] == link
    assert (await make(cal))["link"] is None
    for bad in (
        "https://example.com/x",
        "#/calendar/x",
        "#/email/",
        "#/email/a b",
        "#/email/" + "x" * 501,
    ):
        refused = await cal.client.post("/api/calendar/tasks", json={"title": "T", "link": bad})
        assert refused.status_code == 422, bad
    # the audit record never holds the link
    assert link not in json.dumps(cal.hub.audits[-1])
