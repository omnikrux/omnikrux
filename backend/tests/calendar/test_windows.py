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


async def test_the_audit_says_whether_alerts_were_kept_quiet(cal):
    made = (await post(cal, **QUIET)).json()
    await cal.client.put(
        f"/api/calendar/windows/{made['id']}",
        json={**QUIET, "quiet": False, "version": made["version"]},
    )
    mine = [a for a in cal.hub.audits if a["action"].startswith("calendar_window_")]
    assert [a["details"] for a in mine] == [{"quiet": True}, {"quiet": False}]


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


QUIET = {**MAINT, "quiet": True, "systems": [{"name": "shop-db", "impact": "SECRET impact"}]}


async def test_a_quiet_window_is_saved_when_monitoring_allows_it(cal):
    made = await post(cal, **QUIET)
    assert made.status_code == 200 and made.json()["quiet"] is True
    assert cal.hub.quiet_asked == [["shop-db"]]
    # the notes and impact text never leave: Monitoring gets names and times only
    now = (await cal.client.get("/internal/windows")).json()["windows"]
    assert now == []  # not running yet, and further than 10 minutes away
    kept = await cal.client.put(
        f"/api/calendar/windows/{made.json()['id']}",
        json={**QUIET, "title": "Patch 2", "version": made.json()["version"]},
    )
    assert kept.status_code == 200 and len(cal.hub.quiet_asked) == 2


async def test_a_person_without_monitoring_operator_cannot_save_a_quiet_window(cal):
    cal.hub.quiet_allowed = False
    refused = await post(cal, **QUIET)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "quiet_needs_operator"
    assert "Operator" in refused.json()["detail"]["message"]
    assert (
        await cal.client.get("/api/calendar/windows?from=2026-12-01&to=2026-12-31")
    ).json() == []
    # a window that is not quiet needs only the usual Calendar right
    assert (await post(cal, **MAINT)).status_code == 200


async def test_a_quiet_window_is_not_saved_when_monitoring_does_not_answer(cal):
    cal.hub.quiet_down = True
    down = await post(cal, **QUIET)
    assert down.status_code == 503
    assert down.json()["detail"]["message"].startswith("Monitoring did not answer")
    assert (
        await cal.client.get("/api/calendar/windows?from=2026-12-01&to=2026-12-31")
    ).json() == []


async def test_turning_quiet_off_needs_no_monitoring_right(cal):
    made = (await post(cal, **QUIET)).json()
    cal.hub.quiet_allowed = False
    cal.hub.quiet_down = True
    off = await cal.client.put(
        f"/api/calendar/windows/{made['id']}",
        json={**QUIET, "quiet": False, "version": made["version"]},
    )
    assert off.status_code == 200 and off.json()["quiet"] is False


async def test_the_form_asks_which_names_monitoring_knows(cal):
    cal.hub.quiet_known = ["shop-db"]
    got = await cal.client.get("/api/calendar/windows/quiet?name=shop-db&name=shop%20database")
    assert got.json() == {"allowed": True, "known": ["shop-db"]}


async def test_quiet_rules(cal):
    freeze = await post(
        cal,
        kind="code_freeze",
        title="F",
        start_date="2026-12-21",
        end_date="2026-12-22",
        quiet=True,
    )
    assert freeze.status_code == 422
    assert (await post(cal, **{**QUIET, "systems": []})).status_code == 422
    long = await post(cal, **{**QUIET, "ends_at": "2026-12-11T22:00:00Z"})  # over 7 days
    assert long.status_code == 422


async def test_monitoring_reads_the_windows_running_now_or_starting_soon(cal):
    # the clock is 2026-12-02 10:00 UTC
    running = {
        **QUIET,
        "title": "Running",
        "starts_at": "2026-12-02T09:00:00Z",
        "ends_at": "2026-12-02T11:00:00Z",
    }
    soon = {
        **QUIET,
        "title": "Soon",
        "starts_at": "2026-12-02T10:05:00Z",
        "ends_at": "2026-12-02T12:00:00Z",
    }
    later = {
        **QUIET,
        "title": "Later",
        "starts_at": "2026-12-02T10:30:00Z",
        "ends_at": "2026-12-02T12:00:00Z",
    }
    over = {
        **QUIET,
        "title": "Over",
        "starts_at": "2026-12-02T07:00:00Z",
        "ends_at": "2026-12-02T09:00:00Z",
    }
    loud = {**running, "title": "Loud", "quiet": False}
    for body in (running, soon, later, over, loud):
        assert (await post(cal, **body)).status_code == 200
    got = (await cal.client.get("/internal/windows")).json()["windows"]
    assert sorted(w["title"] for w in got) == ["Running", "Soon"]
    assert set(got[0]) == {"id", "title", "starts_at", "ends_at", "names"}
    assert "SECRET" not in str(got) and got[0]["names"] == ["shop-db"]
