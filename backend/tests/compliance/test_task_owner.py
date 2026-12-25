"""Task owners are people picked by id (X158), old typed owners are matched once, and one task
can be read and changed on its own."""

from datetime import timedelta

from omnikrux.compliance.models import Task
from tests.compliance.test_checks import FRESH
from tests.compliance.test_process import facts_are, today

API = "/api/compliance"


async def make(comp, app_for, **body):
    facts_are(comp, FRESH)
    await (await app_for()).post(f"{API}/scans")
    return await (await app_for("operator")).post(f"{API}/tasks", json={"check": "H12"} | body)


async def test_the_owner_is_a_person_by_id_and_the_server_writes_the_name(comp, app_for):
    made = await make(comp, app_for, owner_id="u-bob")
    assert made.status_code == 200, made.text
    assert made.json()["owner"] == "Bob Builder" and made.json()["owner_id"] == "u-bob"


async def test_an_unknown_owner_is_refused_and_nobody_is_allowed(comp, app_for):
    refused = await make(comp, app_for, owner_id="u-nobody")
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "unknown_owner"
    free = await make(comp, app_for)
    assert free.status_code == 200 and free.json()["owner_id"] is None


async def test_when_people_cannot_be_read_nothing_is_changed(comp, app_for):
    comp.hub.team_down = True
    down = await make(comp, app_for, owner_id="u-bob")
    assert down.status_code == 503


async def test_an_old_text_owner_is_matched_once_when_exactly_one_person_fits(comp, app_for):
    async with comp.app.state.sessionmaker() as s:
        s.add_all([
            Task(id="a", check_id="H1", title="A", owner="bob@example.com", created_by="x"),
            Task(id="b", check_id="H1", title="B", owner="Bob Builder", created_by="x"),  # two people
            Task(id="c", check_id="H1", title="C", owner="Platform", created_by="x"),
        ])  # fmt: skip
        await s.commit()
    admin = await app_for()
    for id, owner_id, owner in [("a", "u-bob", "Bob Builder"), ("b", None, "Bob Builder"),
                                ("c", None, "Platform")]:  # fmt: skip
        t = (await admin.get(f"{API}/tasks/{id}")).json()["task"]
        assert (t["owner_id"], t["owner"]) == (owner_id, owner), id


async def test_the_task_page_for_owner_manager_and_stranger(comp, app_for):
    made = (await make(comp, app_for, owner_id="u-ada")).json()
    url = f"{API}/tasks/{made['id']}"
    mine = await (await app_for("member", person="u-ada", email="ada@example.com")).get(url)
    assert mine.status_code == 200 and mine.json()["task"]["owner"] == "Ada Admin"
    assert mine.json()["controls"] and mine.json()["issue"]["fix"]
    manager = await (await app_for("viewer", person="u-zed")).get(url)
    assert manager.status_code == 200
    stranger = await (await app_for("member", person="u-zed", email="zed@example.com")).get(url)
    assert stranger.status_code == 404
    assert (await (await app_for(None)).get(url)).status_code in (403, 404)


async def test_a_task_changes_with_the_version_and_only_for_an_operator(comp, app_for):
    made = (await make(comp, app_for)).json()
    url = f"{API}/tasks/{made['id']}"
    op = await app_for("operator")
    seen = (await op.get(url)).json()["task"]
    due = (today() + timedelta(days=5)).isoformat()
    done = await op.patch(url, json={"owner_id": "u-bob", "due": due, "version": seen["version"]})
    assert (
        done.status_code == 200
        and done.json()["owner"] == "Bob Builder"
        and done.json()["due"] == due
    )
    assert comp.hub.audit[-1]["action"] == "compliance_task_edit"
    stale = await op.patch(url, json={"owner_id": "u-ada", "version": seen["version"]})
    assert stale.status_code == 409
    assert (await (await app_for("viewer")).patch(url, json={"due": due})).status_code == 403
    past = (today() - timedelta(days=3)).isoformat()
    assert (await op.patch(url, json={"due": past})).status_code == 422


async def test_risks_and_policies_are_matched_each_on_their_own(comp, app_for):
    from datetime import date

    from omnikrux.compliance.models import Policy, Risk

    async with comp.app.state.sessionmaker() as s:
        s.add_all([
            Task(id="t", check_id="H1", title="T", owner="bob@example.com", created_by="x"),
            Risk(id="r", check_id="H1", title="R", reason="r", owner="bob@example.com",
                 expires=date(2030, 1, 1), created_by="x"),
            Policy(id="p1", draft="d", updated_by="x", owner="bob@example.com"),
        ])  # fmt: skip
        await s.commit()
    admin = await app_for()
    await admin.get(f"{API}/tasks")  # the tasks table is matched first and must not stop the rest
    await admin.get(f"{API}/process")
    await admin.get(f"{API}/policies")
    async with comp.app.state.sessionmaker() as s:
        assert (await s.get(Risk, "r")).owner_id == "u-bob"
        assert (await s.get(Policy, "p1")).owner_id == "u-bob"


async def test_a_control_is_given_to_someone_with_a_task_of_its_own(comp, app_for):
    op = await app_for("operator")
    body = {"check": "GOV-1", "owner_id": "u-ada"}
    viewer = await app_for("viewer")
    assert (await viewer.post(f"{API}/tasks", json=body)).status_code == 403
    made = await op.post(f"{API}/tasks", json=body)  # no scan is needed for a control
    assert made.status_code == 200, made.text
    assert made.json()["check"] == "GOV-1" and made.json()["title"] == "Security policy"
    assert (await op.post(f"{API}/tasks", json=body)).status_code == 409  # one open task each
    assert (await op.post(f"{API}/tasks", json={"check": "NO-1"})).status_code == 404

    [shown] = (await viewer.get(f"{API}/process")).json()["control_tasks"]
    assert shown["owner"] == "Ada Admin" and shown["version"]
    read = (await op.get(f"{API}/tasks/{shown['id']}")).json()
    assert read["control"] and read["issue"] is None
    assert [c["id"] for c in read["controls"]] == ["GOV-1"]

    # no scan closes it: an Admin does, saying what was done
    await (await app_for()).post(f"{API}/scans")
    admin = await app_for()
    done = await admin.post(f"{API}/tasks/{shown['id']}/attest", json={"note": "approved"})
    assert done.status_code == 200, done.text
    assert (await viewer.get(f"{API}/process")).json()["control_tasks"] == []
