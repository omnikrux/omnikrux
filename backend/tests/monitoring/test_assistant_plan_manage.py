"""X168's plan steps: each is a dry run (the database is the same before and after), runs the write
route's checks, and needs the write route's role."""

import pytest

from omnikrux.monitoring import roles
from omnikrux.monitoring.router import router
from tests.monitoring.test_assistant_pack import API, _rule, _silence, _state
from tests.monitoring.test_dashboards_api import DASHBOARDS, add_group, create, doc


async def _all_state(http, app) -> dict:
    return (await _state(http, app)) | {
        "groups": (await http.get(f"{API}/groups")).json(),
        "projects": (await http.get(f"{API}/projects")).json(),
    }


async def test_dashboard_plans_store_nothing(monitoring_app, linked_project):
    http, app = monitoring_app
    pid = linked_project.project_id
    made = await create(http, pid, doc("Latency"))
    saved = await http.put(
        f"{DASHBOARDS}/{made['id']}", json={"base_version": 1, "spec": doc("Latency", panels=2)}
    )
    assert saved.status_code == 200, saved.text
    before = await _all_state(http, app)

    copy = await http.post(
        f"{DASHBOARDS}/{made['id']}/copy/plan", json={"owner_kind": "project", "owner_id": pid}
    )
    assert copy.status_code == 200, copy.text
    assert copy.json()["kind"] == "dashboard_copy" and copy.json()["target"]["id"] is None

    restore = await http.post(
        f"{DASHBOARDS}/{made['id']}/versions/1/restore/plan", json={"base_version": 2}
    )
    assert restore.status_code == 200, restore.text
    assert restore.json()["kind"] == "dashboard_restore"

    stale = await http.post(
        f"{DASHBOARDS}/{made['id']}/versions/1/restore/plan", json={"base_version": 1}
    )
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "version_conflict"

    delete = await http.post(f"{DASHBOARDS}/{made['id']}/delete/plan", json={"version": 2})
    assert delete.status_code == 200, delete.text
    assert delete.json()["kind"] == "dashboard_delete"
    assert delete.json()["confirm_text"] == "Latency"
    assert delete.json()["apply"] == {"version": 2}
    gone = await http.post(f"{DASHBOARDS}/nope/delete/plan", json={"version": 1})
    assert gone.status_code == 404

    assert await _all_state(http, app) == before


async def test_rule_and_silence_plans_store_nothing(monitoring_app, linked_project):
    http, app = monitoring_app
    pid = linked_project.project_id
    rule = (await http.post(f"{API}/alerts/rules", json=_rule(pid))).json()["rule"]
    silence = await http.post(f"{API}/alerts/silences", json=_silence())
    assert silence.status_code in (200, 201), silence.text
    sid = silence.json().get("id") or silence.json()["silence"]["id"]
    before = await _all_state(http, app)

    pause = await http.post(f"{API}/alerts/rules/{rule['id']}/pause/plan", json={})
    assert pause.status_code == 200, pause.text
    assert pause.json()["kind"] == "alert_rule_pause" and not pause.json().get("blocked")
    resume = await http.post(f"{API}/alerts/rules/{rule['id']}/resume/plan", json={})
    assert resume.status_code == 200, resume.text
    assert resume.json().get("blocked")  # it is not paused
    delete = await http.post(f"{API}/alerts/rules/{rule['id']}/delete/plan", json={})
    assert delete.status_code == 200, delete.text
    assert delete.json()["confirm_text"] == rule["name"]
    assert "token" in delete.json()["apply"]
    end = await http.post(f"{API}/alerts/silences/omnikrux/{sid}/end/plan", json={})
    assert end.status_code == 200, end.text
    assert end.json()["kind"] == "silence_end"

    assert await _all_state(http, app) == before


async def test_a_delete_plan_applies_through_the_write_route(monitoring_app, linked_project):
    http, _ = monitoring_app
    rule = (await http.post(f"{API}/alerts/rules", json=_rule(linked_project.project_id))).json()[
        "rule"
    ]
    plan = (await http.post(f"{API}/alerts/rules/{rule['id']}/delete/plan", json={})).json()
    done = await http.delete(f"{API}/alerts/rules/{rule['id']}", params=plan["apply"])
    assert done.status_code == 200 and done.json()["rule"] is None, done.text


PLAN_ROLES = [
    ("POST", "/dashboards/{from_id}/copy/plan", "operator"),
    ("POST", "/dashboards/{id}/versions/{v}/restore/plan", "operator"),
    ("POST", "/dashboards/{id}/delete/plan", "operator"),
    ("POST", "/alerts/rules/{id}/pause/plan", "operator"),
    ("POST", "/alerts/rules/{id}/resume/plan", "operator"),
    ("POST", "/alerts/rules/{id}/delete/plan", "operator"),
    ("POST", "/alerts/silences/{kind}/{id}/end/plan", "operator"),
    ("POST", "/setup/plan", "admin"),
    ("POST", "/projects/{id}/plan", "admin"),
    ("POST", "/projects/{id}/sources/{source_id}/plan", "admin"),
    ("POST", "/projects/{id}/sources/{source_id}/unlink/plan", "admin"),
    ("POST", "/groups/plan", "admin"),
    ("POST", "/groups/{id}/plan", "admin"),
    ("GET", "/assistant/clusters", "viewer"),
    ("GET", "/assistant/pod-data/{cluster_id}", "admin"),
    ("GET", "/assistant/contact-points", "viewer"),
]


@pytest.mark.parametrize(("method", "path", "role"), PLAN_ROLES)
def test_a_plan_needs_the_role_of_its_write(method, path, role):
    """The same table the write routes use: a person who may not write is refused the plan."""
    real = {(m, r.path) for r in router.routes for m in r.methods}
    assert (method, f"{API}{path}") in real
    assert roles.role_for(method, f"{API}{path}") == role


async def test_project_and_group_plans_store_nothing(monitoring_app, linked_project):
    http, app = monitoring_app
    pid = linked_project.project_id
    other = (
        await http.post(f"{API}/setup", json={"name": "Other", "kind": "custom", "sources": []})
    ).json()
    group = await add_group(http, "Everything", [pid])
    before = await _all_state(http, app)

    rename = await http.post(f"{API}/projects/{pid}/plan", json={"name": "Shop two"})
    assert rename.status_code == 200, rename.text
    assert [c["path"] for c in rename.json()["changes"]] == ["name"]
    twin = await http.post(f"{API}/projects/{pid}/plan", json={"name": "other"})
    assert twin.status_code == 409
    same = await http.post(f"{API}/projects/{pid}/plan", json={"name": "Shop"})
    assert same.json().get("blocked")

    src = linked_project.source_id
    link = await http.post(f"{API}/projects/{pid}/sources/{src}/plan", json={"filter": ""})
    assert link.status_code == 200, link.text
    assert link.json()["before"]["filter"] == 'cluster="a"'
    bad = await http.post(f"{API}/projects/{pid}/sources/{src}/plan", json={"filter": "{{"})
    assert bad.status_code == 422

    unlink = await http.post(f"{API}/projects/{pid}/sources/{src}/unlink/plan", json={})
    assert unlink.status_code == 200, unlink.text
    assert unlink.json()["after"] == {"linked": False}
    nolink = await http.post(f"{API}/projects/{other['id']}/sources/x/unlink/plan", json={})
    assert nolink.status_code == 404

    new = await http.post(f"{API}/groups/plan", json={"name": "Two", "project_ids": [pid]})
    assert new.status_code == 200, new.text
    taken = await http.post(f"{API}/groups/plan", json={"name": "everything", "project_ids": []})
    assert taken.status_code == 409
    save = await http.post(
        f"{API}/groups/{group['id']}/plan",
        json={"project_ids": [pid, other["id"]], "version": group["version"]},
    )
    assert save.status_code == 200, save.text
    old = await http.post(
        f"{API}/groups/{group['id']}/plan", json={"project_ids": [pid], "version": "stale"}
    )
    assert old.status_code == 409

    assert await _all_state(http, app) == before


def test_every_apply_in_the_pack_is_a_real_write_route():
    from omnikrux.monitoring.assistant_pack import PACK

    real = {(m, r.path) for r in router.routes for m in r.methods}
    for change in PACK["changes"]:
        assert (change["apply"]["method"], change["apply"]["path"]) in real, change["kind"]
    deletes = {c["kind"] for c in PACK["changes"] if c["destructive"]}
    assert deletes == {"dashboard_delete", "alert_rule_delete"}


async def test_one_answer_names_every_missing_dashboard_field(monitoring_app, linked_project):
    http, _ = monitoring_app
    got = await http.post(
        f"{API}/dashboards/plan",
        json={
            "owner_kind": "project",
            "owner_id": linked_project.project_id,
            "spec": {"panels": [{"type": "stat"}]},
        },
    )
    assert got.status_code == 200
    assert len(got.json()["blocked"]) >= 5
    text = got.text
    for field in ("schemaVersion", "title", "panels[0].id", "panels[0].layout", "queries"):
        assert field in text, field


async def test_an_alertmanager_silence_can_be_planned_to_end(
    monitoring_app, linked_project, fake_alertmanager
):
    from tests.monitoring.test_silences_api import SILENCES, link_alertmanager, silence_body

    http, _ = monitoring_app
    am = await link_alertmanager(http, linked_project.project_id, fake_alertmanager.url)
    held = await http.post(
        SILENCES, json=silence_body({"kind": "alertmanager", "source_id": am["id"]})
    )
    assert held.status_code == 201, held.text
    sid = held.json()["id"]
    url = f"{API}/alerts/silences/alertmanager/{sid}/end/plan"
    plan = await http.post(url, json={"source_id": am["id"]})
    assert plan.status_code == 200, plan.text
    assert plan.json()["kind"] == "silence_end"
    fake_alertmanager.silences[sid]["endsAt"] = "2020-01-01T00:00:00.000Z"
    ended = await http.post(url, json={"source_id": am["id"]})
    assert ended.status_code == 409, ended.text


async def test_linking_a_source_to_a_project_whose_cluster_is_gone_still_plans(
    monitoring_app, linked_project
):
    http, app = monitoring_app
    pid = linked_project.project_id

    def unknown(_id):
        raise KeyError(_id)

    app.state.registry.get = unknown
    src = linked_project.source_id
    plan = await http.post(f"{API}/projects/{pid}/sources/{src}/plan", json={})
    assert plan.status_code == 200, plan.text
