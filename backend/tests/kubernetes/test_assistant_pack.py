"""X83: the Kubernetes assistant pack keeps the contract, points only at routes that exist, and
every change it offers is a dry run: planning applies nothing and writes no audit record."""

import re

import pytest

from omnikrux.appkit_assistant import fill_path, validate_pack
from omnikrux.config import Settings
from omnikrux.kubernetes.assistant_pack import PACK
from omnikrux.kubernetes.main import PREFIXES
from omnikrux.main import create_app
from tests.actions.clusters import env, records, target  # noqa: F401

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
    assert [c.kind for c in pack.changes if c.destructive] == ["delete"]


BODIES = {
    "scale": ("deployments.apps", {"replicas": 5}),
    "restart": ("deployments.apps", {}),
    "rollback": ("deployments.apps", {"revision": 1}),
    "delete": ("deployments.apps", {}),
}


@pytest.mark.parametrize("kind", [c.kind for c in pack.changes])
async def test_planning_a_change_applies_nothing(env, kind):  # noqa: F811
    fake = env.fakes["dev-a"]
    if kind in ("cordon", "uncordon"):
        fake.objects["nodes"][("", "n1")] = {"metadata": {"name": "n1", "uid": "u-n"}}
        key, params, name = "nodes", {}, "n1"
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
    t = target(env, kind_key=key, name=name, namespace=None if key == "nodes" else "demo")
    r = await env.client.post(
        "/api/actions/plan", json={"action": kind, "target": t, "params": params}
    )
    assert r.status_code == (422 if kind == "rollback" else 200), r.text  # rollback: no revision 1
    # An edit asks the API server to check it with dryRun; nothing else is sent at all.
    assert [w["query"] for w in fake.writes] == ([{"dryRun": "All"}] if kind == "edit" else [])
    assert fake.deletes == []
    assert await records(env) == []
