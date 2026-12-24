"""GET /api/metrics/{kind} and the per-pod and per-node metrics routes."""

import asyncio

import httpx
import pytest
import yaml

from omnikrux.clusters.registry import SOURCE_UPLOAD
from omnikrux.config import Settings
from omnikrux.main import create_app
from tests.fakekube import kubeconfig_for, serve_fake_api
from tests.metrics.test_cache import pod_metric, stamp


@pytest.fixture
async def client(fake_api, tmp_path):
    app = create_app(
        Settings(data_dir=tmp_path, kubeconfig="", in_container=False, rewrite_loopback=False)
    )
    async with app.router.lifespan_context(app):
        [info] = await app.state.registry.upsert_from_kubeconfig(
            yaml.safe_dump(kubeconfig_for(fake_api)), rewrite_loopback=False, source=SOURCE_UPLOAD
        )
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
            yield http, info.id, app


async def test_metrics_for_every_cluster(client, fake_api):
    http, cluster_id, _ = client
    fake_api.pod_metrics[("demo", "web-1")] = pod_metric()
    body = (await http.get("/api/metrics/pods")).json()
    assert body["kind"] == "pods"
    got = body["clusters"][cluster_id]
    assert got["state"] == "ok"
    assert got["items"]["demo/web-1"]["cpu_m"] == 250
    assert (await http.get("/api/metrics/widgets")).status_code == 422


async def test_pod_metrics_carry_node_sizes(client, fake_api):
    http, cluster_id, _ = client
    fake_api.pod_metrics[("demo", "web-1")] = pod_metric()
    fake_api.objects["nodes"][("", "worker")] = {
        "metadata": {"name": "worker"},
        "status": {"allocatable": {"cpu": "4", "memory": "8Gi"}},
    }
    fake_api.objects["nodes"][("", "other")] = {
        "metadata": {"name": "other"},
        "status": {"allocatable": {"cpu": "2", "memory": "4Gi"}},
    }
    got = (await http.get("/api/metrics/pods")).json()["clusters"][cluster_id]
    assert got["state"] == "ok" and got["items"]
    assert got["nodes"] == {
        "worker": {"cpu_m": 4000, "memory_b": 8589934592},
        "other": {"cpu_m": 2000, "memory_b": 4294967296},
    }


async def test_node_list_failure_keeps_pod_metrics(client, fake_api):
    http, cluster_id, _ = client
    fake_api.pod_metrics[("demo", "web-1")] = pod_metric()
    fake_api.forbidden_kinds.add("nodes")
    got = (await http.get("/api/metrics/pods")).json()["clusters"][cluster_id]
    assert got["state"] == "ok" and got["items"]["demo/web-1"]["cpu_m"] == 250
    assert got["nodes"] == {}


async def test_slow_cluster_gets_error_the_others_answer(client, fake_api):
    http, cluster_id, app = client
    fake_api.pod_metrics[("demo", "web-1")] = pod_metric()
    async with serve_fake_api() as slow:
        slow.metrics_delay = 5
        config = kubeconfig_for(slow)
        config["contexts"][0]["name"] = config["current-context"] = "slow"
        [other] = await app.state.registry.upsert_from_kubeconfig(
            yaml.safe_dump(config), rewrite_loopback=False, source=SOURCE_UPLOAD
        )
        app.state.metrics.timeout = 0.3
        body = (await http.get("/api/metrics/pods")).json()
        assert body["clusters"][cluster_id]["state"] == "ok"
        assert body["clusters"][other.id]["state"] == "error"
        assert body["clusters"][other.id]["items"] == {}


async def test_pod_metrics_containers_with_requests_limits(client, fake_api):
    http, cluster_id, _ = client
    fake_api.pods[("demo", "web-1")] = {
        "metadata": {"name": "web-1", "namespace": "demo", "uid": "u1"},
        "spec": {
            "containers": [
                {
                    "name": "app",
                    "resources": {
                        "requests": {"cpu": "100m", "memory": "32Mi"},
                        "limits": {"cpu": "1", "memory": "128Mi"},
                    },
                },
                {"name": "side"},
            ]
        },
    }
    fake_api.pod_metrics[("demo", "web-1")] = {
        "timestamp": stamp(),
        "window": "30s",
        "containers": [
            {"name": "app", "usage": {"cpu": "250m", "memory": "64Mi"}},
            {"name": "side", "usage": {"cpu": "5m", "memory": "8Mi"}},
        ],
    }
    body = (await http.get(f"/api/clusters/{cluster_id}/pods/demo/web-1/metrics")).json()
    assert body["state"] == "ok" and body["stale"] is False and body["window_s"] == 30
    app_c, side = body["containers"]
    assert app_c == {
        "name": "app",
        "cpu_m": 250,
        "memory_b": 64 * 2**20,
        "cpu_request_m": 100,
        "cpu_limit_m": 1000,
        "memory_request_b": 32 * 2**20,
        "memory_limit_b": 128 * 2**20,
    }
    assert side["cpu_request_m"] is None and side["memory_limit_b"] is None


async def test_pod_metrics_stale_and_unavailable(client, fake_api):
    http, cluster_id, _ = client
    url = f"/api/clusters/{cluster_id}/pods/demo/web-1/metrics"
    fake_api.pod_metrics[("demo", "web-1")] = pod_metric(seconds_ago=400)
    assert (await http.get(url)).json()["stale"] is True
    fake_api.metrics_mode = "unavailable"
    body = (await http.get(url)).json()
    assert body["state"] == "unavailable" and body["containers"] == []
    assert "isn't answering" in body["message"]
    fake_api.metrics_mode = "missing"
    assert "isn't installed" in (await http.get(url)).json()["message"]
    assert (await http.get("/api/clusters/nope/pods/demo/web-1/metrics")).status_code == 404


async def test_pod_without_metrics_yet_says_check_again(client, fake_api):
    http, cluster_id, _ = client
    body = (await http.get(f"/api/clusters/{cluster_id}/pods/demo/web-1/metrics")).json()
    assert body["state"] == "unavailable" and body["containers"] == []
    assert body["message"] == (
        "No metrics yet: metrics-server hasn't measured web-1. Check again in a minute."
    )


async def test_node_without_metrics_yet_says_check_again(client, fake_api):
    http, cluster_id, _ = client
    fake_api.objects["nodes"][("", "n2")] = {"metadata": {"name": "n2", "uid": "un2"}}
    body = (await http.get(f"/api/clusters/{cluster_id}/nodes/n2/metrics")).json()
    assert body["state"] == "unavailable" and body["cpu_m"] is None
    assert body["message"] == (
        "No metrics yet: metrics-server hasn't measured n2. Check again in a minute."
    )


async def test_malformed_object_is_not_an_unknown_cluster(client, fake_api):
    http, cluster_id, _ = client
    fake_api.pod_metrics[("demo", "web-1")] = {
        "timestamp": stamp(),
        "window": "30s",
        "containers": [{"usage": {"cpu": "1m", "memory": "1Mi"}}],
    }
    resp = await http.get(f"/api/clusters/{cluster_id}/pods/demo/web-1/metrics")
    assert "Unknown cluster" not in resp.text


async def test_node_metrics_with_allocatable(client, fake_api):
    http, cluster_id, _ = client
    fake_api.objects["nodes"][("", "n1")] = {
        "metadata": {"name": "n1", "uid": "un1"},
        "status": {
            "capacity": {"cpu": "4", "memory": "8Gi"},
            "allocatable": {"cpu": "3900m", "memory": "7Gi"},
        },
    }
    fake_api.node_metrics["n1"] = {
        "timestamp": stamp(),
        "window": "30s",
        "usage": {"cpu": "500m", "memory": "2Gi"},
    }
    url = f"/api/clusters/{cluster_id}/nodes/n1/metrics"
    body = (await http.get(url)).json()
    assert body["state"] == "ok" and body["stale"] is False
    assert (body["cpu_m"], body["memory_b"]) == (500, 2 * 2**30)
    assert (body["allocatable_cpu_m"], body["allocatable_memory_b"]) == (3900, 7 * 2**30)
    assert (body["capacity_cpu_m"], body["capacity_memory_b"]) == (4000, 8 * 2**30)
    fake_api.metrics_mode = "unavailable"
    down = (await http.get(url)).json()
    assert down["state"] == "unavailable" and down["cpu_m"] is None
    assert down["allocatable_cpu_m"] == 3900


async def test_shutdown_leaves_no_fetch_running(client, fake_api):
    http, _, app = client
    fake_api.metrics_delay = 5
    task = asyncio.create_task(http.get("/api/metrics/pods"))
    await asyncio.sleep(0.2)
    assert app.state.metrics.in_flight == 1
    await app.state.metrics.close()
    assert app.state.metrics.in_flight == 0
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_slow_cluster_does_not_hold_the_answer(client, monkeypatch):
    from omnikrux.metrics import api as metrics_api
    from omnikrux.metrics.cache import MetricsCache

    http, cluster_id, _ = client
    monkeypatch.setattr(metrics_api, "ANSWER_WAIT_SECONDS", 0.05)

    async def slow(self, cid, kind):
        await asyncio.sleep(5)

    monkeypatch.setattr(MetricsCache, "get", slow)
    got = (await http.get("/api/metrics/pods")).json()["clusters"][cluster_id]
    assert got["state"] == "unavailable" and got["items"] == {}
    assert "next refresh" in got["message"]


@pytest.mark.parametrize(
    "message",
    ['pods "x" not found', 'nodes "x" not found', 'podmetrics.metrics.k8s.io "x" not found'],
)
def test_named_not_found_means_no_data_yet(message):
    import json

    from kubernetes_asyncio.client.exceptions import ApiException

    from omnikrux.metrics.client import failure_of

    exc = ApiException(status=404)
    exc.body = json.dumps({"reason": "NotFound", "message": message})
    assert failure_of(exc, "x")[1].startswith("No metrics yet")
    exc.body = json.dumps(
        {"reason": "NotFound", "message": "the server could not find the requested resource"}
    )
    assert "isn't installed" in failure_of(exc, "x")[1]
    exc.body = "404 page not found"
    assert "isn't installed" in failure_of(exc, "x")[1]


async def test_terminated_pod_says_it_is_not_running(client, fake_api):
    http, cluster_id, _ = client
    fake_api.pods[("demo", "web-1")] = {
        **fake_api.pods[("demo", "web-1")],
        "status": {"phase": "Failed"},
    }
    body = (await http.get(f"/api/clusters/{cluster_id}/pods/demo/web-1/metrics")).json()
    assert body["message"] == "No metrics: the pod isn't running."


async def test_an_answer_later_than_the_wait_shows_on_the_next_refresh(
    client, fake_api, monkeypatch
):
    from omnikrux.metrics import api as metrics_api
    from omnikrux.metrics.cache import MetricsCache

    http, cluster_id, app = client
    fake_api.pod_metrics[("demo", "web-1")] = pod_metric()
    monkeypatch.setattr(metrics_api, "ANSWER_WAIT_SECONDS", 0.05)
    read = MetricsCache._read

    async def slow(self, cid, kind):
        await asyncio.sleep(0.2)
        return await read(self, cid, kind)

    monkeypatch.setattr(MetricsCache, "_read", slow)
    app.state.metrics.ttl = 0
    first = (await http.get("/api/metrics/pods")).json()["clusters"][cluster_id]
    assert first["state"] == "unavailable"
    await asyncio.sleep(0.5)
    second = (await http.get("/api/metrics/pods")).json()["clusters"][cluster_id]
    assert second["state"] == "ok" and second["items"]
