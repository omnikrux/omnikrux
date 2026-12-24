"""X171: the assistant's plan steps for Security change nothing, run the write route's checks,
need the write route's role; the answer's `apply` is a body the write route takes."""

from datetime import timedelta

from sqlalchemy import inspect, text

from omnikrux.secops.detections import rules as R
from tests.secops.test_evidence import NOW, detection, finding
from tests.secops.test_exposure import downloads, ingress, service, setup, workload  # noqa: F401

API = "/api/secops"


async def _state(sec) -> dict:
    async with sec.app.state.sessionmaker() as session:
        conn = await session.connection()
        names = await conn.run_sync(lambda c: sorted(inspect(c).get_table_names()))
        rows = {n: (await conn.execute(text(f'select * from "{n}"'))).fetchall() for n in names}
    return {"rows": rows, "audits": len(sec.hub.audit)}


async def _plan(client, path, body=None, status=200):
    answer = await client.post(f"{API}{path}", json=body or {})
    assert answer.status_code == status, answer.text
    return answer.json()


async def _seed(sec, *rows):
    async with sec.app.state.sessionmaker() as session:
        session.add_all(rows)
        await session.commit()


def _in(days: int) -> str:
    return (NOW.date() + timedelta(days=days)).isoformat()


async def test_finding_plans_write_nothing_and_apply_through_the_write_route(sec, app_for):
    await _seed(sec, finding(1, "code", "high"), finding(2, "code", "low", status="accepted"))
    operator = await app_for("operator")
    before = await _state(sec)

    owner = await _plan(operator, "/findings/f1/owner/plan", {"owner_id": "u-bob", "due": _in(5)})
    assert owner["after"]["owner"] == "Bob Builder" and owner["apply"]["owner_id"] == "u-bob"
    only = await _plan(operator, "/findings/f1/owner/plan", {"due": _in(5)})
    assert only["apply"] == {"due": _in(5)}
    bad = await _plan(
        operator, "/findings/f1/owner/plan", {"owner_id": "u-zed", "due": "2020-01-01"}
    )
    assert len(bad["blocked"]) == 2
    assert (await _plan(operator, "/findings/f1/owner/plan", {}))["blocked"]
    assert await _plan(operator, "/findings/nope/owner/plan", {"due": _in(5)}, 404)

    ok = {"reason": "Fixed in the next release.", "until": _in(30)}
    accept = await _plan(operator, "/findings/f1/accept/plan", ok)
    assert accept["warnings"] and "no longer shown as open" in accept["affects"]["shown"]
    worse = await _plan(operator, "/findings/f2/accept/plan", {"reason": " ", "until": _in(900)})
    assert len(worse["blocked"]) == 3  # the reason, the date and a finding that is not open
    assert await _plan(operator, "/findings/f1/accept/plan", {"until": _in(3)}, 422)
    assert (await _plan(operator, "/findings/f1/reopen/plan"))["blocked"]
    assert (await _plan(operator, "/findings/f2/reopen/plan"))["after"] == {"status": "open"}
    assert await _state(sec) == before

    assert (await operator.patch(f"{API}/findings/f1", json=owner["apply"])).status_code == 200
    got = await operator.post(f"{API}/findings/f1/accept", json=accept["apply"])
    assert got.status_code == 200 and got.json()["owner"] == "Bob Builder"
    assert (await operator.post(f"{API}/findings/f2/reopen")).status_code == 200


async def test_scan_check_and_rule_plans(sec, app_for):
    admin, operator = await app_for(), await app_for("operator")
    rule = next(iter(R.RULES))
    before = await _state(sec)
    assert (await _plan(admin, "/scans/plan", {}))["blocked"]  # nothing connected yet
    assert (await _plan(admin, "/scans/plan", {"repo_id": "nope"}))["blocked"]
    off = await _plan(admin, "/checks/off/plan", {"check": "docker.latest"})
    assert off["after"]["state"] == "off" and off["warnings"]
    assert (await _plan(admin, "/checks/off/plan", {"check": "nope"}))["blocked"]
    on = await _plan(admin, f"/detections/rules/{rule}/plan", {"on": False})
    assert on["after"]["state"] == "off" and on["apply"] == {"on": False}
    assert (await _plan(admin, f"/detections/rules/{rule}/plan", {"on": True}))["blocked"]
    assert await _state(sec) == before

    made = await admin.post(f"{API}/checks/off", json=off["apply"])
    assert made.status_code == 201
    assert (await _plan(admin, "/checks/off/plan", {"check": "docker.latest"}))["blocked"]
    back = await _plan(admin, f"/checks/off/{made.json()['id']}/plan")
    assert back["before"]["state"] == "off" and back["after"]["state"] == "on"
    assert (await admin.put(f"{API}/detections/rules/{rule}", json=on["apply"])).status_code == 200
    assert (await _plan(operator, "/scans/plan", {"repo_id": "nope"}))["blocked"]


async def test_detection_and_entry_point_plans(sec, app_for, downloads):  # noqa: F811
    client = await setup(sec, app_for, [workload(), service(), ingress()])
    await _seed(sec, detection(1, "high"))
    entry = (await client.get(f"{API}/exposure")).json()["entry_points"][0]
    before = await _state(sec)

    state = await _plan(client, "/detections/d1/state/plan", {"state": "dismissed"})
    assert state["before"] == {"state": "new"} and state["apply"] == {"state": "dismissed"}
    assert (await _plan(client, "/detections/d1/state/plan", {"state": "new"}))["blocked"]
    assert await _plan(client, "/detections/d1/state/plan", {"state": "x"}, 422)
    public = await _plan(client, f"/exposure/{entry['id']}/public/plan", {"reason": "docs site"})
    assert public["warnings"] and public["target"]["name"] == entry["address"]
    assert (await _plan(client, f"/exposure/{entry['id']}/public/plan", {"reason": " "}))["blocked"]
    assert (await _plan(client, "/exposure/nope/public/plan", {"reason": "x"}))["blocked"]
    assert await _plan(client, f"/exposure/{entry['id']}/public/undo/plan", status=404)
    assert await _state(sec) == before

    assert (await client.post(f"{API}/detections/d1/state", json=state["apply"])).status_code == 200
    assert (
        await client.post(f"{API}/exposure/{entry['id']}/public", json=public["apply"])
    ).status_code == 200
    undo = await _plan(client, f"/exposure/{entry['id']}/public/undo/plan")
    assert undo["before"] == {"public": "docs site"}
    assert (await client.delete(f"{API}/exposure/{entry['id']}/public")).status_code == 204


async def test_a_person_who_may_not_write_is_refused(sec, app_for):
    await _seed(sec, finding(1, "code", "high"))
    viewer, operator = await app_for("viewer"), await app_for("operator")
    rule = next(iter(R.RULES))
    for client, path, body, status in (
        (viewer, "/scans/plan", {}, 403),
        (viewer, "/findings/f1/owner/plan", {"due": _in(5)}, 403),
        (viewer, "/findings/f1/accept/plan", {"reason": "r", "until": _in(5)}, 403),
        (viewer, "/detections/d1/state/plan", {"state": "looked"}, 403),
        (viewer, "/exposure/e1/public/plan", {"reason": "r"}, 403),
        (operator, "/checks/off/plan", {"check": "docker.latest"}, 403),
        (operator, "/checks/off/off1/plan", {}, 403),
        (operator, f"/detections/rules/{rule}/plan", {"on": False}, 403),
    ):
        assert (await client.post(f"{API}{path}", json=body)).status_code == status, path
