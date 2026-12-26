"""A cluster marked read only refuses every way to change it: at the plan, when a plan made before
is applied or approved, for terminals, debug containers and node shells, and for everyone who isn't
a person that unlocked it. Reading keeps working. Who may unlock: `tests/hub/test_unlocks.py`."""

import asyncio
from dataclasses import replace

import httpx
import pytest
from fastapi import HTTPException

from omnikrux.actions.pipeline import ACTIONS, Target, make_plan
from omnikrux.exec import api as exec_api
from omnikrux.exec.debug import NODE_SHELL_LABEL
from omnikrux.kube.tokens import ClusterUnavailable
from omnikrux.kubernetes.falco.routes import router as falco_router
from omnikrux.kubernetes.wazuh.routes import router as wazuh_router
from omnikrux.security.identity import ACTING, HEADER, Identity, IdentityFromHub
from omnikrux.stream_sessions import StreamSession, StreamStopped
from tests.actions.clusters import plan, records, target
from tests.actions.test_approvals import WHY, ask, decide, operator, replicas, switch  # noqa: F401
from tests.exec.test_api import until_stdout
from tests.exec.test_session import BrowserSocket
from tests.fakekube import FakeResource
from tests.logs.test_stream import pod


def caller(env, identity: Identity | None) -> httpx.AsyncClient:
    """A client the way an app is reached: its identity in the hub's header."""
    headers = {HEADER: identity.encode()} if identity else {}
    gate = IdentityFromHub(env.app)

    async def app(scope, receive, send):
        await gate(scope | {"app": env.app}, receive, send)

    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver", headers=headers)


def holding(env, pid: str, cluster: str = "dev-a", **kw) -> Identity:
    return replace(operator(env, pid, cluster, **kw), ref=f"ref-{pid}")


@pytest.fixture
def unlocked(env):
    """The refs that unlocked the cluster, as the hub would answer; "down": it can't."""
    refs: set[str] = set()

    async def ask_hub(cluster_id: str, ref: str) -> bool:
        if "down" in refs:
            raise ClusterUnavailable("The hub is not answering.")
        return ref in refs

    env.app.state.registry.unlocked = ask_hub
    return refs


async def set_lock(env, on: bool = True, cluster: str = "dev-a") -> None:
    await env.app.state.registry.set_read_only(env.ids[cluster], on)


def refused(r) -> bool:
    return r.status_code == 423 and r.json()["detail"]["code"] == "cluster_locked"


def writes(env) -> list:
    return [r for r in env.fakes["dev-a"].requests if r[0] not in ("GET", "HEAD")]


# Every action of the Kubernetes app; Falco, Wazuh and Monitoring's own go through the same
# `make_plan` and have their tests below.
CHANGES = {
    "edit": {},
    "scale": {},
    "restart": {},
    "rollback": {},
    "delete": {},
    "evict": {"kind_key": "pods", "name": "web-a"},
    "cordon": {"kind_key": "nodes", "namespace": None, "name": "n1"},
    "uncordon": {"kind_key": "nodes", "namespace": None, "name": "n1"},
    "drain": {"kind_key": "nodes", "namespace": None, "name": "n1"},
    "suspend": {"kind_key": "cronjobs.batch"},
    "resume": {"kind_key": "cronjobs.batch"},
    "run_now": {"kind_key": "cronjobs.batch"},
    "argo_refresh": {"kind_key": "applications.argoproj.io"},
    "argo_sync": {"kind_key": "applications.argoproj.io"},
    "flux_reconcile": {"kind_key": "helmreleases.helm.toolkit.fluxcd.io"},
    "create": {"kind_key": "configmaps"},
}


def test_every_registered_action_is_in_the_list():
    installs = {a for a in ACTIONS if a.startswith(("falco", "wazuh", "monitoring"))}
    assert set(ACTIONS) - installs == set(CHANGES)


@pytest.mark.parametrize("action", CHANGES)
async def test_no_change_can_be_planned(env, action):
    env.fakes["dev-a"].resources += [
        FakeResource("argoproj.io", "v1alpha1", "applications", "Application", True),
        FakeResource("helm.toolkit.fluxcd.io", "v2", "helmreleases", "HelmRelease", True),
    ]
    await set_lock(env)
    r = await plan(env, action, "dev-a", {}, **CHANGES[action])
    assert refused(r), r.text
    [record] = await records(env)
    assert (record.action, record.outcome) == (action, "failed")
    assert "read only" in record.message
    assert not writes(env)


async def test_a_paste_is_refused(env):
    await set_lock(env)
    body = {"cluster_id": env.ids["dev-a"], "namespace": "demo", "yaml": "kind: ConfigMap"}
    assert refused(await env.client.post("/api/actions/create-review", json=body))


async def test_a_plan_made_before_the_lock_waits_for_an_unlock(env, unlocked):
    pat = holding(env, "pat")
    async with caller(env, pat) as client:
        body = {"action": "scale", "target": target(env), "params": {"replicas": 3}}
        planned = (await client.post("/api/actions/plan", json=body)).json()
        await set_lock(env)
        path = f"/api/actions/{planned['plan_id']}/apply"
        assert refused(await client.post(path, json={}))
        assert replicas(env, "dev-a") == 2
        unlocked.add(pat.ref)
        assert (await client.post(path, json={})).json()["outcome"] == "succeeded"
        assert replicas(env, "dev-a") == 3
        unlocked.clear()  # the time is over
        assert refused(await client.post("/api/actions/plan", json=body))
    assert [r.outcome for r in await records(env)] == ["failed", "succeeded", "failed"]


async def test_a_token_can_not_apply_a_plan_made_before_the_lock(env, unlocked):
    token = replace(holding(env, "bot"), kind="token")
    unlocked.add(token.ref)
    async with caller(env, token) as client:
        body = {"action": "scale", "target": target(env), "params": {"replicas": 3}}
        planned = (await client.post("/api/actions/plan", json=body)).json()
        await set_lock(env)
        assert refused(await client.post(f"/api/actions/{planned['plan_id']}/apply", json={}))
    assert replicas(env, "dev-a") == 2


@pytest.mark.parametrize("who", ["another person", "token", "assistant", "nobody", "no ref"])
async def test_an_unlock_opens_the_cluster_for_nobody_else(env, unlocked, who):
    pat = holding(env, "pat")
    unlocked.add(pat.ref)
    other = {
        "another person": holding(env, "sam"),
        "token": replace(pat, kind="token"),  # even with the person's own ref
        "assistant": replace(pat, kind="assistant"),
        "nobody": None,
        "no ref": replace(pat, ref=None),
    }[who]
    await set_lock(env)
    async with caller(env, other) as client:
        body = {"action": "restart", "target": target(env)}
        r = await client.post("/api/actions/plan", json=body)
    assert refused(r), r.text
    if who in ("token", "assistant"):
        assert "can't unlock it" in r.json()["detail"]["message"]


async def test_refuses_when_the_hub_cannot_say(env, unlocked):
    await set_lock(env)
    unlocked.add("down")
    async with caller(env, holding(env, "pat")) as client:
        body = {"action": "restart", "target": target(env)}
        r = await client.post("/api/actions/plan", json=body)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "hub_unreachable"


async def test_the_approver_must_unlock_too(env, switch, unlocked):  # noqa: F811
    _, asked = await ask(env, operator(env, "pat"))
    request_id = asked.json()["request_id"]
    await set_lock(env, cluster="prod-east")
    sam = holding(env, "sam", "prod-east")
    assert refused(await decide(env, sam, request_id, "approve", WHY))
    assert replicas(env) == 2
    unlocked.add(sam.ref)
    async with caller(env, sam) as client:  # the request still waits
        path = f"/api/actions/requests/{request_id}/approve"
        r = await client.post(path, json={"reason": WHY})
    assert r.status_code == 200, r.text
    assert replicas(env) == 3


async def test_falco_and_wazuh_plans_are_refused(env):
    env.app.include_router(falco_router)
    env.app.include_router(wazuh_router)
    await set_lock(env)
    async with caller(env, holding(env, "pat")) as client:
        falco = await client.post(f"/internal/falco/{env.ids['dev-a']}/plan", json={})
        body = {"cluster_id": env.ids["dev-a"], "kind": "install"}
        wazuh = await client.post("/internal/wazuh/plan", json=body)
    assert refused(falco), falco.text
    assert refused(wazuh), wazuh.text


async def test_a_plan_another_app_builds_is_refused(env):
    """Monitoring calls `make_plan` itself (installs, contacts, rules), without the request."""
    await set_lock(env)
    with pytest.raises(HTTPException) as refusal:
        await make_plan(
            env.app.state,
            actor="pat",
            action="restart",
            handler=ACTIONS["restart"],
            target=Target(**target(env)),
            params={},
        )
    assert refusal.value.status_code == 423


@pytest.mark.parametrize("path", ["pods/demo/web-a/debug", "nodes/n1/shell"])
async def test_debug_containers_and_node_shells_are_refused(env, path):
    env.fakes["dev-a"].pods[("demo", "web-a")] = pod("web-a")
    await set_lock(env)
    r = await env.client.post(f"/api/clusters/{env.ids['dev-a']}/{path}", json={})
    assert refused(r), r.text
    assert not writes(env)


def terminal(env) -> tuple[BrowserSocket, asyncio.Task]:
    env.fakes["dev-a"].pods[("demo", "web-a")] = pod("web-a")
    ws = BrowserSocket(env.app)
    run = exec_api.exec_shell(
        ws, cluster=env.ids["dev-a"], namespace="demo", pod="web-a", container=None, command=None
    )
    return ws, asyncio.create_task(asyncio.wait_for(run, 10))


async def test_a_terminal_does_not_open(env):
    await set_lock(env)
    ws, handler = terminal(env)
    await handler
    assert ws.closed[0] == 4423
    assert not env.fakes["dev-a"].execs
    [record] = await records(env)
    assert (record.action, record.outcome) == ("shell", "failed")


@pytest.mark.parametrize(("hub", "code"), [("up", 4423), ("down", 1011)])
async def test_a_refused_terminal_deletes_no_node_shell_pod(env, unlocked, hub, code):
    unlocked.add(hub)
    ACTING.set(holding(env, "pat"))
    env.fakes["dev-a"].pods[("demo", "web-a")] = pod("web-a", labels={NODE_SHELL_LABEL: "true"})
    await set_lock(env)
    ws = BrowserSocket(env.app)
    await exec_api.exec_shell(
        ws,
        cluster=env.ids["dev-a"],
        namespace="demo",
        pod="web-a",
        container=None,
        command=None,
        cleanup_pod=True,
    )
    assert ws.closed[0] == code
    assert not writes(env)


async def test_an_open_terminal_closes_when_the_hub_never_answers(env, unlocked, monkeypatch):
    """The hub went away right after the terminal opened: nobody can say it is still unlocked."""
    monkeypatch.setattr(exec_api, "WATCH_SECONDS", 0.02)

    async def no_answer(cluster_id):
        raise ClusterUnavailable("The hub is not answering.")

    monkeypatch.setattr(env.app.state.registry, "get", no_answer)
    session = StreamSession(env.ids["dev-a"], None, cleanup_pod=False)
    await asyncio.wait_for(exec_api.close_when_locked(env.app.state, session, True), 5)
    with pytest.raises(StreamStopped):
        session.check_stopped()


async def test_an_open_terminal_closes_when_the_cluster_locks(env, monkeypatch):
    monkeypatch.setattr(exec_api, "WATCH_SECONDS", 0.02)
    ws, handler = terminal(env)
    ws.type({"type": "stdin", "data": "still here"})
    await until_stdout(ws, "still here")
    await set_lock(env)
    await handler
    assert ws.closed[0] == 4423
    assert exec_api.LOCKED_AGAIN.message in str(ws.sent[-1]) + str(ws.closed)
    [record] = await records(env)
    assert (record.outcome, record.message) == ("ended", exec_api.LOCKED_AGAIN.message)


async def test_reading_keeps_working(env):
    env.fakes["dev-a"].pods[("demo", "web-a")] = pod("web-a")
    await set_lock(env)
    r = await env.client.get(f"/api/clusters/{env.ids['dev-a']}/pods/demo/web-a/yaml")
    assert r.status_code == 200, r.text
    # and the cluster next to it stays open
    assert (await plan(env, "restart", "dev-b")).status_code == 200
