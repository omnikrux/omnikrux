"""X193: a found tool is saved and linked to a project that exists, a dashboard that needs a
source the project lacks is refused with the way out, and the plan says which panels are empty."""

from tests.monitoring.test_assistant_pack import API
from tests.monitoring.test_assistant_setup_plan import _found, _tool
from tests.monitoring.test_discovery import prometheus_server, seed


def _dashboard(owner_id: str, expr: str = "kube_pod_status_phase") -> dict:
    return {
        "owner_kind": "project",
        "owner_id": owner_id,
        "spec": {
            "schemaVersion": 1,
            "title": "Failed Pods",
            "panels": [
                {
                    "id": "p1",
                    "type": "stat",
                    "title": "Failed",
                    "layout": {"x": 0, "y": 0, "w": 6, "h": 4},
                    "queries": [
                        {"ref": "A", "source": {"type": "prometheus", "id": None}, "expr": expr}
                    ],
                }
            ],
        },
    }


async def _bare_project(http, kube_cluster) -> str:
    """A Kubernetes project with no sources, as when no Prometheus was up at setup."""
    plan = await http.post(f"{API}/setup/plan", json={"name": "Pods", "cluster_id": kube_cluster})
    assert plan.status_code == 200, plan.text
    done = await http.post(f"{API}/setup", json=plan.json()["apply"])
    assert done.status_code == 201, done.text
    return done.json()["id"]


async def test_the_whole_story_a_missing_prometheus_is_added_then_the_dashboard_is_accepted(
    monitoring_app, fake_api, kube_cluster, fake_prometheus
):
    http, _ = monitoring_app
    pid = await _bare_project(http, kube_cluster)
    await _found(fake_api, fake_prometheus, ["kube_pod_info"])

    refused = await http.post(f"{API}/dashboards/plan", json=_dashboard(pid))
    assert refused.status_code == 200, refused.text
    [why] = refused.json()["blocked"]
    assert "Failed" in why and "Prometheus" in why and "Add it first" in why
    assert "project_add_source" not in why and "find_tools" not in why

    plan = await http.post(f"{API}/projects/{pid}/sources/plan", json={"tool": _tool()})
    assert plan.status_code == 200, plan.text
    assert plan.json()["kind"] == "project_add_source"
    sources_before = (await http.get(f"{API}/sources")).json()
    assert [s for s in sources_before if s["type"] == "prometheus"] == []  # a plan stores nothing

    done = await http.post(f"{API}/projects/{pid}/sources", json=plan.json()["apply"])
    assert done.status_code == 201, done.text
    [link] = done.json()["links"]
    assert link["source_type"] == "prometheus" and link["created_by_project"]

    accepted = await http.post(f"{API}/dashboards/plan", json=_dashboard(pid))
    assert accepted.status_code == 200, accepted.text
    assert "blocked" not in accepted.json()
    assert "return nothing now" in accepted.json()["warnings"][0]
    assert "Failed" in accepted.json()["warnings"][0]

    again = await http.post(f"{API}/projects/{pid}/sources/plan", json={"tool": _tool()})
    assert again.status_code == 422
    said = again.json()["detail"]  # plain words for the person, the next step for the model
    assert "project_link_source" not in said["message"] and "project_link_source" in said["hint"]


async def test_a_saved_dashboard_with_the_problem_can_be_saved_without_adding_more(
    monitoring_app, fake_api, kube_cluster, fake_prometheus
):
    http, _ = monitoring_app
    pid = await _bare_project(http, kube_cluster)
    made = await http.post(f"{API}/dashboards", json=_dashboard(pid))
    assert made.status_code == 201, made.text
    saved = made.json()
    same = _dashboard(pid)["spec"] | {"title": "Failed Pods again"}
    plan = await http.post(
        f"{API}/dashboards/{saved['id']}/plan",
        json={"base_version": saved["version"], "spec": same},
    )
    assert plan.status_code == 200 and "blocked" not in plan.json(), plan.text

    more = _dashboard(pid)["spec"] | {"title": "Failed Pods again"}
    more["panels"] = [
        *more["panels"],
        {
            **more["panels"][0],
            "id": "p2",
            "title": "Second",
            "layout": {"x": 6, "y": 0, "w": 6, "h": 4},
        },
    ]
    plan = await http.post(
        f"{API}/dashboards/{saved['id']}/plan",
        json={"base_version": saved["version"], "spec": more},
    )
    assert "Second" in plan.json()["blocked"][0]


async def test_setup_on_a_taken_name_says_which_project_and_what_to_use(
    monitoring_app, fake_api, kube_cluster
):
    http, _ = monitoring_app
    pid = await _bare_project(http, kube_cluster)
    again = await http.post(f"{API}/setup/plan", json={"name": "pods", "cluster_id": kube_cluster})
    assert again.status_code == 409
    said = again.json()["detail"]
    assert "Pods" in said and pid not in said and "project_add_source" not in said
    write = await http.post(
        f"{API}/setup", json={"name": "pods", "kind": "kubernetes", "cluster_id": kube_cluster}
    )
    assert write.status_code == 409


async def test_a_prometheus_that_does_not_answer_yet_is_refused_with_again_in_a_minute(
    monitoring_app, fake_api, kube_cluster
):
    http, _ = monitoring_app
    seed(fake_api, prometheus_server())  # found, but nothing behind it answers
    body = {"name": "Early", "cluster_id": kube_cluster}
    refused = await http.post(f"{API}/setup/plan", json=body)
    assert refused.status_code == 422, refused.text
    assert "again in a minute" in refused.json()["detail"]
    allowed = await http.post(f"{API}/setup/plan", json=body | {"without_prometheus": True})
    assert allowed.status_code == 200, allowed.text


async def test_a_prometheus_that_answers_and_was_not_chosen_is_named(
    monitoring_app, fake_api, kube_cluster, fake_prometheus
):
    http, _ = monitoring_app
    await _found(fake_api, fake_prometheus, ["kube_pod_info"])
    refused = await http.post(
        f"{API}/setup/plan", json={"name": "Left out", "cluster_id": kube_cluster}
    )
    assert refused.status_code == 422
    assert "prometheus-server" in refused.json()["detail"]


async def test_a_project_without_a_cluster_cannot_add_a_found_tool(monitoring_app):
    http, _ = monitoring_app
    made = await http.post(f"{API}/setup", json={"name": "Plain", "kind": "custom"})
    assert made.status_code == 201, made.text
    got = await http.post(
        f"{API}/projects/{made.json()['id']}/sources/plan", json={"tool": _tool()}
    )
    assert got.status_code == 422 and "no cluster" in got.json()["detail"]


async def test_a_group_dashboard_is_refused_when_none_of_its_projects_links_the_type(
    monitoring_app, fake_api, kube_cluster
):
    http, _ = monitoring_app
    pid = await _bare_project(http, kube_cluster)
    group = await http.post(f"{API}/groups", json={"name": "All", "project_ids": [pid]})
    assert group.status_code == 201, group.text
    body = _dashboard(group.json()["id"]) | {"owner_kind": "group"}
    got = await http.post(f"{API}/dashboards/plan", json=body)
    assert "Add it first" in got.json()["blocked"][0], got.text


async def test_a_port_sent_as_a_number_is_taken_and_true_is_not(
    monitoring_app, fake_api, kube_cluster, fake_prometheus
):
    http, _ = monitoring_app
    pid = await _bare_project(http, kube_cluster)
    await _found(fake_api, fake_prometheus, ["kube_pod_info"])
    url = f"{API}/projects/{pid}/sources/plan"
    plan = await http.post(url, json={"tool": _tool() | {"port": int(_tool()["port"])}})
    assert plan.status_code == 200, plan.text
    [shown] = plan.json()["after"]["sources"]
    assert shown["address"].endswith(f":{_tool()['port']}") and shown["type"] == "prometheus"
    assert plan.json()["apply"]["source"]["port"] == _tool()["port"]
    assert (await http.post(url, json={"tool": _tool() | {"port": True}})).status_code == 422
