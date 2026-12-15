"""Falco's reads on the real kind cluster `omnikrux-dev` the way Security asks for them (S7): the
state of the Argo app `falco-test` with the API server audit log on, a syscall alert and a
k8saudit alert read back, and the cluster's events. The audit alert comes from a ConfigMap with a
credential in `demo`, which the test deletes. The API server flags stay on between runs."""

import json

import pytest
from fastapi.testclient import TestClient

from omnikrux.config import Settings
from omnikrux.kubernetes.falco import manifests as m
from omnikrux.kubernetes.falco.routes import router as falco_router
from omnikrux.main import create_app
from omnikrux.security.identity import SCOPE_KEY, Grant, Identity
from tests.e2e.support import kubectl, wait_for

pytestmark = pytest.mark.kind

PAT = Identity("user", "pat", "Pat", "pat@example.test", "sso", (Grant("operator", "kubernetes"),))
SECRET_MAP = "falco-e2e-credentials"


@pytest.fixture
def client(tmp_path, kind_kubeconfig):
    app = create_app(
        Settings(data_dir=tmp_path, kubeconfig=str(kind_kubeconfig), in_container=False)
    )
    app.include_router(falco_router)

    async def as_pat(scope, receive, send):
        await app(scope | {SCOPE_KEY: PAT}, receive, send)

    with TestClient(as_pat) as test_client:
        yield test_client
    kubectl("-n", "demo", "delete", "configmap", SECRET_MAP, "--ignore-not-found")


def all_alerts(client, cluster: str) -> list[dict]:
    items, after = [], None
    for _ in range(50):
        r = client.post(f"/internal/falco/{cluster}/alerts", json={"after": after, "limit": 500})
        assert r.status_code in (200, 502), r.text
        if r.status_code != 200 or not r.json()["alerts"]:
            return items
        items += r.json()["alerts"]
        after = r.json()["cursor"]
    return items


def test_state_alerts_and_events(client, cluster):
    r = client.get(f"/internal/falco/{cluster}/state")
    assert r.status_code == 200, r.text
    state = r.json()
    assert state["installed"] and state["self_run"] and state["version"] == m.VERSION
    assert state["k8saudit"]["enabled"], state  # the API server flags are on (brief decision 5)

    planned = client.post(f"/internal/falco/{cluster}/plan", json={"k8saudit": True})
    assert planned.status_code == 409, planned.text  # one Falco per cluster

    kubectl(
        "-n", "demo", "create", "configmap", SECRET_MAP,
        "--from-literal=aws_access_key_id=AKIAE2EEXAMPLEKEY000",
    )  # fmt: skip

    def audit_alert():
        found = [a for a in all_alerts(client, cluster) if a["source"] == "k8saudit"]
        return [a for a in found if SECRET_MAP in json.dumps(a)]

    alert = wait_for(audit_alert, "a k8saudit alert for the ConfigMap", 120, 5)[0]
    assert alert["rule"] and alert["priority"]
    assert any(a["source"] == "syscall" for a in all_alerts(client, cluster))
    state = client.get(f"/internal/falco/{cluster}/state").json()
    assert state["k8saudit"]["receiving"] and state["k8saudit"]["last_event_at"]

    events = client.post(f"/internal/events/{cluster}", json={"limit": 50})
    assert events.status_code == 200, events.text
    assert events.json()["events"] and events.json()["cursor"]
