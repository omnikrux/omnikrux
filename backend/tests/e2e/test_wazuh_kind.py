"""Installing Wazuh on the real kind cluster `omnikrux-dev` the way Security asks for it (S6):
the needs check, the install plan and apply, the agents on both nodes, alerts, an event written
to the indexer, then a source's config block, its secret file and the manager restart.

It uses its own namespace and deletes it at the end. It needs about 3.5 GiB of free memory on
one node (the test Wazuh in Argo may have to be stopped first) and pulls the Wazuh images on
the first run, so it can take many minutes."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from omnikrux.actions.workloads import RESTARTED_AT
from omnikrux.config import Settings
from omnikrux.kubernetes.wazuh import manifests as m
from omnikrux.kubernetes.wazuh.routes import router as wazuh_router
from omnikrux.main import create_app
from omnikrux.security.identity import SCOPE_KEY, Grant, Identity
from tests.e2e.support import kubectl, wait_for

pytestmark = pytest.mark.kind

NS = "wazuh-e2e"
FIFTEEN_MINUTES = 900.0
PAT = Identity("user", "pat", "Pat", "pat@example.test", "sso", (Grant("operator", "kubernetes"),))


@pytest.fixture
def client(tmp_path, kind_kubeconfig):
    app = create_app(
        Settings(data_dir=tmp_path, kubeconfig=str(kind_kubeconfig), in_container=False)
    )
    app.include_router(wazuh_router)

    async def as_pat(scope, receive, send):
        await app(scope | {SCOPE_KEY: PAT}, receive, send)

    with TestClient(as_pat) as test_client:
        yield test_client
    kubectl("delete", "namespace", NS, "--ignore-not-found", "--wait=false")


def ask(client, cluster: str, path: str, **body) -> dict:
    r = client.post(f"/internal/wazuh/{path}", json={"cluster_id": cluster, **body})
    assert r.status_code == 200, r.text
    return r.json()


def polled(client, cluster: str, path: str, **body) -> dict | None:
    """`ask` for a wait: a busy kind cluster may answer 502 once, as Security's next poll sees."""
    r = client.post(f"/internal/wazuh/{path}", json={"cluster_id": cluster, **body})
    assert r.status_code in (200, 502), r.text
    return r.json() if r.status_code == 200 else None


def applied(client, planned: dict) -> None:
    body = {"confirm_text": planned["confirm_text"]}
    r = client.post(f"/api/actions/{planned['plan_id']}/apply", json=body)
    assert r.status_code == 200 and r.json()["outcome"] == "succeeded", r.text


def test_install_read_and_add_a_source(client, cluster):
    assert "wazuh-e2e" not in kubectl("get", "namespaces", "-o", "name")
    check = ask(client, cluster, "check")
    assert check["ok"], check["needs"]

    applied(client, ask(client, cluster, "plan", kind="install", namespace=NS))

    def ready():
        state = polled(client, cluster, "state")
        return state if state and state["manager_ready"] and state["indexer_ready"] else None

    state = wait_for(ready, "the Wazuh manager and indexer to be ready", FIFTEEN_MINUTES, 10)
    assert state["namespace"] == NS and state["version"] == m.VERSION
    assert state["agent_address"] is None  # ClusterIP

    def both_agents():
        found = polled(client, cluster, "agents") or {"items": []}
        active = [a for a in found["items"] if a["status"] == "active"]
        return found if len(active) >= state["nodes_total"] else None

    found = wait_for(both_agents, "an active agent on every node", FIFTEEN_MINUTES, 10)
    assert {a["name"] for a in found["items"]} >= {n["name"] for n in state["nodes"]}

    since = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    alerts = wait_for(
        lambda: (polled(client, cluster, "alerts", since=since) or {}).get("items"),
        "a first alert",
        300,
        10,
    )
    assert "full_log" not in alerts[0] and alerts[0]["agent"]["name"]
    event = {"type": "audit", "at": datetime.now(UTC).isoformat(), "source": "omnikrux"}

    def written():  # the month's first write makes its index, which can outlast one budget
        return polled(client, cluster, "index", events=[event])

    assert wait_for(written, "the event written", 60, 5) == {"written": 1, "errors": 0}

    block = (
        "<localfile><log_format>syslog</log_format>"
        f"<location>{m.SOURCES_DIR}/e2e-file</location></localfile>"
    )
    planned = ask(
        client,
        cluster,
        "plan",
        kind="config",
        source_id="e2e-test",
        block=block,
        secret_files={"e2e-file": "hello from omnikrux\n"},
    )
    applied(client, planned)
    wait_for(
        lambda: (polled(client, cluster, "state") or {}).get("sources") == ["e2e-test"],
        "the source in the manager's config",
    )

    def restarted():
        pods = kubectl(
            "-n", NS, "get", "pod", f"{m.MANAGER}-0", "-o", "jsonpath={.metadata.annotations}"
        )
        return ready() if RESTARTED_AT in pods else None

    wait_for(restarted, "the manager to restart with the source", FIFTEEN_MINUTES, 10)
    shown = kubectl("-n", NS, "exec", f"{m.MANAGER}-0", "--", "cat", f"{m.SOURCES_DIR}/e2e-file")
    assert shown == "hello from omnikrux\n"
    conf = kubectl("-n", NS, "exec", f"{m.MANAGER}-0", "--", "cat", "/var/ossec/etc/ossec.conf")
    assert "<!-- omnikrux:e2e-test -->" in conf
    agent = kubectl(
        "-n", NS, "exec", f"daemonset/{m.AGENT}", "--", "cat", "/var/ossec/etc/ossec.conf"
    )
    assert "/host/var/log/syslog" in agent  # the node's logs, added by the entrypoint script
