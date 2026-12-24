import asyncio

from sqlalchemy import create_engine, text

from omnikrux.calendar import oncall
from omnikrux.db import CALENDAR_CHAIN, upgrade_chain

API = "/api/calendar"


async def person(cal, name, **more):
    made = await cal.client.post(f"{API}/people", json={"name": name, **more})
    assert made.status_code == 200, made.text
    return made.json()["id"]


async def shifts(cal, **body):
    return await cal.client.post(f"{API}/oncall", json=body)


async def test_oncall_any_day_and_length(cal):
    dan, ana = await person(cal, "Dan"), await person(cal, "Ana")
    one_day = {
        "person_ids": [dan],
        "starts_at": "2026-12-08T09:00:00Z",
        "ends_at": "2026-12-09T09:00:00Z",
    }
    made = await shifts(cal, **one_day)
    assert made.status_code == 200
    shift = made.json()[0]
    assert (shift["name"], shift["person_id"], shift["role"]) == ("Dan", dan, "primary")
    assert shift["starts_at"] == "2026-12-08T09:00:00Z" and shift["override_of"] is None
    assert (await shifts(cal, **{**one_day, "ends_at": "2026-12-08T08:00:00Z"})).status_code == 422
    unknown = await shifts(cal, **{**one_day, "person_ids": ["p_gone"]})
    assert unknown.json()["detail"]["code"] == "unknown_person"
    changed = await cal.client.put(
        f"{API}/oncall/{shift['id']}",
        json={
            "person_id": ana,
            "role": "secondary",
            "starts_at": "2026-12-11T09:00:00Z",
            "ends_at": "2026-12-14T09:00:00Z",
        },
    )
    assert (changed.json()["name"], changed.json()["role"]) == ("Ana", "secondary")
    assert (await cal.client.get(f"{API}/oncall")).json()[0]["ends_at"] == "2026-12-14T09:00:00Z"
    assert (await cal.client.delete(f"{API}/oncall/{shift['id']}")).status_code == 204
    assert (await cal.client.get(f"{API}/oncall")).json() == []


async def test_oncall_rotation_takes_people_in_turn(cal):
    ana, dan = await person(cal, "Ana"), await person(cal, "Dan")
    body = {
        "person_ids": [ana, dan],
        "role": "secondary",
        "starts_at": "2026-12-03T09:00:00Z",
        "ends_at": "2026-12-10T09:00:00Z",
        "repeat": {"cycle_days": 7, "count": 3},
    }
    rows = (await shifts(cal, **body)).json()
    assert [(r["name"], r["role"], r["starts_at"]) for r in rows] == [
        ("Ana", "secondary", "2026-12-03T09:00:00Z"),
        ("Dan", "secondary", "2026-12-10T09:00:00Z"),
        ("Ana", "secondary", "2026-12-17T09:00:00Z"),
    ]
    too_long = {**body, "repeat": {"cycle_days": 3, "count": 2}}
    assert (await shifts(cal, **too_long)).status_code == 422


async def test_oncall_list_is_a_window_around_today_and_can_be_widened(cal):
    ana = await person(cal, "Ana")
    for day in ("2026-01-05", "2026-12-04"):
        body = {
            "person_ids": [ana],
            "starts_at": f"{day}T08:00:00Z",
            "ends_at": f"{day[:8]}{int(day[8:]) + 1:02}T08:00:00Z",
        }
        assert (await shifts(cal, **body)).status_code == 200
    near = (await cal.client.get(f"{API}/oncall")).json()
    assert [s["starts_at"][:10] for s in near] == ["2026-12-04"]
    wide = (await cal.client.get(f"{API}/oncall?from=2025-12-01&to=2027-01-01")).json()
    assert len(wide) == 2


async def test_override_takes_the_role_and_must_fit_inside(cal):
    maria, elena = await person(cal, "Maria"), await person(cal, "Elena")
    week = (
        await shifts(
            cal,
            person_ids=[maria],
            role="primary",
            starts_at="2026-12-07T09:00:00Z",
            ends_at="2026-12-14T09:00:00Z",
        )
    ).json()[0]
    wed = {
        "person_ids": [elena],
        "role": "secondary",
        "override_of": week["id"],
        "starts_at": "2026-12-09T09:00:00Z",
        "ends_at": "2026-12-10T09:00:00Z",
    }
    made = await shifts(cal, **wed)
    assert made.status_code == 200, made.text
    over = made.json()[0]
    assert (over["role"], over["override_of"], over["name"]) == ("primary", week["id"], "Elena")

    async def code(**change):
        return (await shifts(cal, **{**wed, **change})).json()["detail"]["code"]

    assert await code(ends_at="2026-12-15T09:00:00Z") == "outside_shift"
    assert await code(person_ids=[maria]) == "same_person"
    assert await code(override_of=over["id"]) == "nested_override"
    assert (await shifts(cal, **{**wed, "person_ids": [elena, maria]})).status_code == 422
    # Moving the week past its override is refused; a role change carries to the override.
    narrow = {
        "person_id": maria,
        "starts_at": "2026-12-10T09:00:00Z",
        "ends_at": "2026-12-14T09:00:00Z",
    }
    moved = await cal.client.put(f"{API}/oncall/{week['id']}", json=narrow)
    assert moved.json()["detail"]["code"] == "overrides_outside"
    to_elena = {**narrow, "person_id": elena, "starts_at": "2026-12-07T09:00:00Z"}
    selfish = await cal.client.put(f"{API}/oncall/{week['id']}", json=to_elena)
    assert selfish.json()["detail"]["code"] == "same_person"
    same = {**narrow, "starts_at": "2026-12-07T09:00:00Z", "role": "secondary"}
    assert (await cal.client.put(f"{API}/oncall/{week['id']}", json=same)).status_code == 200
    rows = (await cal.client.get(f"{API}/oncall")).json()
    assert {r["role"] for r in rows} == {"secondary"}
    # Removing the week removes its override too.
    await cal.client.delete(f"{API}/oncall/{week['id']}")
    assert (await cal.client.get(f"{API}/oncall")).json() == []


async def test_people_api(cal):
    ana = await person(cal, "Ana", email="ana@example.test", phone="+40 700 000 001", is_me=True)
    dan = await person(cal, "Dan", pager="dan-pager", role="DBA")
    taken = await cal.client.post(f"{API}/people", json={"name": " ana "})
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "name_taken"
    bad = await cal.client.post(f"{API}/people", json={"name": "X", "email": "not an email"})
    assert bad.status_code == 422
    # Exactly one Me: marking Dan clears Ana; Me is listed first.
    await cal.client.put(f"{API}/people/{dan}", json={"name": "Dan", "role": "DBA", "is_me": True})
    listed = (await cal.client.get(f"{API}/people")).json()
    assert [(p["name"], p["is_me"]) for p in listed] == [("Dan", True), ("Ana", False)]
    assert listed[1]["email"] == "ana@example.test"
    # Renaming carries to the shifts' names.
    await shifts(
        cal, person_ids=[ana], starts_at="2026-12-01T09:00:00Z", ends_at="2026-12-03T09:00:00Z"
    )
    await cal.client.put(f"{API}/people/{ana}", json={"name": "Ana Pop"})
    assert (await cal.client.get(f"{API}/oncall")).json()[0]["name"] == "Ana Pop"
    # A shift still running (now is 2 Dec 10:00) blocks removal; once past, the shift keeps its name.
    refused = await cal.client.delete(f"{API}/people/{ana}")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "in_use"
    shift = (await cal.client.get(f"{API}/oncall")).json()[0]
    await cal.client.put(
        f"{API}/oncall/{shift['id']}",
        json={
            "person_id": ana,
            "starts_at": "2026-11-30T09:00:00Z",
            "ends_at": "2026-12-01T09:00:00Z",
        },
    )
    assert (await cal.client.delete(f"{API}/people/{ana}")).status_code == 204
    kept = (await cal.client.get(f"{API}/oncall")).json()[0]
    assert (kept["name"], kept["person_id"]) == ("Ana Pop", None)
    audits = [a for a in cal.hub.audits if a["action"].startswith("calendar_person_")]
    assert audits and all("example.test" not in str(a) and "+40" not in str(a) for a in audits)


async def test_pto_belongs_to_me_and_blocks_removing_me(cal):
    body = {
        "kind": "vacation",
        "start_date": "2026-12-24",
        "end_date": "2026-12-31",
        "note": "SECRET",
    }
    no_me = await cal.client.post(f"{API}/pto", json=body)
    assert no_me.status_code == 422 and no_me.json()["detail"]["code"] == "no_me"
    me = await person(cal, "Me Myself", is_me=True)
    made = (await cal.client.post(f"{API}/pto", json=body)).json()
    assert (made["person_id"], made["kind"], made["end_date"]) == (me, "vacation", "2026-12-31")
    backwards = {**body, "end_date": "2026-12-20"}
    assert (await cal.client.post(f"{API}/pto", json=backwards)).status_code == 422
    changed = await cal.client.put(f"{API}/pto/{made['id']}", json={**body, "kind": "sick"})
    assert changed.json()["kind"] == "sick"
    # Me moves with the days off; nobody can stop being Me without someone else taking it.
    other = await person(cal, "Other", is_me=True)
    assert [p["person_id"] for p in (await cal.client.get(f"{API}/pto")).json()] == [other]
    unmark = await cal.client.put(f"{API}/people/{other}", json={"name": "Other"})
    assert unmark.json()["detail"]["code"] == "keep_me"
    assert (await cal.client.delete(f"{API}/people/{me}")).status_code == 204
    assert (await cal.client.delete(f"{API}/people/{other}")).json()["detail"]["code"] == "in_use"
    assert (await cal.client.delete(f"{API}/pto/{made['id']}")).status_code == 204
    assert (await cal.client.get(f"{API}/pto")).json() == []
    audits = [a for a in cal.hub.audits if a["action"].startswith("calendar_pto_")]
    assert len(audits) == 3 and all("SECRET" not in str(a) for a in audits)


async def test_settings_start_empty_and_are_checked(cal):
    # No invented allowance (work-R7): empty until the person sets it.
    assert (await cal.client.get(f"{API}/oncall-settings")).json() == {
        "handover": "09:00",
        "pto_days": None,
        "national_days": None,
    }
    saved = await cal.client.put(
        f"{API}/oncall-settings", json={"handover": "08:30", "pto_days": 21, "national_days": 12}
    )
    assert saved.json() == {"handover": "08:30", "pto_days": 21, "national_days": 12}
    assert (await cal.client.get(f"{API}/oncall-settings")).json()["handover"] == "08:30"
    bad = await cal.client.put(f"{API}/oncall-settings", json={"handover": "25:00", "pto_days": 21})
    assert bad.status_code == 422


def test_old_shifts_are_kept_and_linked_to_people(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, CALENDAR_CHAIN, "c0004")
        old = (("Ana", 7), ("Dan", 14), ("Ana", 21), ("ana ", 1), ("  ", 2))
        for i, (name, day) in enumerate(old):
            conn.execute(
                text(
                    "INSERT INTO calendar_shifts (id, name, starts_at, ends_at, added_at) "
                    "VALUES (:id, :name, :s, :e, '2026-11-01 10:00:00')"
                ),
                {
                    "id": f"o_{i}",
                    "name": name,
                    "s": f"2026-12-{day:02} 08:00:00",
                    "e": f"2026-12-{day + 7:02} 08:00:00",
                },
            )
        upgrade_chain(conn, CALENDAR_CHAIN)
        people = dict(conn.execute(text("SELECT name, id FROM calendar_people")).all())
        rows = conn.execute(
            text("SELECT id, name, person_id, role, override_of FROM calendar_shifts ORDER BY id")
        ).all()
        contact = conn.execute(text("SELECT email, phone, pager, is_me FROM calendar_people")).all()
    assert sorted(people) == ["Ana", "Dan", "Unknown"]
    assert [tuple(r) for r in rows] == [
        ("o_0", "Ana", people["Ana"], "primary", None),
        ("o_1", "Dan", people["Dan"], "primary", None),
        ("o_2", "Ana", people["Ana"], "primary", None),
        ("o_3", "Ana", people["Ana"], "primary", None),
        ("o_4", "Unknown", people["Unknown"], "primary", None),
    ]
    assert set(contact) == {("", "", "", 0)}


def test_national_days_setting_is_not_invented_and_old_data_kept(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, CALENDAR_CHAIN, "c0005")
        conn.execute(text("INSERT INTO calendar_settings (key, value) VALUES ('pto_days', '21')"))
        conn.execute(
            text(
                "INSERT INTO calendar_pto (id, person_id, kind, start_date, end_date, note, added_at) "
                "VALUES ('p1', 'x', 'sick', '2026-12-01', '2026-12-02', '', '2026-11-01 10:00:00')"
            )
        )
        upgrade_chain(conn, CALENDAR_CHAIN)
        settings = dict(conn.execute(text("SELECT key, value FROM calendar_settings")).all())
        kinds = conn.execute(text("SELECT kind FROM calendar_pto")).all()
    assert settings == {"pto_days": "21"}
    assert [tuple(k) for k in kinds] == [("sick",)]


async def test_national_day_is_a_pto_kind(cal):
    me = (await cal.client.post(f"{API}/people", json={"name": "Me", "is_me": True})).json()["id"]
    body = {"kind": "national", "start_date": "2026-12-01", "end_date": "2026-12-01", "note": ""}
    made = await cal.client.post(f"{API}/pto", json=body)
    assert made.status_code == 200 and made.json()["kind"] == "national" and me


async def test_overlapping_days_off_are_refused_and_named(cal):
    await person(cal, "Me", is_me=True)

    def body(kind, start, end):
        return {"kind": kind, "start_date": start, "end_date": end, "note": ""}

    first = (
        await cal.client.post(f"{API}/pto", json=body("vacation", "2026-12-07", "2026-12-11"))
    ).json()
    clash = await cal.client.post(f"{API}/pto", json=body("national", "2026-12-10", "2026-12-14"))
    assert clash.status_code == 422 and clash.json()["detail"]["code"] == "pto_overlap"
    assert "Thu 10 and Fri 11 Dec" in clash.json()["detail"]["message"]
    # touching days are fine, and a row may be edited inside its own span
    assert (
        await cal.client.post(f"{API}/pto", json=body("national", "2026-12-12", "2026-12-14"))
    ).status_code == 200
    assert (
        await cal.client.put(
            f"{API}/pto/{first['id']}", json=body("sick", "2026-12-08", "2026-12-11")
        )
    ).status_code == 200
    stretched = await cal.client.put(
        f"{API}/pto/{first['id']}", json=body("sick", "2026-12-08", "2026-12-12")
    )
    assert stretched.status_code == 422 and "Sat 12 Dec" in stretched.json()["detail"]["message"]
    assert len((await cal.client.get(f"{API}/pto")).json()) == 2


def test_day_names_name_each_month_and_keep_gaps() -> None:
    from datetime import date

    from omnikrux.calendar.oncall import day_names

    assert day_names([date(2026, 12, 10), date(2026, 12, 11)]) == "Thu 10 and Fri 11 Dec"
    assert day_names([date(2026, 11, 30), date(2026, 12, 1)]) == "Mon 30 Nov and Tue 1 Dec"
    assert day_names([date(2026, 12, d) for d in range(7, 12)]) == "Mon 7 Dec to Fri 11 Dec"


def test_a_stored_national_days_number_survives_the_empty_migration(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'had.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, CALENDAR_CHAIN, "c0005")
        conn.execute(
            text("INSERT INTO calendar_settings (key, value) VALUES ('national_days', '10')")
        )
        upgrade_chain(conn, CALENDAR_CHAIN)
        settings = dict(conn.execute(text("SELECT key, value FROM calendar_settings")).all())
    assert settings == {"national_days": "10"}


async def test_two_requests_at_once_make_one_person(cal):
    body = {"name": "Twin", "email": "twin@example.test"}
    first, second = await asyncio.gather(
        cal.client.post(f"{API}/people", json=body), cal.client.post(f"{API}/people", json=body)
    )
    assert sorted([first.status_code, second.status_code]) == [200, 409]
    assert len((await cal.client.get(f"{API}/people")).json()) == 1


async def test_two_adds_at_once_cannot_overlap(cal, monkeypatch):
    checked = oncall.refuse_overlap

    async def slow(*args):
        await checked(*args)
        await asyncio.sleep(0.3)  # the other request gets its turn between check and save

    monkeypatch.setattr(oncall, "refuse_overlap", slow)
    await person(cal, "Me Myself", is_me=True)
    body = {"kind": "vacation", "start_date": "2027-02-01", "end_date": "2027-02-05"}
    both = await asyncio.gather(*(cal.client.post(f"{API}/pto", json=body) for _ in range(2)))
    assert sorted(r.status_code for r in both) == [200, 422], [r.text for r in both]
