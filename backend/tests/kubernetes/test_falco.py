"""The detection reads for Security (S7): the Falco's state, its alerts from the Falco pods' logs
and the cluster's Kubernetes events, each in pages after an opaque cursor."""

import dataclasses
import json
from datetime import timedelta

import pytest

from omnikrux.clusters.models import Provider
from omnikrux.kubernetes.falco import manifests as m
from omnikrux.kubernetes.falco import reads
from omnikrux.kubernetes.falco.routes import router as falco_router
from tests.actions.clusters import env  # noqa: F401  (shared fixture)

NS = "falco-test"
START = "2026-01-01T00:00:00Z|"  # before every seeded log line (LOG_EPOCH)


@pytest.fixture
def falco(env):  # noqa: F811
    env.app.include_router(falco_router)
    return env


def seed(fake, *, k8saudit: bool = True, pods=("falco-a", "falco-b")) -> None:
    labels = m.SELECTOR
    fake.objects["daemonsets.apps"][(NS, "falco")] = {
        "metadata": {"name": "falco", "namespace": NS, "labels": labels},
        "spec": {
            "selector": {"matchLabels": labels},
            "template": {"spec": {
                "containers": [{"name": "falco", "image": m.IMAGE}],
                "volumes": [{"name": "falco-yaml", "configMap": {"name": "falco"}}],
            }},
        },
        "status": {"desiredNumberScheduled": 2, "numberReady": 1},
    }  # fmt: skip
    for name in pods:
        fake.pods[(NS, name)] = {
            "metadata": {"name": name, "namespace": NS, "labels": labels},
            "spec": {"containers": [{"name": "falco"}, {"name": "falcoctl-artifact-follow"}]},
            "status": {"containerStatuses": [{"name": "falco", "state": {"running": {}}}]},
        }
    fake.objects["configmaps"][(NS, "falco")] = {
        "metadata": {"name": "falco", "namespace": NS},
        "data": {"falco.yaml": m.falco_yaml(k8saudit)},
    }
    fake.objects["services"][(NS, m.WEBHOOK)] = {
        "metadata": {"name": m.WEBHOOK, "namespace": NS},
        "spec": {"ports": [{"port": 9765, "targetPort": 9765, "nodePort": 31965}]},
    }
    for name, role in (("worker", {}), ("cp", {"node-role.kubernetes.io/control-plane": ""})):
        fake.objects["nodes"][("", name)] = {
            "metadata": {"name": name, "labels": role},
            "status": {"addresses": [{"type": "InternalIP", "address": f"172.18.0.{len(name)}"}]},
        }


def alert(rule: str, time: str, source: str = "syscall", **fields) -> str:
    fields = {"evt.time": 1, **fields}
    return json.dumps({"hostname": "n", "output": f"{rule} seen", "output_fields": fields,
                       "priority": "Warning", "rule": rule, "source": source, "tags": [],
                       "time": time})  # fmt: skip


def at(seconds: int) -> str:
    return f"2026-01-01T00:00:{seconds:02d}.123456789Z"


async def ask(env, path: str, **body):  # noqa: F811
    r = await env.client.post(f"/internal/{path.format(id=env.ids['dev-a'])}", json=body)
    return r.status_code, r.json()


async def test_state_before_and_after_falco(falco):
    fake = falco.fakes["dev-a"]
    r = await falco.client.get(f"/internal/falco/{falco.ids['dev-a']}/state")
    assert r.status_code == 200
    assert r.json()["installed"] is False and r.json()["self_run"] is True
    assert r.json()["k8saudit"]["enabled"] is False
    seed(fake)
    fake.logs[(NS, "falco-a", "falco", False)] = [
        "Mon Jan  1 00:00:00 2026: Falco version 0.45.2",
        alert("Read sensitive file untrusted", at(1)),
        alert("Attach to cluster-admin Role", at(3), "k8s_audit", **{"ka.user.name": "kim"}),
    ]
    fake.logs[(NS, "falco-b", "falco", False)] = [alert("Terminal shell in container", at(5))]
    answer = (await falco.client.get(f"/internal/falco/{falco.ids['dev-a']}/state")).json()
    assert answer["installed"] and answer["version"] == m.VERSION and answer["namespace"] == NS
    assert (answer["nodes_total"], answer["nodes_running"]) == (2, 1)
    assert answer["last_alert_at"] == at(5)
    audit = answer["k8saudit"]
    assert audit["enabled"] and audit["receiving"] and audit["last_event_at"] == at(3)
    assert "server: http://172.18.0.2:31965/k8s-audit" in audit["webhook_config_yaml"]
    assert audit["apiserver_flags"] == m.APISERVER_FLAGS and "kind: Policy" in audit["policy_yaml"]


async def test_state_without_the_audit_plugin_or_on_a_managed_cluster(falco, monkeypatch):
    seed(falco.fakes["dev-a"], k8saudit=False)
    url = f"/internal/falco/{falco.ids['dev-a']}/state"
    audit = (await falco.client.get(url)).json()["k8saudit"]
    assert audit == {"enabled": False, "receiving": False, "last_event_at": None,
                     "policy_yaml": None, "webhook_config_yaml": None,
                     "apiserver_flags": []}  # fmt: skip
    registry = falco.app.state.registry
    get = registry.get

    async def managed(cluster_id):
        return dataclasses.replace(await get(cluster_id), provider=Provider.GKE)

    monkeypatch.setattr(registry, "get", managed)
    answer = (await falco.client.get(url)).json()
    assert answer["self_run"] is False and answer["k8saudit"] is None
    assert (await falco.client.get("/internal/falco/nope/state")).status_code == 404


async def test_alerts_page_after_the_cursor_without_copies(falco):
    fake = falco.fakes["dev-a"]
    seed(fake)
    shared = {"proc.cmdline": "cat /etc/shadow", "container.id": "abc", "user.name": "root"}
    fake.logs[(NS, "falco-a", "falco", False)] = [
        (1, "a startup line"),
        (2, alert("Read sensitive file untrusted", at(2), **shared,
                  **{"k8s.pod.name": "logger", "k8s.ns.name": "demo"})),
        (4, alert("Terminal shell in container", at(4))),
        (5, alert("Terminal shell in container", at(5))),
    ]  # fmt: skip
    # The other node of a kind cluster sees the same call, without the pod.
    copy = alert("Read sensitive file untrusted", "2026-01-01T00:00:02.123456999Z", **shared)
    fake.logs[(NS, "falco-b", "falco", False)] = [(3, copy)]
    status, page = await ask(falco, "falco/{id}/alerts", after=START, limit=2)
    assert status == 200, page
    first, second = page["alerts"]
    assert first["rule"] == "Read sensitive file untrusted" and first["source"] == "syscall"
    assert first["fields"]["k8s_pod"] == "logger" and first["fields"]["k8s_ns"] == "demo"
    assert first["fields"]["proc_cmdline"] == "cat /etc/shadow"
    assert second["time"] == at(4)
    _, rest = await ask(falco, "falco/{id}/alerts", after=page["cursor"], limit=2)
    assert [a["time"] for a in rest["alerts"]] == [at(5)]
    _, done = await ask(falco, "falco/{id}/alerts", after=rest["cursor"], limit=2)
    assert done["alerts"] == [] and done["cursor"] > rest["cursor"]  # up to now, less SETTLE
    _, done = await ask(falco, "falco/{id}/alerts", after=done["cursor"], limit=2)
    assert done["alerts"] == []


async def test_first_read_and_the_byte_cap(falco, monkeypatch):
    fake = falco.fakes["dev-a"]
    seed(fake, pods=("falco-a",))
    monkeypatch.setattr(reads, "FIRST_READ", timedelta(days=36500))
    fake.logs[(NS, "falco-a", "falco", False)] = [(i, alert(f"r{i}", at(i))) for i in range(6)]
    _, page = await ask(falco, "falco/{id}/alerts", after=None, limit=500)
    assert len(page["alerts"]) == 6
    line = len(f"{at(0)} {alert('r0', at(0))}\n")
    monkeypatch.setattr(reads, "MAX_LOG_BYTES", line * 2)  # two lines after the cursor a read
    _, page = await ask(falco, "falco/{id}/alerts", after=START, limit=500)
    assert [a["rule"] for a in page["alerts"]] == ["r0", "r1", "r2"]  # r0 is the cursor's time
    _, page = await ask(falco, "falco/{id}/alerts", after=page["cursor"], limit=500)
    assert [a["rule"] for a in page["alerts"]] == ["r3", "r4"]


async def test_a_busy_second_before_the_cursor_never_stops_the_reads(falco, monkeypatch):
    fake = falco.fakes["dev-a"]
    seed(fake, pods=("falco-a",))
    busy = [(1 + i / 10, alert(f"b{i}", at(1))) for i in range(5)]  # all in the cursor's second
    fake.logs[(NS, "falco-a", "falco", False)] = [*busy, (2, alert("next", at(2)))]
    _, page = await ask(falco, "falco/{id}/alerts", after=START, limit=5)
    assert len(page["alerts"]) == 5
    line = len(f"{at(0)} {alert('b0', at(1))}\n")
    monkeypatch.setattr(reads, "MAX_LOG_BYTES", line)
    _, page = await ask(falco, "falco/{id}/alerts", after=page["cursor"], limit=5)
    assert [a["rule"] for a in page["alerts"]] == ["next"]


async def test_reads_wait_for_late_lines_and_read_a_restarted_pod(falco, monkeypatch):
    fake = falco.fakes["dev-a"]
    seed(fake, pods=("falco-a",))
    status = fake.pods[(NS, "falco-a")]["status"]["containerStatuses"][0]
    status["lastState"] = {"terminated": {"finishedAt": "2026-01-01T00:00:02Z"}}
    fake.logs[(NS, "falco-a", "falco", True)] = [(1, alert("before the crash", at(1)))]
    fake.logs[(NS, "falco-a", "falco", False)] = [(3, alert("r3", at(3))), (6, alert("r6", at(6)))]
    settled = reads.ts_key("2026-01-01T00:00:04Z"), "2026-01-01T00:00:04Z"
    monkeypatch.setattr(reads, "_settled", lambda: settled)  # now is 00:00:14
    _, page = await ask(falco, "falco/{id}/alerts", after=START, limit=500)
    assert [a["rule"] for a in page["alerts"]] == ["before the crash", "r3"]
    _, page = await ask(falco, "falco/{id}/alerts", after=page["cursor"], limit=500)
    assert page["alerts"] == [] and page["cursor"] == "2026-01-01T00:00:04Z|"
    monkeypatch.undo()
    _, page = await ask(falco, "falco/{id}/alerts", after=page["cursor"], limit=500)
    assert [a["rule"] for a in page["alerts"]] == ["r6"]


async def test_alert_refusals(falco):
    status, answer = await ask(falco, "falco/{id}/alerts", after=START)
    assert status == 404 and answer["detail"]["code"] == "not_installed"
    seed(falco.fakes["dev-a"])
    for bad in ("nope", "2026-01-01T00:00:00Z|a b", "2026-01-01T00:00:00Z|a,b", "|"):
        status, answer = await ask(falco, "falco/{id}/alerts", after=bad)
        assert status == 422 and answer["detail"]["code"] == "invalid", bad


def event(uid: str, ts: str, **more) -> dict:
    return {
        "metadata": {"uid": uid, "namespace": "demo", "name": f"web.{uid}"},
        "involvedObject": {"kind": "Pod", "name": "web-1", "namespace": "demo"},
        "type": "Warning", "reason": "BackOff", "message": "Back-off restarting " + "x" * 600,
        "lastTimestamp": ts, **more,
    }  # fmt: skip


async def test_events_page_after_the_cursor(falco):
    fake = falco.fakes["dev-a"]
    fake.events.extend([
        event("u-3", "2026-01-01T00:00:02Z", count=4),
        event("u-1", "2026-01-01T00:00:01Z"),
        event("u-2", "2026-01-01T00:00:02Z"),
        {"metadata": {"uid": "u-4"}, "eventTime": "2026-01-01T00:00:03.000001Z",
         "series": {"count": 7, "lastObservedTime": "2026-01-01T00:00:04.5Z"}},
    ])  # fmt: skip
    status, page = await ask(falco, "events/{id}", after=None, limit=2)
    assert status == 200, page
    assert [e["uid"] for e in page["events"]] == ["u-1", "u-2"]
    assert page["events"][0] == {
        "uid": "u-1", "time": "2026-01-01T00:00:01Z", "type": "Warning", "reason": "BackOff",
        "namespace": "demo", "kind": "Pod", "name": "web-1",
        "message": ("Back-off restarting " + "x" * 600)[:500], "count": 1,
    }  # fmt: skip
    _, rest = await ask(falco, "events/{id}", after=page["cursor"], limit=2)
    assert [(e["uid"], e["count"]) for e in rest["events"]] == [("u-3", 4), ("u-4", 7)]
    assert rest["events"][1]["time"] == "2026-01-01T00:00:04.5Z"
    _, done = await ask(falco, "events/{id}", after=rest["cursor"], limit=2)
    assert done == {"events": [], "cursor": rest["cursor"]}
