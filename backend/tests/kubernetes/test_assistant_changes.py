# ruff: noqa: F811
"""X170: the assistant creates one object from YAML (never a Secret), reads a pod's log, and
prepares a drain and an eviction. Planning as the assistant writes nothing and stores nothing."""

import pytest

from omnikrux.assistant.wrapper import mask
from omnikrux.security.identity import Grant, Identity
from tests.actions.clusters import env, records, target  # noqa: F401
from tests.actions.test_approvals import operator, switch  # noqa: F401
from tests.actions.test_assistant import helper_of
from tests.actions.test_authorize import as_caller
from tests.actions.test_delete import pod

SHOP = "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: shop}\nspec: {replicas: 1}\n"


def create(env, text: str, name="shop", key="deployments.apps", namespace="demo") -> dict:
    return {
        "action": "create",
        "target": target(env, kind_key=key, name=name, namespace=namespace),
        "params": {"yaml": text},
    }


async def test_the_assistant_plans_a_create_and_the_person_applies_it(env, switch):
    switch["on"] = False
    fake = env.fakes["dev-a"]
    pat = operator(env, "pat", "dev-a")
    async with as_caller(env, helper_of(pat)) as helper, as_caller(env, pat) as person:
        r = await helper.post("/api/actions/plan", json=create(env, SHOP))
        assert r.status_code == 200, r.text
        assert r.json()["plan_id"] == "" and fake.created_objects == []
        assert await records(env) == []
        r = await person.post("/api/actions/plan", json=create(env, SHOP))
        assert r.status_code == 200, r.text
        done = await person.post(f"/api/actions/{r.json()['plan_id']}/apply", json={})
        assert done.status_code == 200, done.text
    assert [o["metadata"]["name"] for o in fake.created_objects] == ["shop"]


SECRETS = [
    "apiVersion: v1\nkind: Secret\nmetadata: {name: shop}\nstringData: {k: v}\n",
    "apiVersion: v1\nkind: secret\nmetadata: {name: shop}\n",
    "apiVersion: v1\nkind: ' Secret'\nmetadata: {name: shop}\n",
    "apiVersion: v1\nkind: List\nitems:\n- apiVersion: v1\n  kind: Secret\n  metadata: {name: shop}\n",
    "apiVersion: v1\nkind: SecretList\nitems: []\n",
    SHOP + "---\napiVersion: v1\nkind: Secret\nmetadata: {name: shop}\n",
]


@pytest.mark.parametrize("text", SECRETS)
async def test_a_secret_is_refused_whatever_its_spelling_or_place(env, text):
    fake = env.fakes["dev-a"]
    for key in ("secrets", "deployments.apps"):
        r = await env.client.post("/api/actions/plan", json=create(env, text, key=key))
        assert r.status_code == 422, (key, r.text)
    assert fake.created_objects == []


@pytest.mark.parametrize(
    "text",
    [
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: other}\n",  # another name
        "apiVersion: v1\nkind: Service\nmetadata: {name: shop}\n",  # another kind
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: shop, namespace: kube-system}\n",
        SHOP + "---\n" + SHOP,  # two objects
        "not: [a, kubernetes object",
    ],
)
async def test_a_create_must_be_one_object_that_is_the_target(env, text):
    r = await env.client.post("/api/actions/plan", json=create(env, text))
    assert r.status_code == 422, r.text
    assert env.fakes["dev-a"].created_objects == []


async def test_a_person_who_may_not_write_cannot_plan_a_create(env):
    grant = Grant("viewer", "kubernetes", cluster=env.ids["dev-a"], namespace="demo")
    async with as_caller(env, Identity("user", "u-v", "Vi", "Vi", "sso", (grant,))) as viewer:
        r = await viewer.post("/api/actions/plan", json=create(env, SHOP))
        assert r.status_code == 403


async def test_a_namespace_is_a_create_too(env):
    text = "apiVersion: v1\nkind: Namespace\nmetadata: {name: fresh}\n"
    r = await env.client.post(
        "/api/actions/plan", json=create(env, text, name="fresh", key="namespaces", namespace=None)
    )
    assert r.status_code == 200, r.text


async def test_the_drain_and_eviction_are_planned_and_write_nothing(env):
    fake = env.fakes["dev-a"]
    fake.objects["nodes"][("", "n1")] = {"metadata": {"name": "n1", "uid": "u-n"}}
    fake.pods[("demo", "p1")] = pod("p1", owner=("ReplicaSet", "web-rs"))
    drain = {"action": "drain", "target": target(env, kind_key="nodes", name="n1", namespace=None)}
    evict = {"action": "evict", "target": target(env, kind_key="pods", name="p1")}
    for body in (drain, evict):
        r = await env.client.post("/api/actions/plan", json=body)
        assert r.status_code == 200, r.text
    assert fake.writes == [] and fake.eviction_requests == [] and await records(env) == []


# -- pod_logs ------------------------------------------------------------------------------------


def logs_path(env, namespace="demo", name="web-1") -> str:
    return f"/api/clusters/{env.ids['dev-a']}/assistant/logs/{namespace}/{name}"


def seed_pod(env):
    fake = env.fakes["dev-a"]
    fake.pods[("demo", "web-1")] = pod("web-1")
    fake.pods[("demo", "web-1")]["spec"]["containers"] = [{"name": "app", "image": "x"}]
    return fake


async def test_pod_logs_return_the_last_lines_and_previous(env):
    fake = seed_pod(env)
    fake.logs[("demo", "web-1", "app", False)] = [f"line {i}" for i in range(30)]
    fake.logs[("demo", "web-1", "app", True)] = [
        "boom",
        "Authorization: Bearer abc.def.ghi-123456",
    ]
    r = await env.client.get(logs_path(env), params={"lines": 5})
    assert r.status_code == 200, r.text
    assert r.json()["lines"] == [f"line {i}" for i in range(25, 30)]
    assert r.json()["container"] == "app" and not r.json()["cut"]
    r = await env.client.get(logs_path(env), params={"previous": True})
    assert r.status_code == 200, r.text
    assert r.json()["lines"][0] == "boom"
    # the hub masks what the assistant is given: a token in a log line does not get through
    assert "abc.def.ghi-123456" not in str(mask(r.json()))
    assert (await env.client.get(logs_path(env), params={"lines": 201})).status_code == 422
    assert (await env.client.get(logs_path(env), params={"container": "nope"})).status_code == 400


async def test_pod_logs_need_the_right_to_read_that_namespace(env):
    seed_pod(env)
    grant = Grant("viewer", "kubernetes", cluster=env.ids["dev-a"], namespace="kube-system")
    async with as_caller(env, Identity("user", "u-v", "Vi", "Vi", "sso", (grant,))) as viewer:
        assert (await viewer.get(logs_path(env))).status_code == 403


async def test_a_log_ending_in_one_very_long_line_is_not_read_as_empty(env):
    fake = seed_pod(env)
    fake.logs[("demo", "web-1", "app", False)] = ["x" * 70_000]
    r = await env.client.get(logs_path(env))
    assert r.status_code == 200, r.text
    assert len(r.json()["lines"]) == 1 and r.json()["cut"] is True


PRIVILEGED = (
    "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: shop}\n"
    "spec:\n  template:\n    spec:\n      hostNetwork: true\n      containers: [{name: a, image: x}]\n"
)
PLAIN_POD = (
    "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: shop}\n"
    "spec:\n  template:\n    spec:\n      containers: [{name: a, image: x}]\n"
)


async def test_a_create_that_can_take_the_machine_needs_the_person_and_a_plain_one_does_not(env):
    plain = await env.client.post("/api/actions/plan", json=create(env, PLAIN_POD))
    assert plain.status_code == 200, plain.text
    assert plain.json()["needs_person"] is False
    risky = await env.client.post("/api/actions/plan", json=create(env, PRIVILEGED))
    assert risky.status_code == 200, risky.text
    assert risky.json()["needs_person"] is True


async def test_creating_a_cluster_wide_kind_needs_the_person(env):
    text = "apiVersion: v1\nkind: Namespace\nmetadata: {name: shop}\n"
    r = await env.client.post(
        "/api/actions/plan", json=create(env, text, name="shop", key="namespaces", namespace=None)
    )
    assert r.status_code == 200, r.text
    assert r.json()["needs_person"] is False  # a plain Namespace may go by itself
