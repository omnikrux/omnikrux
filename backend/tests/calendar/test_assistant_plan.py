"""X169: the assistant's plan steps for Calendar change nothing, run the write route's checks, and
need the write route's role; the answer's `apply` is a body the write route takes."""

from sqlalchemy import inspect, text

from tests.calendar.test_events import cal_two, edit  # noqa: F401 (fixture)
from tests.signin import as_person

API = "/api/calendar"


async def _state(cal) -> dict:
    async with cal.app.state.engine.connect() as conn:
        names = await conn.run_sync(lambda c: sorted(inspect(c).get_table_names()))
        rows = {n: (await conn.execute(text(f'select * from "{n}"'))).fetchall() for n in names}
    return {"rows": rows, "audits": len(cal.hub.audits)}


async def _plan(cal, path, body=None, status=200, **kw):
    answer = await cal.client.post(f"{API}{path}", json=body or {}, **kw)
    assert answer.status_code == status, answer.text
    return answer.json()


async def _person(cal, name, **more):
    return (await cal.client.post(f"{API}/people", json={"name": name, **more})).json()["id"]


async def test_task_plans_store_nothing_and_apply_is_taken_by_the_write_route(cal):
    made = (
        await cal.client.post(f"{API}/tasks", json={"title": "Renew cert", "column": "todo"})
    ).json()
    before = await _state(cal)

    new = await _plan(cal, "/tasks/plan", {"title": "Patch", "due_date": "2026-12-20"})
    assert new["kind"] == "task_create" and new["target"]["name"] == "Patch"
    assert {c["path"] for c in new["changes"]} >= {"title", "due_date"}
    save = await _plan(cal, f"/tasks/{made['id']}/plan", {"notes": "ask Dan"})
    assert [c["path"] for c in save["changes"]] == ["notes"]
    assert save["apply"]["title"] == "Renew cert" and save["apply"]["version"] == made["version"]
    move = await _plan(cal, f"/tasks/{made['id']}/move/plan", {"column": "doing"})
    assert move["changes"] == [{"path": "column", "before": "To do", "after": "Doing"}]
    assert (await _plan(cal, f"/tasks/{made['id']}/move/plan", {"column": "todo"})).get("blocked")
    gone = await _plan(cal, f"/tasks/{made['id']}/delete/plan")
    assert gone["confirm_text"] == "Renew cert" and gone["after"] is None

    assert await _plan(cal, f"/tasks/{made['id']}/plan", {"version": 99}, 409)
    assert (await _plan(cal, "/tasks/plan", {"title": ""}, 422))["detail"]["code"] == "invalid"
    assert await _plan(cal, "/tasks/plan", {"title": "x", "bogus": 1}, 422)
    assert await _plan(cal, "/tasks/plan", {"title": "x", "column": "nope"}, 422)
    assert await _plan(cal, "/tasks/t_gone/delete/plan", None, 404)
    assert await _state(cal) == before

    applied = await cal.client.put(f"{API}/tasks/{made['id']}", json=save["apply"])
    assert applied.status_code == 200 and applied.json()["notes"] == "ask Dan"


async def test_window_plans(cal):
    freeze = {
        "kind": "code_freeze",
        "title": "Year end",
        "start_date": "2026-12-21",
        "end_date": "2026-12-31",
    }
    made = (await cal.client.post(f"{API}/windows", json=freeze)).json()
    before = await _state(cal)

    new = await _plan(
        cal,
        "/windows/plan",
        {
            "kind": "maintenance",
            "title": "DB",
            "starts_at": "2026-12-10T22:00:00Z",
            "ends_at": "2026-12-11T01:00:00Z",
        },
    )
    assert new["kind"] == "window_create" and new["after"]["title"] == "DB"
    bad = await _plan(
        cal,
        "/windows/plan",
        {
            "kind": "maintenance",
            "title": "DB",
            "starts_at": "2026-12-10T22:00:00Z",
            "ends_at": "2026-12-10T21:00:00Z",
        },
        422,
    )
    assert bad["detail"]["code"] == "bad_range"
    save = await _plan(cal, f"/windows/{made['id']}/plan", {"end_date": "2027-01-02"})
    assert [c["path"] for c in save["changes"]] == ["end_date"]
    assert await _plan(cal, f"/windows/{made['id']}/plan", {"kind": "maintenance"}, 422)
    assert await _plan(cal, f"/windows/{made['id']}/plan", {"version": "old"}, 409)
    assert (await _plan(cal, f"/windows/{made['id']}/delete/plan"))["confirm_text"] == "Year end"
    assert await _state(cal) == before
    done = await cal.client.put(f"{API}/windows/{made['id']}", json=save["apply"])
    assert done.status_code == 200 and done.json()["end_date"] == "2027-01-02"


async def test_oncall_and_pto_plans(cal):
    dan, ana = await _person(cal, "Dan", is_me=True), await _person(cal, "Ana")
    span = {"starts_at": "2026-12-08T09:00:00Z", "ends_at": "2026-12-09T09:00:00Z"}
    shift = (await cal.client.post(f"{API}/oncall", json={"person_ids": [dan], **span})).json()[0]
    pto = (
        await cal.client.post(
            f"{API}/pto",
            json={"kind": "vacation", "start_date": "2026-12-28", "end_date": "2026-12-30"},
        )
    ).json()
    before = await _state(cal)

    rota = await _plan(
        cal,
        "/oncall/plan",
        {"person_ids": [dan, ana], **span, "repeat": {"cycle_days": 7, "count": 3}}
        | {"starts_at": "2026-12-15T09:00:00Z", "ends_at": "2026-12-16T09:00:00Z"},
    )
    assert rota["affects"] == {"shifts_added": 3} and len(rota["after"]["shifts"]) == 3
    assert (await _plan(cal, "/oncall/plan", {"person_ids": ["p_gone"], **span}, 422))["detail"][
        "code"
    ] == "unknown_person"
    save = await _plan(cal, f"/oncall/{shift['id']}/plan", {"person_id": ana})
    assert save["after"]["name"] == "Ana" and save["before"]["name"] == "Dan"
    assert await _plan(cal, f"/oncall/{shift['id']}/plan", {"version": "old"}, 409)
    assert (await _plan(cal, f"/oncall/{shift['id']}/delete/plan"))["affects"] == {
        "overrides_removed": 0
    }

    new = await _plan(
        cal, "/pto/plan", {"kind": "sick", "start_date": "2026-12-10", "end_date": "2026-12-10"}
    )
    assert new["target"]["name"] == "sick 2026-12-10 to 2026-12-10"
    overlap = await _plan(
        cal,
        "/pto/plan",
        {"kind": "sick", "start_date": "2026-12-29", "end_date": "2026-12-29"},
        422,
    )
    assert overlap["detail"]["code"] == "pto_overlap"
    note = await _plan(cal, f"/pto/{pto['id']}/plan", {"note": "skiing"})
    assert [c["path"] for c in note["changes"]] == ["note"]
    assert await _state(cal) == before
    assert (
        await cal.client.put(f"{API}/oncall/{shift['id']}", json=save["apply"])
    ).status_code == 200
    assert (await cal.client.put(f"{API}/pto/{pto['id']}", json=note["apply"])).status_code == 200


async def test_checklist_plans(cal):
    body = {
        "title": "Patch day",
        "steps": [{"text": "Drain"}],
        "schedule": {"every": "week", "day": 1},
    }
    made = (await cal.client.post(f"{API}/checklists", json=body)).json()
    before = await _state(cal)
    new = await _plan(cal, "/checklists/plan", body)
    assert new["after"]["schedule"]["every"] == "week"
    assert (await _plan(cal, "/checklists/plan", body | {"steps": []}, 422))["detail"][
        "code"
    ] == "no_steps"
    save = await _plan(
        cal, f"/checklists/{made['id']}/plan", {"schedule": {"every": "month", "day": 3}}
    )
    assert save["warnings"] and save["apply"]["title"] == "Patch day"
    assert await _state(cal) == before
    assert (
        await cal.client.put(f"{API}/checklists/{made['id']}", json=save["apply"])
    ).status_code == 200


async def test_event_plans_never_carry_guests_and_store_nothing(cal_two):  # noqa: F811
    cal = cal_two
    first = {
        "account_id": "acc_g",
        "calendar_id": "ops",
        "title": "Review",
        "start": "2026-12-09T10:00:00Z",
        "end": "2026-12-09T11:00:00Z",
        "all_day": False,
    }
    before = (dict(cal.google.events), dict(cal.graph.events), len(cal.hub.audits))

    new = await _plan(cal, "/events/plan", first)
    assert new["kind"] == "event_create" and new["target"]["calendar"] == "Ops team"
    assert (await _plan(cal, "/events/plan", first | {"guests": ["a@example.com"]}))["blocked"][
        0
    ].startswith("Add the guests yourself")
    assert await _plan(cal, "/events/plan", first | {"calendar_id": "nope"}, 404)
    await _plan(cal, "/events/plan", first | {"all_day": True, "start": "25/12/2026"}, 422)
    day = await _plan(
        cal, "/events/plan", first | {"all_day": True, "start": "2026-12-09", "end": "2026-12-10"}
    )
    assert day["after"]["start"] == "2026-12-09"

    key = {"account_id": "acc_g", "calendar_id": "ops", "event_id": "standup_20261202T093000Z"}
    save = await _plan(cal, "/events/change/plan", key | {"title": "Daily"})
    assert [c["path"] for c in save["changes"]] == ["title"]
    assert save["apply"]["event_id"] == key["event_id"] and "guests" not in save["apply"]["event"]
    assert (await _plan(cal, "/events/change/plan", key | {"guests": []}))["blocked"]
    gone = await _plan(cal, "/events/delete/plan", key)
    assert gone["kind"] == "event_delete" and gone["confirm_text"] == "Standup"
    assert await _plan(cal, "/events/delete/plan", key | {"event_id": "missing"}, 404)

    assert (dict(cal.google.events), dict(cal.graph.events), len(cal.hub.audits)) == before
    done = await cal.client.put(f"{API}/events", json=save["apply"])
    assert done.status_code == 200 and cal.google.events[key["event_id"]]["summary"] == "Daily"


async def test_a_person_who_may_not_write_is_refused(cal):
    viewer = as_person("calendar", "viewer")
    for path in (
        "/tasks/plan",
        "/windows/plan",
        "/oncall/plan",
        "/pto/plan",
        "/checklists/plan",
        "/events/plan",
        "/tasks/t1/delete/plan",
    ):
        answer = await cal.client.post(f"{API}{path}", json={}, headers=viewer)
        assert answer.status_code == 403, path


async def test_event_save_sends_a_rule_only_when_one_is_asked(cal_two):  # noqa: F811
    cal = cal_two
    where = {"account_id": "acc_g", "calendar_id": "ops"}
    made = await cal.client.post(
        f"{API}/events",
        json=where
        | {
            "event": {
                "title": "Sync",
                "start": "2026-12-09T10:00:00Z",
                "end": "2026-12-09T11:00:00Z",
                "all_day": False,
            }
        },
    )
    assert made.status_code in (200, 201), made.text
    key = where | {"event_id": made.json()["id"]}

    title = await _plan(cal, "/events/change/plan", key | {"title": "Sync up"})
    assert not {"repeat", "until", "count", "zone"} & set(title["apply"]["event"])

    refused = await _plan(cal, "/events/change/plan", key | {"repeat": "weekly"})
    assert "scope all" in refused["blocked"][0]

    weekly = await _plan(cal, "/events/change/plan", key | {"repeat": "weekly", "scope": "all"})
    assert weekly["apply"]["event"]["repeat"] == "weekly" and weekly["apply"]["event"]["zone"]
    assert "whole series" in weekly["warnings"][0]
    done = await cal.client.put(f"{API}/events", json=weekly["apply"])
    assert done.status_code == 200, done.text
    assert "RRULE" in str(cal.google.events[key["event_id"]]) or "recurrence" in str(
        cal.google.events[key["event_id"]]
    )

    drop = await _plan(cal, "/events/delete/plan", key | {"scope": "following"})
    assert "every later one" in drop["warnings"][-1]

    # a title change on a repeat only the form can keep goes through; asking for a rule does not
    cal.google.events[key["event_id"]]["recurrence"] = ["RRULE:FREQ=HOURLY;COUNT=5"]
    plain = await _plan(cal, "/events/change/plan", key | {"title": "Sync again"})
    assert plain["changes"][0]["path"] == "title" and len(plain["changes"]) == 1
    assert "repeat" not in plain["apply"]["event"]
    ask = key | {"repeat": "daily", "scope": "all"}
    assert (await _plan(cal, "/events/change/plan", ask))["blocked"]

    # a series that ends after a number of times, asked to end on a day: only the day is sent
    cal.google.events[key["event_id"]]["recurrence"] = ["RRULE:FREQ=WEEKLY;COUNT=10"]
    ends = await _plan(cal, "/events/change/plan", key | {"until": "2027-03-01", "scope": "all"})
    assert {c["path"] for c in ends["changes"]} == {"until", "count"}
    sent = ends["apply"]["event"]
    assert sent["until"] == "2027-03-01" and "count" not in sent


async def test_a_delete_is_refused_once_the_event_changed(cal_two):  # noqa: F811
    cal = cal_two
    key = {"account_id": "acc_g", "calendar_id": "ops", "event_id": "standup_20261202T093000Z"}
    stored = cal.google.events[key["event_id"]]
    stored["etag"] = '"1"'
    gone = await _plan(cal, "/events/delete/plan", key)
    assert gone["apply"]["etag"] == '"1"'
    stored["etag"] = '"2"'  # changed somewhere else after the review
    late = await cal.client.post(f"{API}/events/delete", json=gone["apply"])
    assert late.status_code == 409 and late.json()["detail"]["code"] == "event_changed"
    assert key["event_id"] in cal.google.events
