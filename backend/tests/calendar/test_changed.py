"""X150b: a save never silently replaces what someone else saved (stamp.py, one form at a time)."""

import asyncio

API = "/api/calendar"
CHECKLIST = {
    "title": "Weekly backup check",
    "steps": [{"text": "Look"}],
    "schedule": {"every": "week", "day": 0, "due_after_days": 2},
}
WINDOW = {
    "kind": "code_freeze",
    "title": "Holiday",
    "start_date": "2026-12-21",
    "end_date": "2027-01-03",
}
SHIFT = {"person_ids": [], "starts_at": "2026-12-08T09:00:00Z", "ends_at": "2026-12-09T09:00:00Z"}


async def two_savers(cal, url, made, first, second):
    """The first saver wins; the second, who opened the same version, gets 409 and writes nothing."""
    version = made["version"]
    one = await cal.client.put(url, json={**first, "version": version})
    assert one.status_code == 200, one.text
    two = await cal.client.put(url, json={**second, "version": version})
    assert two.status_code == 409 and two.json()["detail"]["code"] == "changed"
    # the second one starts again from the saved one and then saves
    again = await cal.client.put(url, json={**second, "version": one.json()["version"]})
    assert again.status_code == 200
    return one.json(), again.json()


async def test_checklist_two_savers(cal):
    made = (await cal.client.post(f"{API}/checklists", json=CHECKLIST)).json()
    url = f"{API}/checklists/{made['id']}"
    first, _ = await two_savers(
        cal, url, made, {**CHECKLIST, "title": "Renamed"}, {**CHECKLIST, "steps": [{"text": "B"}]}
    )
    assert first["title"] == "Renamed"
    # a save with no version still works (scripts)
    assert (await cal.client.put(url, json=CHECKLIST)).status_code == 200


async def test_window_two_savers(cal):
    made = (await cal.client.post(f"{API}/windows", json=WINDOW)).json()
    await two_savers(
        cal,
        f"{API}/windows/{made['id']}",
        made,
        {**WINDOW, "title": "Winter"},
        {**WINDOW, "notes": "mine"},
    )


async def test_person_pto_shift_two_savers(cal):
    ana = (await cal.client.post(f"{API}/people", json={"name": "Ana"})).json()
    first, _ = await two_savers(
        cal, f"{API}/people/{ana['id']}", ana, {"name": "Ana P"}, {"name": "Ana", "role": "DBA"}
    )
    assert first["name"] == "Ana P"
    me = (await cal.client.post(f"{API}/people", json={"name": "Me", "is_me": True})).json()
    pto_body = {"kind": "vacation", "start_date": "2026-12-20", "end_date": "2026-12-31"}
    pto = (await cal.client.post(f"{API}/pto", json=pto_body)).json()
    assert pto["person_id"] == me["id"]
    await two_savers(
        cal, f"{API}/pto/{pto['id']}", pto, {**pto_body, "kind": "sick"}, {**pto_body, "note": "x"}
    )
    shift = (
        await cal.client.post(f"{API}/oncall", json={**SHIFT, "person_ids": [ana["id"]]})
    ).json()[0]
    span = {"person_id": ana["id"], "starts_at": SHIFT["starts_at"], "ends_at": SHIFT["ends_at"]}
    await two_savers(
        cal,
        f"{API}/oncall/{shift['id']}",
        shift,
        {**span, "ends_at": "2026-12-10T09:00:00Z"},
        {**span, "role": "secondary"},
    )


async def test_settings_save_only_what_changed(cal):
    url = f"{API}/oncall-settings"
    await cal.client.put(url, json={"handover": "10:30"})
    # a stale form that only changed the paid days cannot put the handover back
    await cal.client.put(url, json={"pto_days": 26})
    got = (await cal.client.get(url)).json()
    assert (got["handover"], got["pto_days"]) == ("10:30", 26)
    full = {"handover": "08:00", "pto_days": 20, "national_days": 12}
    assert (await cal.client.put(url, json=full)).json()["handover"] == "08:00"


async def test_note_two_savers(cal):
    body = {"kind": "day", "key": "2026-12-02"}
    start = (await cal.client.get(f"{API}/notes", params=body)).json()
    one = await cal.client.put(
        f"{API}/notes", json={**body, "text": "A", "version": start["version"]}
    )
    two = await cal.client.put(
        f"{API}/notes", json={**body, "text": "B", "version": start["version"]}
    )
    assert one.status_code == 200 and two.status_code == 409
    assert (await cal.client.get(f"{API}/notes", params=body)).json()["text"] == "A"
    over = await cal.client.put(
        f"{API}/notes", json={**body, "text": "B", "version": one.json()["version"]}
    )
    assert over.status_code == 200


async def test_columns_two_savers(cal):
    columns = (await cal.client.get(f"{API}/columns")).json()
    version = columns[0]["version"]
    body = [{"key": c["key"], "name": c["name"]} for c in columns]
    renamed = [{**body[0], "name": "Inbox"}, *body[1:]]
    one = await cal.client.put(f"{API}/columns", json={"columns": renamed, "version": version})
    two = await cal.client.put(f"{API}/columns", json={"columns": body, "version": version})
    assert one.status_code == 200 and two.status_code == 409
    assert (await cal.client.get(f"{API}/columns")).json()[0]["name"] == "Inbox"


async def test_simultaneous_savers_one_wins(cal):
    made = (await cal.client.post(f"{API}/checklists", json=CHECKLIST)).json()
    url = f"{API}/checklists/{made['id']}"
    answers = await asyncio.gather(
        *(
            cal.client.put(url, json={**CHECKLIST, "title": name, "version": made["version"]})
            for name in ("One", "Two", "Three")
        )
    )
    assert sorted(a.status_code for a in answers) == [200, 409, 409]
