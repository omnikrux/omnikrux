"""X45: what each role may do in Calendar, and that a person sees only the accounts they may use."""

from tests.calendar.test_events import RANGE, cal_two  # noqa: F401 (fixture)
from tests.signin import as_person


async def test_each_role_reaches_only_its_part(cal):
    client = cal.client
    get = lambda role: client.get("/api/calendar/zone", headers=as_person("calendar", role))
    assert (await get("viewer")).status_code == 200
    assert (await get("auditor")).status_code == 200
    assert (await get("member")).status_code == 403
    viewer, op = as_person("calendar", "viewer"), as_person("calendar", "operator")
    made = await client.post("/api/calendar/events", json={}, headers=viewer)
    assert made.json()["detail"]["code"] == "forbidden"
    assert (await client.post("/api/calendar/events", json={}, headers=op)).status_code == 422
    zone = {"zone": "Europe/Bucharest", "explicit": True}
    assert (await client.put("/api/calendar/zone", json=zone, headers=op)).status_code == 403
    admin = as_person("calendar", "admin")
    assert (await client.put("/api/calendar/zone", json=zone, headers=admin)).status_code == 200


async def test_events_of_an_account_not_shared_with_you_are_not_shown(cal_two):  # noqa: F811
    cal_two.hub.reach["acc_g"] = {"u-ana"}
    ana, bo = as_person("calendar", "viewer", "u-ana"), as_person("calendar", "viewer", "u-bo")
    seen = lambda body: {e["key"].split("/")[0] for e in body["events"]}
    assert seen((await cal_two.client.get(RANGE, headers=ana)).json()) == {"acc_g", "acc_m"}
    assert seen((await cal_two.client.get(RANGE, headers=bo)).json()) == {"acc_m"}


async def test_notes_on_an_event_follow_its_account(cal_two):  # noqa: F811
    cal_two.hub.reach["acc_g"] = {"u-ana"}
    key = "acc_g/ops/standup_20261202T093000Z"
    ana, bo = as_person("calendar", "operator", "u-ana"), as_person("calendar", "operator", "u-bo")
    note = {"kind": "event", "key": key, "text": "Ana's private note"}
    assert (
        await cal_two.client.put("/api/calendar/notes", json=note, headers=ana)
    ).status_code == 200
    read = {"kind": "event", "key": key}
    got = await cal_two.client.get("/api/calendar/notes", params=read, headers=ana)
    assert got.json()["text"] == "Ana's private note"
    assert (
        await cal_two.client.get("/api/calendar/notes", params=read, headers=bo)
    ).status_code == 404
    overwrite = await cal_two.client.put(
        "/api/calendar/notes", json=note | {"text": ""}, headers=bo
    )
    assert overwrite.status_code == 404
