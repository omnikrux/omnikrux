"""X83: the Kubernetes assistant pack keeps the contract, points only at routes that exist, and
every change it offers is a dry run: planning applies nothing and writes no audit record."""

import re

import pytest

from omnikrux.appkit_assistant import fill_path, validate_pack
from omnikrux.config import Settings
from omnikrux.kubernetes.assistant_pack import PACK
from omnikrux.kubernetes.main import PREFIXES
from omnikrux.main import create_app
from omnikrux.security.identity import Grant, Identity
from tests.actions.clusters import env, records, target  # noqa: F401
from tests.actions.test_authorize import as_caller
from tests.actions.test_delete import pod
from tests.actions.test_gitops import APP, APPS, KS, flux, seed

pack = validate_pack(PACK)


def test_the_pack_is_valid_and_its_prefix_is_declared():
    assert "/api/kubernetes" in PREFIXES
    assert pack.related is not None


async def test_the_pack_is_served(env):  # noqa: F811
    r = await env.client.get("/api/kubernetes/assistant/pack")
    assert r.status_code == 200 and r.json()["app"] == "kubernetes"


def test_every_read_tool_path_is_a_get_route_of_the_app():
    paths = create_app(Settings(kubeconfig="", in_container=False)).openapi()["paths"]
    routes = {(m.upper(), re.sub(r"\{[^}]+\}", "{}", p)) for p, ms in paths.items() for m in ms}
    for tool in pack.tools:
        assert ("GET", re.sub(r"\{[^}]+\}", "{}", tool.path)) in routes, tool.name
        args = {k: "x" for k in tool.args_schema.properties}
        fill_path("kubernetes", tool.path, args)


def test_every_change_kind_has_a_handler_and_its_plan_route():
    import omnikrux.actions  # noqa: F401  (registers the handlers)
    from omnikrux.actions.pipeline import ACTIONS

    for change in pack.changes:
        assert change.kind in ACTIONS, change.kind
        assert change.args_schema.properties["action"] == {"const": change.kind}
        assert change.plan.path == "/api/actions/plan"
    assert {c.kind for c in pack.changes if c.destructive} == {
        "scale",
        "restart",
        "rollback",
        "suspend",
        "cordon",
        "delete",
        "drain",
        "evict",
        "argo_sync",
        "flux_reconcile",
    }


BODIES = {
    "scale": ("deployments.apps", {"replicas": 5}),
    "restart": ("deployments.apps", {}),
    "rollback": ("deployments.apps", {"revision": 1}),
    "delete": ("deployments.apps", {}),
}


@pytest.mark.parametrize("kind", [c.kind for c in pack.changes])
async def test_planning_a_change_applies_nothing(env, kind):  # noqa: F811
    fake = env.fakes["dev-a"]
    if kind == "create":
        key, name, namespace = "namespaces", "fresh", None
        params = {"yaml": "apiVersion: v1\nkind: Namespace\nmetadata:\n  name: fresh\n"}
    elif kind == "evict":
        fake.pods[("demo", "p1")] = pod("p1", owner=("ReplicaSet", "web-rs"))
        key, params, name = "pods", {}, "p1"
    elif kind in ("cordon", "uncordon", "drain"):
        fake.objects["nodes"][("", "n1")] = {"metadata": {"name": "n1", "uid": "u-n"}}
        key, params, name = "nodes", {}, "n1"
    elif kind in ("suspend", "resume", "run_now"):
        fake.objects["cronjobs.batch"][("demo", "nightly")] = {
            "apiVersion": "batch/v1",
            "kind": "CronJob",
            "metadata": {
                "name": "nightly",
                "namespace": "demo",
                "uid": "u-cj",
                "resourceVersion": "5",
            },
            "spec": {
                "schedule": "0 3 * * *",
                "suspend": kind == "resume",
                "jobTemplate": {
                    "spec": {
                        "template": {
                            "spec": {
                                "restartPolicy": "Never",
                                "containers": [{"name": "run", "image": "busybox:1"}],
                            }
                        }
                    }
                },
            },
            "status": {},
        }
        key, params, name = "cronjobs.batch", {}, "nightly"
    elif kind in ("argo_refresh", "argo_sync"):
        seed(env, APPS, APP)
        key, params, name = APPS, {}, "shop"
    elif kind == "flux_reconcile":
        seed(env, KS, flux("Kustomization", "kustomize.toolkit.fluxcd.io/v1"))
        key, params, name = KS, {}, "shop"
    elif kind == "edit":
        key, name = "deployments.apps", "web"
        rv = fake.objects["deployments.apps"][("demo", "web")]["metadata"].get(
            "resourceVersion", "1"
        )
        params = {
            "yaml": "apiVersion: apps/v1\nkind: Deployment\nmetadata:\n  name: web\n  namespace: demo\n  resourceVersion: '{rv}'\nspec:\n  replicas: 4\n".replace(
                "{rv}", rv
            )
        }
    else:
        (key, params), name = BODIES[kind], "web"
    namespace = {"nodes": None, "namespaces": None, APPS: "argocd", KS: "flux"}.get(key, "demo")
    t = target(env, kind_key=key, name=name, namespace=namespace)
    r = await env.client.post(
        "/api/actions/plan", json={"action": kind, "target": t, "params": params}
    )
    assert r.status_code == (422 if kind == "rollback" else 200), r.text  # rollback: no revision 1
    # An edit asks the API server to check it with dryRun; nothing else is sent at all.
    assert [w["query"] for w in fake.writes] == ([{"dryRun": "All"}] if kind == "edit" else [])
    assert fake.created_objects == []
    assert fake.deletes == []
    assert await records(env) == []


def _viewer_in_demo(env):  # noqa: F811 (the fixture's name)
    grant = Grant("viewer", "kubernetes", cluster=env.ids["dev-a"], namespace="demo")
    return as_caller(env, Identity("user", "u-lena", "Lena", "Lena", "sso", (grant,)))


async def test_list_clusters_names_the_clusters_the_person_reads(env):  # noqa: F811
    # X101 ai-R13: the tools say to find the cluster id in the clusters list, so there is one
    r = await env.client.get("/api/kubernetes/assistant/clusters")
    assert r.status_code == 200
    assert {c["name"] for c in r.json()} == {"dev-a", "dev-b", "prod-east"}
    async with _viewer_in_demo(env) as viewer:
        [only] = (await viewer.get("/api/kubernetes/assistant/clusters")).json()
    assert (only["id"], only["name"], only["environment"]) == (
        env.ids["dev-a"],
        "dev-a",
        "development",
    )
    assert set(only) == {"id", "name", "environment", "provider", "state", "message"}


async def test_list_resources_reads_a_namespace_with_each_status(env):  # noqa: F811
    # X101 ai-R23: what runs in a namespace, with the status the console shows
    base = f"/api/clusters/{env.ids['dev-a']}/assistant/resources"
    r = await env.client.get(f"{base}/pods", params={"namespace": "demo"})
    assert r.status_code == 200, r.text
    [pod] = r.json()["items"]
    assert (pod["kind"], pod["namespace"], pod["name"]) == ("Pod", "demo", "web-1")
    assert pod["status"] and r.json()["more"] is False
    r = await env.client.get(f"{base}/deployments.apps", params={"namespace": "demo"})
    assert [d["name"] for d in r.json()["items"]] == ["web"]
    assert (await env.client.get(f"{base}/pods", params={"namespace": "../x"})).status_code == 422
    async with _viewer_in_demo(env) as viewer:
        assert (await viewer.get(f"{base}/pods", params={"namespace": "demo"})).status_code == 200
        # a namespace viewer reads neither the whole cluster, another namespace, nor nodes
        assert (await viewer.get(f"{base}/pods")).status_code == 403
        other = await viewer.get(f"{base}/pods", params={"namespace": "kube-system"})
        assert other.status_code == 403
        nodes = await viewer.get(f"{base}/nodes", params={"namespace": "demo"})
        assert nodes.status_code == 422
