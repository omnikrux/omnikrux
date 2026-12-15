"""The Wazuh reads for Security (S6): the needs check, the install's state, and the Wazuh itself
read over TLS checked against the install's own CA (a local TLS fake stands in for the pods)."""

import asyncio
import base64
import contextlib
import json
import ssl

import pytest
from aiohttp import web

from omnikrux.kubernetes.wazuh import certs, reads
from omnikrux.kubernetes.wazuh import manifests as m
from omnikrux.kubernetes.wazuh.routes import router as wazuh_router
from tests.actions.clusters import env  # noqa: F401  (shared fixture)
from tests.fakekube import storage_class

GI = 2**30
KEYS = {
    "Namespace": "namespaces",
    "Secret": "secrets",
    "ConfigMap": "configmaps",
    "Service": "services",
    "StatefulSet": "statefulsets.apps",
    "DaemonSet": "daemonsets.apps",
}


def node(name: str, memory: str = "16Gi", cpu: str = "8", *, taint: bool = False) -> dict:
    spec = {"taints": [{"key": "x", "effect": "NoSchedule"}]} if taint else {}
    return {
        "metadata": {"name": name},
        "spec": spec,
        "status": {
            "allocatable": {"memory": memory, "cpu": cpu},
            "conditions": [{"type": "Ready", "status": "True"}],
            "addresses": [{"type": "InternalIP", "address": f"10.0.0.{len(name)}"}],
        },
    }


def pod(name: str, on: str, memory: str, cpu: str, phase: str = "Running") -> dict:
    resources = {"requests": {"memory": memory, "cpu": cpu}}
    return {
        "metadata": {"name": name, "namespace": "demo"},
        "spec": {"nodeName": on, "containers": [{"name": "c", "resources": resources}]},
        "status": {"phase": phase},
    }


@pytest.fixture
def wazuh(env):  # noqa: F811
    env.app.include_router(wazuh_router)
    return env


async def ask(at, path: str, **body) -> tuple[int, dict]:
    r = await at.client.post(
        f"/internal/wazuh/{path}", json={"cluster_id": at.ids["dev-a"], **body}
    )
    return r.status_code, r.json()


def install(fake, service_type: str = "ClusterIP", made: dict | None = None) -> dict:
    made = made or certs.make_certs("wazuh")
    objects = m.install_objects("wazuh", service_type, True, "default", made, certs.make_logins())
    for obj in objects:
        md = obj["metadata"]
        fake.objects[KEYS[obj["kind"]]][(md.get("namespace", ""), md["name"])] = obj
    return made


async def test_check_counts_free_room_per_node(wazuh):
    fake = wazuh.fakes["dev-a"]
    fake.objects["nodes"][("", "small")] = node("small", "3Gi", "500m")
    fake.objects["nodes"][("", "tainted")] = node("tainted", "64Gi", "32", taint=True)
    fake.objects["nodes"][("", "big")] = node("big", "8Gi", "4")
    fake.pods[("demo", "busy")] = pod("busy", "big", "3Gi", "1500m")
    fake.pods[("demo", "done")] = pod("done", "big", "8Gi", "4", phase="Succeeded")
    status, out = await ask(wazuh, "check")
    assert status == 200, out
    needs = {n["name"]: n for n in out["needs"]}
    assert needs["Kubernetes version"]["ok"] and out["kubernetes_version"] == "v1.31.0"
    assert needs["Indexer node"]["ok"] and needs["Indexer node"]["have"].startswith("big: 5")
    assert not needs["Manager"]["ok"]  # big keeps 1 GiB and 500m beside the indexer, small 500m
    assert not needs["Default StorageClass"]["ok"] and not out["ok"]

    fake.objects["nodes"][("", "small")] = node("small", "3Gi", "2")
    fake.objects["storageclasses.storage.k8s.io"][("", "standard")] = storage_class(
        "standard", True
    )
    status, out = await ask(wazuh, "check")
    assert out["ok"] and out["storage_class"] == "standard" and out["existing"] is None

    install(fake)
    status, out = await ask(wazuh, "check")
    assert not out["ok"] and out["existing"] == {"namespace": "wazuh", "version": m.VERSION}


async def test_state_before_and_after_an_install(wazuh):
    fake = wazuh.fakes["dev-a"]
    fake.objects["nodes"][("", "n1")] = node("n1")
    status, out = await ask(wazuh, "state")
    assert status == 200 and not out["installed"]
    assert out["nodes"] == [{"name": "n1", "ips": ["10.0.0.2"]}] and out["sources"] == []

    install(fake, "NodePort")
    sts = fake.objects["statefulsets.apps"]
    sts[("wazuh", m.MANAGER)]["status"] = {"readyReplicas": 1}
    svc = fake.objects["services"][("wazuh", m.AGENTS_SERVICE)]
    for port, node_port in zip(svc["spec"]["ports"], (31514, 31515), strict=True):
        port["nodePort"] = node_port
    cm = fake.objects["configmaps"][("wazuh", m.MANAGER_CONFIG)]
    cm["data"]["ossec.conf"] = m.with_block(cm["data"]["ossec.conf"], "github", "<a/>")
    fake.objects["daemonsets.apps"][("wazuh", m.AGENT)]["status"] = {"numberReady": 1}
    status, out = await ask(wazuh, "state")
    assert out["installed"] and out["namespace"] == "wazuh" and out["version"] == m.VERSION
    assert out["manager_ready"] and not out["indexer_ready"]
    assert out["agent_address"] == "10.0.0.2"
    assert out["agent_ports"] == {"manager": 31514, "registration": 31515}
    assert out["nodes_with_agent"] == 1 and out["sources"] == ["github"]


def test_blocks_are_marked_and_replaced():
    conf = m.ossec_conf("wazuh")
    once = m.with_block(conf, "github", "<x/>")
    gcp = "gcp:my-project:audit"
    twice = m.with_block(m.with_block(once, gcp, "<y/>"), "github", "<z/>")
    assert m.sources_in(twice) == ["github", gcp]
    assert m.SOURCE_ID.fullmatch("aws.cloudtrail:123456789012:Trail_1")
    assert not m.SOURCE_ID.fullmatch("a--b") and not m.SOURCE_ID.fullmatch("a b")
    assert "<x/>" not in twice and "<z/>" in twice and "<y/>" in twice
    assert m.block_problem("<a><b/></a>") is None
    for bad in ("<a>", "<!ENTITY x 'y'><a/>", "<?xml version='1.0'?><a/>", "<!-- omnikrux:x -->"):
        assert m.block_problem(bad)
    with pytest.raises(ValueError):
        m.with_block("<nothing/>", "github", "<a/>")


# --- the Wazuh itself, through a local TLS fake ----------------------------------------------

ALERT = {
    "id": "1.2",
    "timestamp": "2026-12-15T10:00:00.000+0000",
    "rule": {"level": 7, "id": "5710", "description": "sshd: bad user"},
    "agent": {"id": "001", "name": "n1", "ip": "10.0.0.2"},
    "location": "/var/log/auth.log",
    "full_log": "sshd: Invalid user alice",
    "data": {"srcuser": "alice"},
}


@contextlib.asynccontextmanager
async def served(app: web.Application, made: dict, name: str, tmp_path):
    cert, key = tmp_path / f"{name}.pem", tmp_path / f"{name}-key.pem"
    cert.write_text(made[f"{name}.pem"])
    key.write_text(made[f"{name}-key.pem"])
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=context)
    await site.start()
    try:
        yield site._server.sockets[0].getsockname()[1]
    finally:
        await runner.cleanup()


def logins(fake) -> dict:
    data = fake.objects["secrets"][("wazuh", m.LOGINS)]["data"]
    return {k: base64.b64decode(v).decode() for k, v in data.items()}


@pytest.fixture
async def live(wazuh, monkeypatch, tmp_path):
    """An install in the fake cluster and its manager and indexer served by local TLS fakes."""
    fake = wazuh.fakes["dev-a"]
    made = install(fake)
    passwords = logins(fake)
    seen: dict = {"search": [], "bulk": []}

    def basic(request, user, password) -> bool:
        expected = base64.b64encode(f"{user}:{password}".encode()).decode()
        return request.headers.get("Authorization") == f"Basic {expected}"

    async def authenticate(request):
        if not basic(request, m.API_USER, passwords["api-password"]):
            return web.json_response({}, status=401)
        return web.json_response({"data": {"token": "jwt-1"}})

    async def agents(request):
        if request.headers.get("Authorization") != "Bearer jwt-1":
            return web.json_response({}, status=401)
        seen["agents"] = dict(request.query)
        item = {
            "id": "001",
            "name": "n1",
            "ip": "10.0.0.2",
            "status": "active",
            "os": {"name": "Ubuntu", "version": "24.04"},
            "version": "Wazuh v4.14.11",
            "group": ["default", "nodes"],
            "lastKeepAlive": "2026-12-15T10:00:00Z",
        }
        count = int(request.query["limit"]) if request.query["limit"] == "500" else 1
        body = json.dumps(
            {"data": {"affected_items": [item] * count, "total_affected_items": count}}
        )
        answer = web.StreamResponse(headers={"Content-Type": "application/json"})
        await answer.prepare(request)
        for at in range(0, len(body), 8192):  # many TLS records, as a real big answer comes
            await answer.write(body[at : at + 8192].encode())
            await asyncio.sleep(0)
        await answer.write_eof()
        return answer

    async def search(request):
        if not basic(request, m.INDEXER_USER, passwords["indexer-password"]):
            return web.json_response({}, status=401)
        body = await request.json()
        seen["search"].append(body)
        if "aggs" in body:
            last = {"last": {"value_as_string": "2026-12-15T09:00:00.000Z"}}
            aggs = {f"s{i}": {"doc_count": 0} for i in range(len(reads.SOURCE_TAGS))}
            aggs["s4"] = {"doc_count": 3, **last}  # github
            aggs["aws"] = {"buckets": [{"key": "cloudtrail", "doc_count": 5, **last}]}
            return web.json_response({"aggregations": aggs})
        return web.json_response({"hits": {"hits": [{"_id": "x", "_source": ALERT}]}})

    async def bulk(request):
        lines = (await request.text()).splitlines()
        seen["bulk"].append(lines)
        items = [{"index": {"status": 201}} for _ in lines[::2]]
        items[-1]["index"]["error"] = {"type": "mapper_parsing_exception"}
        return web.json_response({"items": items})

    manager_app, indexer_app = web.Application(), web.Application()
    manager_app.router.add_post("/security/user/authenticate", authenticate)
    manager_app.router.add_get("/agents", agents)
    indexer_app.router.add_post("/{index}/_search", search)
    indexer_app.router.add_post("/_bulk", bulk)
    async with (
        served(manager_app, made, "manager", tmp_path) as manager_port,
        served(indexer_app, made, "indexer", tmp_path) as indexer_port,
    ):
        ports = {f"{m.MANAGER}-0": manager_port, f"{m.INDEXER}-0": indexer_port}

        @contextlib.asynccontextmanager
        async def tunnel(connections, cluster_id, namespace, pod, port):
            assert namespace == "wazuh"
            yield ports[pod]

        monkeypatch.setattr(reads, "_tunnel", tunnel)
        yield seen


async def test_agents_through_the_manager_api(wazuh, live):
    status, out = await ask(wazuh, "agents", limit=10)
    assert status == 200, out
    assert out == {
        "total": 1,
        "items": [
            {
                "id": "001",
                "name": "n1",
                "ip": "10.0.0.2",
                "status": "active",
                "os": "Ubuntu 24.04",
                "version": "Wazuh v4.14.11",
                "group": "default,nodes",
                "last_keep_alive": "2026-12-15T10:00:00Z",
            }
        ],
    }
    assert live["agents"]["limit"] == "10" and live["agents"]["q"] == "id!=000"


async def test_a_big_answer_is_read_whole(wazuh, live):
    status, out = await ask(wazuh, "agents", limit=500)
    assert status == 200, out
    assert out["total"] == 500 and len(out["items"]) == 500


async def test_alerts_never_carry_the_log_or_data(wazuh, live):
    since = "2026-12-15T00:00:00+00:00"
    status, out = await ask(wazuh, "alerts", since=since, min_level=5, agent_id="001")
    assert status == 200, out
    [item] = out["items"]
    assert item["level"] == 7 and item["agent"]["name"] == "n1"
    assert "alice" not in str(out)
    [body] = live["search"]
    assert "full_log" not in body["_source"] and "data" not in body["_source"]
    assert {"term": {"agent.id": "001"}} in body["query"]["bool"]["filter"]
    status, out = await ask(wazuh, "alerts", since=since, agent_id="1; drop")
    assert status == 422 and out["detail"]["code"] == "bad_agent"


async def test_source_counts_by_tag(wazuh, live):
    status, out = await ask(wazuh, "source-counts", since="2026-12-14T00:00:00Z")
    assert status == 200, out
    last = "2026-12-15T09:00:00.000Z"
    assert out["counts"] == {
        "github": {"events": 3, "last_event": last},
        "aws.cloudtrail": {"events": 5, "last_event": last},
    }


async def test_index_writes_each_event_to_its_month(wazuh, live):
    events = [{"at": "2026-11-30T23:59:00Z", "kind": "a"}, {"at": "junk", "kind": "b"}]
    status, out = await ask(wazuh, "index", events=events)
    assert status == 200 and out == {"written": 1, "errors": 1}
    [lines] = live["bulk"]
    assert '"omnikrux-events-2026.11"' in lines[0]
    assert '"omnikrux-events-' in lines[2] and "junk" in lines[3]


async def test_a_wrong_ca_is_refused(wazuh, live):
    fake = wazuh.fakes["dev-a"]
    other = certs.make_certs("wazuh")["root-ca.pem"]
    fake.objects["secrets"][("wazuh", m.CERTS)]["data"]["root-ca.pem"] = base64.b64encode(
        other.encode()
    ).decode()
    status, out = await ask(wazuh, "agents")
    assert status == 502 and out["detail"]["code"] == "wazuh_unreachable"


async def test_reads_without_an_install(wazuh):
    status, out = await ask(wazuh, "agents")
    assert status == 502 and out["detail"]["code"] == "wazuh_unreachable"
    status, out = await ask(wazuh, "state", cluster_id="nope")
    assert status == 404 and out["detail"]["code"] == "unknown_cluster"
