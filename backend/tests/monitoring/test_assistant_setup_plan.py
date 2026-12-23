"""The assistant's setup plan and reads (X168): new sources only from tools discovery finds, a
Prometheus asked which pod data it holds, nothing stored by a plan."""

from tests.monitoring.test_assistant_pack import API
from tests.monitoring.test_discovery import prometheus_server, seed


def _tool(service_name: str = "prometheus-server") -> dict:
    return {
        "type": "prometheus",
        "namespace": "monitoring",
        "service": service_name,
        "port": "80",
    }


async def _counts(http) -> tuple:
    return (
        len((await http.get(f"{API}/projects")).json()),
        len((await http.get(f"{API}/sources")).json()),
    )


async def _found(fake_api, fake_prometheus, names):
    seed(fake_api, prometheus_server())
    fake_api.service_backends[("monitoring", "prometheus-server:80")] = fake_prometheus.url
    fake_prometheus.label_values["__name__"] = names


async def test_the_clusters_read_lists_ids_and_names(monitoring_app, kube_cluster):
    http, _ = monitoring_app
    got = await http.get(f"{API}/assistant/clusters")
    assert got.status_code == 200, got.text
    assert kube_cluster in [c["id"] for c in got.json()]


async def test_the_pod_data_read_says_what_each_prometheus_holds(
    monitoring_app, fake_api, kube_cluster, fake_prometheus
):
    http, _ = monitoring_app
    await _found(fake_api, fake_prometheus, ["kube_pod_info", "up"])
    got = await http.get(f"{API}/assistant/pod-data/{kube_cluster}")
    assert got.status_code == 200, got.text
    [prom] = got.json()["prometheus"]
    assert prom["service"] == "prometheus-server"
    assert prom["holds_kubernetes_objects"] is True
    assert prom["holds_container_data"] is False

    fake_prometheus.label_values["__name__"] = ["up"]
    got = await http.get(f"{API}/assistant/pod-data/{kube_cluster}")
    assert got.json()["prometheus"][0]["holds_kubernetes_objects"] is False
    assert (await http.get(f"{API}/assistant/pod-data/nope")).status_code == 404


async def test_the_contact_point_read_has_no_address(monitoring_app):
    http, _ = monitoring_app
    created = await http.post(
        f"{API}/alerts/contact-points",
        json={"name": "Team", "type": "webhook", "settings": {"url": "https://example.test/hook"}},
    )
    got = await http.get(f"{API}/assistant/contact-points")
    assert got.status_code == 200, got.text
    if created.status_code in (200, 201):
        assert [set(c) for c in got.json()] == [{"id", "name", "type"}]
        assert "example.test" not in got.text


async def test_the_setup_plan_stores_nothing_and_applies_through_setup(
    monitoring_app, fake_api, kube_cluster, fake_prometheus
):
    http, _ = monitoring_app
    await _found(fake_api, fake_prometheus, ["kube_pod_info", "container_cpu_usage_seconds_total"])
    before = await _counts(http)
    body = {
        "name": "Cluster pods",
        "cluster_id": kube_cluster,
        "sources": [{"tool": _tool(), "filter": ""}],
    }
    plan = await http.post(f"{API}/setup/plan", json=body)
    assert plan.status_code == 200, plan.text
    assert plan.json()["kind"] == "project_setup" and plan.json()["target"]["id"] is None
    assert not plan.json().get("warnings")
    assert await _counts(http) == before

    done = await http.post(f"{API}/setup", json=plan.json()["apply"])
    assert done.status_code == 201, done.text
    twin = await http.post(f"{API}/setup/plan", json=body | {"name": "cluster PODS"})
    assert twin.status_code == 409


async def test_the_setup_plan_warns_when_no_source_holds_pod_data(
    monitoring_app, fake_api, kube_cluster, fake_prometheus
):
    http, _ = monitoring_app
    await _found(fake_api, fake_prometheus, ["up"])
    plan = await http.post(
        f"{API}/setup/plan",
        json={"name": "Empty", "cluster_id": kube_cluster, "sources": [{"tool": _tool()}]},
    )
    assert plan.status_code == 200, plan.text
    assert "pod data" in plan.json()["warnings"][0]


async def test_the_setup_plan_refuses_a_tool_discovery_did_not_find(
    monitoring_app, fake_api, kube_cluster, fake_prometheus
):
    http, _ = monitoring_app
    await _found(fake_api, fake_prometheus, ["kube_pod_info"])
    other = await http.post(
        f"{API}/setup/plan",
        json={"name": "X", "cluster_id": kube_cluster, "sources": [{"tool": _tool("elsewhere")}]},
    )
    assert other.status_code == 422
    grafana = _tool() | {"type": "grafana"}
    assert (
        await http.post(
            f"{API}/setup/plan",
            json={"name": "X", "cluster_id": kube_cluster, "sources": [{"tool": grafana}]},
        )
    ).status_code == 422
    typed = {"url": "http://evil.test", "type": "prometheus", "namespace": "a", "service": "b"}
    assert (
        await http.post(
            f"{API}/setup/plan",
            json={"name": "X", "cluster_id": kube_cluster, "sources": [{"tool": typed}]},
        )
    ).status_code == 422
