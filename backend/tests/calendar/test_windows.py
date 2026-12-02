async def post(cal, **body):
    return await cal.client.post("/api/calendar/windows", json=body)


MAINT = {
    "kind": "maintenance",
    "title": "Patch window",
    "starts_at": "2026-12-03T22:00:00Z",
    "ends_at": "2026-12-04T02:00:00Z",
    "systems": [{"name": "db1", "impact": "SECRET impact text"}],
    "notes": "SECRET notes",
}


async def test_window_range_and_freeze_dates(cal):
    bad = await post(cal, **{**MAINT, "ends_at": "2026-12-03T21:00:00Z"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "bad_range"
    freeze = await post(
        cal, kind="freeze", title="Holiday", start_date="2026-12-21", end_date="2027-01-03"
    )
    assert freeze.status_code == 200
    reversed_ = await post(
        cal, kind="freeze", title="X", start_date="2026-12-05", end_date="2026-12-01"
    )
    assert reversed_.json()["detail"]["code"] == "bad_range"
    await post(cal, **MAINT)
    overlap = (await cal.client.get("/api/calendar/windows?from=2026-12-28&to=2027-01-10")).json()
    assert [w["title"] for w in overlap] == ["Holiday"]
    assert overlap[0]["end_date"] == "2027-01-03"
    week = (await cal.client.get("/api/calendar/windows?from=2026-12-04&to=2026-12-04")).json()
    assert [w["title"] for w in week] == ["Patch window"]
    assert week[0]["starts_at"] == "2026-12-03T22:00:00Z"


async def test_oncall_monday_only(cal):
    bad = await cal.client.put("/api/calendar/oncall/2026-12-08", json={"name": "Dan"})
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "not_monday"
    ok = await cal.client.put("/api/calendar/oncall/2026-12-07", json={"name": "Dan"})
    assert ok.status_code == 200
    await cal.client.put("/api/calendar/oncall/2026-12-07", json={"name": "Ana"})
    assert (await cal.client.get("/api/calendar/oncall")).json() == [
        {"week_start": "2026-12-07", "name": "Ana"}
    ]
    assert (await cal.client.delete("/api/calendar/oncall/2026-12-07")).status_code == 204
    assert (await cal.client.get("/api/calendar/oncall")).json() == []


async def test_window_audit_has_no_notes(cal):
    made = (await post(cal, **MAINT)).json()
    await cal.client.put(f"/api/calendar/windows/{made['id']}", json={**MAINT, "title": "Patch 2"})
    await cal.client.delete(f"/api/calendar/windows/{made['id']}")
    mine = [a for a in cal.hub.audits if a["action"].startswith("calendar_window_")]
    assert [a["action"] for a in mine] == [
        "calendar_window_add",
        "calendar_window_change",
        "calendar_window_remove",
    ]
    assert all("SECRET" not in str(a) for a in mine) and mine[0]["kind"] == "maintenance"


async def test_freeze_audit_kind_is_freeze(cal):
    await post(cal, kind="freeze", title="Holiday", start_date="2026-12-21", end_date="2026-12-22")
    assert cal.hub.audits[-1]["kind"] == "freeze"
