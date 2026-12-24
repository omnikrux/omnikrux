"""X171: the assistant's plan steps for Compliance change nothing, run the write route's checks,
need the write route's role; the answer's `apply` is a body the write route takes."""

from datetime import timedelta

from sqlalchemy import inspect, text

from tests.compliance.test_checks import FRESH
from tests.compliance.test_process import facts_are, today

API = "/api/compliance"


async def _state(comp) -> dict:
    async with comp.app.state.sessionmaker() as session:
        conn = await session.connection()
        names = await conn.run_sync(lambda c: sorted(inspect(c).get_table_names()))
        rows = {n: (await conn.execute(text(f'select * from "{n}"'))).fetchall() for n in names}
    return {"rows": rows, "audits": len(comp.hub.audit)}


async def _plan(client, path, body=None, status=200):
    answer = await client.post(f"{API}{path}", json=body or {})
    assert answer.status_code == status, answer.text
    return answer.json()


async def test_scan_task_and_risk_plans_write_nothing_and_apply_through_the_write_route(
    comp, app_for
):
    facts_are(comp, FRESH)
    admin, operator = await app_for(), await app_for("operator")
    await admin.post(f"{API}/scans")
    before = await _state(comp)
    due = (today() + timedelta(days=7)).isoformat()
    end = (today() + timedelta(days=90)).isoformat()

    assert (await _plan(admin, "/scans/plan"))["kind"] == "scan_start"
    task = await _plan(operator, "/tasks/plan", {"check": "H12", "owner_id": "u-bob", "due": due})
    assert task["after"]["owner"] == "Bob Builder" and task["apply"]["owner_id"] == "u-bob"
    # every problem at once, in the plan step
    bad = await _plan(
        operator, "/tasks/plan", {"check": "H12", "owner_id": "u-zed", "due": "2020-01-01"}
    )
    assert len(bad["blocked"]) == 2
    assert await _plan(operator, "/tasks/plan", {"check": "H12", "x": 1}, 422)
    body = {"check": "H13", "reason": "Backups start with B1.", "owner_id": "u-bob", "expires": end}
    risk = await _plan(admin, "/risks/plan", body)
    assert risk["warnings"] and risk["after"]["state"] == f"accepted until {end}"
    for worse in ({"reason": " "}, {"expires": today().isoformat()}, {"owner_id": "u-zed"}):
        assert (await _plan(admin, "/risks/plan", body | worse))["blocked"], worse
    assert await _state(comp) == before

    made = await operator.post(f"{API}/tasks", json=task["apply"])
    assert made.status_code == 200
    accepted = await admin.post(f"{API}/risks", json=risk["apply"])
    assert accepted.status_code == 200
    ended = await _plan(admin, f"/risks/{accepted.json()['id']}/end/plan")
    assert ended["after"]["state"] == "ended"
    change = await _plan(
        operator, f"/tasks/{made.json()['id']}/plan", {"owner_id": "u-ada", "due": end}
    )
    assert change["before"]["owner"] == "Bob Builder" and change["after"]["owner"] == "Ada Admin"
    patched = await operator.patch(f"{API}/tasks/{made.json()['id']}", json=change["apply"])
    assert patched.status_code == 200 and patched.json()["owner"] == "Ada Admin"
    assert (await _plan(operator, f"/tasks/{made.json()['id']}/plan", {"owner_id": "u-ada"}))[
        "blocked"
    ]


async def test_a_person_who_may_not_write_is_refused(comp, app_for):
    facts_are(comp, FRESH)
    await (await app_for()).post(f"{API}/scans")
    viewer, operator = await app_for("viewer"), await app_for("operator")
    for client, path, body, status in (
        (viewer, "/tasks/plan", {"check": "H12"}, 403),
        (viewer, "/records/risk/plan", {"fields": {}}, 403),
        (operator, "/scans/plan", {}, 403),
        (operator, "/risks/plan", {"check": "H13"}, 403),
        (operator, "/policies/plan", {"draft": "x", "title": "T", "controls": ["GOV-1"]}, 403),
    ):
        assert (await client.post(f"{API}{path}", json=body)).status_code == status, path


async def test_record_and_policy_plans(comp, app_for):
    admin, operator = await app_for(), await app_for("operator")
    kinds = {k["id"]: k for k in (await admin.get(f"{API}/record-kinds")).json()}
    assert "audit-period" in kinds
    fields = {
        "title": "Leaked laptop",
        "date": "2026-12-01",
        "owner": "Ada",
        "severity": "high",
        "status": "open",
    }
    before = await _state(comp)
    new = await _plan(operator, "/records/incident/plan", {"fields": fields})
    assert new["target"]["name"] == "Leaked laptop"
    assert (await _plan(operator, "/records/incident/plan", {"fields": {"title": "x"}}))["blocked"]
    assert await _plan(operator, "/records/audit-period/plan", {"fields": {}}, 422)
    assert await _state(comp) == before

    made = await operator.post(f"{API}/records/incident", json=new["apply"])
    assert made.status_code == 201
    save = await _plan(
        operator, f"/records/incident/{made.json()['id']}/plan", {"fields": {"status": "closed"}}
    )
    assert [c["path"] for c in save["changes"]] == ["Status"]
    assert (
        await operator.put(f"{API}/records/incident/{made.json()['id']}", json=save["apply"])
    ).status_code == 200

    policy = (await admin.get(f"{API}/policies")).json()["policies"][0]
    plan = await _plan(
        operator, f"/policies/{policy['id']}/plan", {"draft": "New text", "stamp": policy["stamp"]}
    )
    assert "published" in plan["affects"]["shown"] and plan["after"]["draft"] == "New text"
    assert (
        await operator.put(f"{API}/policies/{policy['id']}", json=plan["apply"])
    ).status_code == 200
    assert await _plan(operator, f"/policies/{policy['id']}/plan", {"controls": ["GOV-1"]}, 403)
    assert (await _plan(admin, f"/policies/{policy['id']}/plan", {"controls": ["GOV-1"]}))[
        "blocked"
    ]
    own = await _plan(
        admin, "/policies/plan", {"title": "Mine", "draft": "Text", "controls": ["GOV-1"]}
    )
    created = await admin.post(f"{API}/policies", json=own["apply"])
    assert created.status_code == 201
    relink = await _plan(
        admin, f"/policies/{created.json()['id']}/plan", {"controls": ["GOV-1", "ACC-1"]}
    )
    assert len(relink["after"]["controls"]) == 2
