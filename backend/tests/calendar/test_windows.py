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
        cal, kind="code_freeze", title="Holiday", start_date="2026-12-21", end_date="2027-01-03"
    )
    assert freeze.status_code == 200
    reversed_ = await post(
        cal, kind="code_freeze", title="X", start_date="2026-12-05", end_date="2026-12-01"
    )
    assert reversed_.json()["detail"]["code"] == "bad_range"
    await post(cal, **MAINT)
    overlap = (await cal.client.get("/api/calendar/windows?from=2026-12-28&to=2027-01-10")).json()
    assert [w["title"] for w in overlap] == ["Holiday"]
    assert overlap[0]["end_date"] == "2027-01-03"
    week = (await cal.client.get("/api/calendar/windows?from=2026-12-04&to=2026-12-04")).json()
    assert [w["title"] for w in week] == ["Patch window"]
    assert week[0]["starts_at"] == "2026-12-03T22:00:00Z"


async def test_oncall_any_day_and_length(cal):
    one_day = {
        "names": ["Dan"],
        "starts_at": "2026-12-08T09:00:00Z",
        "ends_at": "2026-12-09T09:00:00Z",
    }
    made = await cal.client.post("/api/calendar/oncall", json=one_day)
    assert made.status_code == 200
    shift = made.json()[0]
    assert shift["name"] == "Dan" and shift["starts_at"] == "2026-12-08T09:00:00Z"
    bad = await cal.client.post(
        "/api/calendar/oncall", json={**one_day, "ends_at": "2026-12-08T08:00:00Z"}
    )
    assert bad.status_code == 422
    changed = await cal.client.put(
        f"/api/calendar/oncall/{shift['id']}",
        json={
            "name": "Ana",
            "starts_at": "2026-12-11T09:00:00Z",
            "ends_at": "2026-12-14T09:00:00Z",
        },
    )
    assert changed.json()["name"] == "Ana"
    assert (await cal.client.get("/api/calendar/oncall")).json()[0][
        "ends_at"
    ] == "2026-12-14T09:00:00Z"
    assert (await cal.client.delete(f"/api/calendar/oncall/{shift['id']}")).status_code == 204
    assert (await cal.client.get("/api/calendar/oncall")).json() == []


async def test_oncall_rotation_takes_names_in_turn(cal):
    body = {
        "names": ["Ana", "Dan"],
        "starts_at": "2026-12-03T09:00:00Z",
        "ends_at": "2026-12-10T09:00:00Z",
        "repeat": {"cycle_days": 7, "count": 3},
    }
    rows = (await cal.client.post("/api/calendar/oncall", json=body)).json()
    assert [(r["name"], r["starts_at"]) for r in rows] == [
        ("Ana", "2026-12-03T09:00:00Z"),
        ("Dan", "2026-12-10T09:00:00Z"),
        ("Ana", "2026-12-17T09:00:00Z"),
    ]
    too_long = {**body, "repeat": {"cycle_days": 3, "count": 2}}
    assert (await cal.client.post("/api/calendar/oncall", json=too_long)).status_code == 422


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
    await post(
        cal, kind="code_freeze", title="Holiday", start_date="2026-12-21", end_date="2026-12-22"
    )
    assert cal.hub.audits[-1]["kind"] == "freeze"


def test_old_rota_weeks_become_week_long_shifts(tmp_path):
    from sqlalchemy import create_engine, text

    from omnikrux.db import CALENDAR_CHAIN, upgrade_chain

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, CALENDAR_CHAIN, "c0001")
        conn.execute(text("INSERT INTO calendar_settings VALUES ('zone', 'Europe/Berlin')"))
        conn.execute(text("INSERT INTO calendar_oncall VALUES ('2026-12-07', 'Ana')"))
        upgrade_chain(conn, CALENDAR_CHAIN)
        rows = conn.execute(text("SELECT name, starts_at, ends_at FROM calendar_shifts")).all()
        old = conn.execute(
            text("SELECT count(*) FROM sqlite_master WHERE name = 'calendar_oncall'")
        ).scalar()
    # Monday 09:00 in Berlin is 08:00 UTC; the week runs to the next Monday 09:00.
    assert [(n, s[:16], e[:16]) for n, s, e in rows] == [
        ("Ana", "2026-12-07 08:00", "2026-12-14 08:00")
    ]
    assert old == 0


async def test_oncall_list_is_a_window_around_today_and_can_be_widened(cal):
    for day in ("2026-01-05", "2026-12-04"):
        body = {
            "names": ["Ana"],
            "starts_at": f"{day}T08:00:00Z",
            "ends_at": f"{day[:8]}{int(day[8:]) + 1:02}T08:00:00Z",
        }
        assert (await cal.client.post("/api/calendar/oncall", json=body)).status_code == 200
    near = (await cal.client.get("/api/calendar/oncall")).json()
    assert [s["starts_at"][:10] for s in near] == ["2026-12-04"]
    wide = (await cal.client.get("/api/calendar/oncall?from=2025-12-01&to=2027-01-01")).json()
    assert len(wide) == 2


async def test_maintenance_freeze_is_a_whole_day_kind_and_its_kind_is_fixed(cal):
    made = await post(
        cal,
        kind="maintenance_freeze",
        title="Quiet",
        start_date="2026-12-21",
        end_date="2026-12-22",
    )
    assert made.status_code == 200 and made.json()["kind"] == "maintenance_freeze"
    clash = await cal.client.put(
        f"/api/calendar/windows/{made.json()['id']}",
        json={
            "kind": "code_freeze",
            "title": "Quiet",
            "start_date": "2026-12-21",
            "end_date": "2026-12-22",
        },
    )
    assert clash.status_code == 422
