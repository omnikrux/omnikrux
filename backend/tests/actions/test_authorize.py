"""Roles and scopes in the Kubernetes app: who sees which cluster and namespace, and who may act."""

import httpx
import pytest

from omnikrux.actions import authz
from omnikrux.metrics.models import ClusterMetrics, NodeSize, Usage
from omnikrux.security.identity import SCOPE_KEY, Grant, Identity, scopes
from omnikrux.watch.api import _visible
from tests.actions.clusters import records, target


def person(*grants: Grant, kind: str = "user") -> Identity:
    return Identity(kind, "p1", "Pat", "pat@example.test", "sso", tuple(grants))


def as_caller(env, identity: Identity) -> httpx.AsyncClient:
    """A client whose requests carry `identity`, as the hub's `IdentityFromHub` leaves it."""

    async def app(scope, receive, send):
        await env.app(scope | {SCOPE_KEY: identity}, receive, send)

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


async def plan(client, env, action="scale", cluster="dev-a", **target_):
    body = {"action": action, "target": target(env, cluster, **target_), "params": {"replicas": 3}}
    return await client.post("/api/actions/plan", json=body)


async def test_authorize_needs_operator_in_scope(env):
    dev_a, prod = env.ids["dev-a"], env.ids["prod-east"]
    registry = env.app.state.registry
    viewer = person(Grant("viewer", "kubernetes", dev_a))
    in_demo = person(Grant("operator", "kubernetes", dev_a, "demo"))

    async def refused(identity, namespace="demo", cluster=dev_a):
        try:
            await authz.authorize(identity, registry, "scale", cluster, namespace, "x", "web")
        except authz.NotAllowed as exc:
            return exc.status, exc.message
        return None

    assert await refused(None) is None  # the all-in-one process
    assert await refused(in_demo) is None
    assert await refused(person(Grant("admin", "kubernetes"))) is None
    assert await refused(viewer) == (403, "You need Operator on demo in dev-a.")
    assert await refused(in_demo, "other") == (403, "You need Operator on other in dev-a.")
    assert await refused(in_demo, None) == (403, "You need Operator on dev-a.")  # cluster-wide
    assert await refused(viewer, cluster=prod) == (404, "Unknown cluster")
    assert await refused(person(Grant("operator", "monitoring"))) == (404, "Unknown cluster")


async def test_viewer_cannot_act_and_never_sees_another_cluster(env):
    viewer = person(Grant("viewer", "kubernetes", env.ids["dev-a"]))
    async with as_caller(env, viewer) as client:
        r = await plan(client, env)
        assert r.status_code == 403
        assert r.json()["detail"] == {
            "code": "forbidden",
            "message": "You need Operator on demo in dev-a.",
            "app": "kubernetes",
            "role": "operator",
        }
        r = await plan(client, env, cluster="prod-east")
        assert (r.status_code, r.json()) == (404, {"detail": "Unknown cluster"})

        # Reads: the cluster list, the kinds, an object's YAML and the counts.
        names = {c["name"] for c in (await client.get("/api/clusters")).json()}
        assert names == {"dev-a"}
        kinds = (await client.get("/api/kinds")).json()
        assert set(kinds["clusters"]) == {env.ids["dev-a"]}
        assert all(k["clusters"] == [env.ids["dev-a"]] for k in kinds["kinds"])
        prod = env.ids["prod-east"]
        yaml_path = "/resources/deployments.apps/web/yaml?namespace=demo"
        r = await client.get(f"/api/clusters/{prod}{yaml_path}")
        assert (r.status_code, r.json()) == (404, {"detail": "Unknown cluster"})
        r = await client.get(f"/api/clusters/{env.ids['dev-a']}{yaml_path}")
        assert r.status_code == 200
        r = await client.get(f"/api/clusters/{prod}/kind-counts?kinds=deployments.apps")
        assert r.status_code == 404
    assert await records(env) == []


async def test_operator_acts_and_the_audit_names_them(env):
    operator = person(Grant("operator", "kubernetes", env.ids["dev-a"], "demo"))
    async with as_caller(env, operator) as client:
        r = await plan(client, env)
        assert r.status_code == 200, r.text
        plan_id = r.json()["plan_id"]
        r = await client.post(f"/api/actions/{plan_id}/apply", json={})
        assert r.status_code == 200, r.text
    [record] = await records(env)
    assert (record.actor, record.action, record.outcome) == (
        "pat@example.test",
        "scale",
        "succeeded",
    )


async def test_grant_removed_between_review_and_apply_refuses(env):
    dev_a = env.ids["dev-a"]
    async with as_caller(env, person(Grant("operator", "kubernetes", dev_a))) as client:
        plan_id = (await plan(client, env)).json()["plan_id"]
    async with as_caller(env, person(Grant("viewer", "kubernetes", dev_a))) as client:
        r = await client.post(f"/api/actions/{plan_id}/apply", json={})
    assert r.status_code == 403
    assert await records(env) == []


async def test_token_with_viewer_reads_and_is_refused_a_delete(env):
    token = person(Grant("viewer", "kubernetes"), kind="token")
    dev_a = env.ids["dev-a"]
    async with as_caller(env, token) as client:
        r = await client.get(f"/api/clusters/{dev_a}/kind-counts?kinds=deployments.apps")
        assert r.json() == {"deployments.apps": 1}
        r = await plan(client, env, action="delete")
        assert r.status_code == 403
        assert r.json()["detail"]["message"] == "You need Operator on demo in dev-a."


async def test_namespace_viewer_sees_only_that_namespace(env):
    dev_a = env.ids["dev-a"]
    env.fakes["dev-a"].objects["deployments.apps"][("other", "api")] = {
        "metadata": {"name": "api", "namespace": "other", "uid": "u-api"}
    }
    viewer = person(Grant("viewer", "kubernetes", dev_a, "demo"))
    async with as_caller(env, viewer) as client:
        counts = f"/api/clusters/{dev_a}/kind-counts?kinds=deployments.apps,namespaces"
        assert (await client.get(counts)).json() == {"deployments.apps": 1, "namespaces": None}
        r = await client.get(
            f"/api/clusters/{dev_a}/resources/deployments.apps/api/yaml?namespace=other"
        )
        assert r.status_code == 403
        assert r.json()["detail"]["message"] == "You need Viewer on other in dev-a."
        r = await client.get(f"/api/clusters/{dev_a}/resources/namespaces/demo/yaml")
        assert r.status_code == 200  # their own Namespace object
        r = await client.get(f"/api/clusters/{dev_a}/resources/namespaces/other/yaml")
        assert r.status_code == 403


@pytest.mark.parametrize(
    ("msg", "out"),
    [
        ({"type": "cluster_status", "cluster_id": "b", "state": "ok"}, None),
        ({"type": "cluster_status", "cluster_id": "a", "state": "ok"}, "same"),
        ({"type": "upsert", "cluster_id": "a", "row": {"namespace": "x", "uid": "1"}}, None),
        ({"type": "upsert", "cluster_id": "a", "row": {"namespace": "demo", "uid": "1"}}, "same"),
        ({"type": "delete", "cluster_id": "a", "uid": "1"}, None),  # never sent: says nothing
    ],
)
def test_watch_messages_follow_the_scope(msg, out):
    viewer = person(Grant("viewer", "kubernetes", "a", "demo"))
    seen = scopes(viewer, "kubernetes")
    assert _visible(msg, viewer, seen, "pods", set()) == (msg if out == "same" else None)


def test_watch_delete_goes_only_for_a_row_that_was_sent():
    viewer = person(Grant("viewer", "kubernetes", "a", "demo"))
    seen, sent = scopes(viewer, "kubernetes"), set()
    upsert = {"type": "upsert", "cluster_id": "a", "row": {"namespace": "demo", "uid": "1"}}
    delete = {"type": "delete", "cluster_id": "a", "uid": "1"}
    assert _visible(upsert, viewer, seen, "pods", sent) == upsert
    assert _visible(delete, viewer, seen, "pods", sent) == delete
    assert _visible(delete, viewer, seen, "pods", sent) is None  # once


def test_watch_snapshot_keeps_only_seen_rows():
    viewer = person(Grant("viewer", "kubernetes", "a", "demo"))
    rows = [{"namespace": "demo", "uid": "1"}, {"namespace": "x", "uid": "2"}]
    msg = {"type": "snapshot", "cluster_id": "a", "rows": rows, "part": 0, "last": True}
    out = _visible(msg, viewer, scopes(viewer, "kubernetes"), "pods", set())
    assert out == msg | {"rows": rows[:1]}
    namespaces = [{"namespace": None, "name": "demo"}, {"namespace": None, "name": "x"}]
    out = _visible(
        msg | {"rows": namespaces}, viewer, scopes(viewer, "kubernetes"), "namespaces", set()
    )
    assert out["rows"] == namespaces[:1]


async def test_namespace_viewer_gets_only_its_namespaces_usage(env, monkeypatch):
    dev_a = env.ids["dev-a"]
    use = Usage(cpu_m=1, memory_b=1, at="t", window_s=1.0, stale=False)
    found = ClusterMetrics(
        state="ok",
        items={"demo/web": use, "other/db": use},
        nodes={"n1": NodeSize(cpu_m=1, memory_b=1)},
    )

    async def get(cluster_id, kind):
        return found

    monkeypatch.setattr(env.app.state.metrics, "get", get)
    async with as_caller(env, person(Grant("viewer", "kubernetes", dev_a, "demo"))) as client:
        pods = (await client.get("/api/metrics/pods")).json()["clusters"]
        nodes = (await client.get("/api/metrics/nodes")).json()["clusters"]
    assert list(pods) == [dev_a]
    assert list(pods[dev_a]["items"]) == ["demo/web"] and pods[dev_a]["nodes"] == {}
    assert nodes == {}  # node usage needs the whole cluster


async def test_a_monitoring_only_person_still_gets_the_clusters(env):
    async with as_caller(env, person(Grant("operator", "monitoring"))) as client:
        assert len((await client.get("/api/clusters")).json()) == len(env.ids)
    async with as_caller(env, person(Grant("viewer", "email"))) as client:
        assert (await client.get("/api/clusters")).json() == []
