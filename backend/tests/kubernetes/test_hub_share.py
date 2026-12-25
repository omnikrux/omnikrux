"""X71: the attention list Kubernetes shares with the hub for one person."""

import re
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from omnikrux.hub.across import AttentionAnswer
from omnikrux.kube.client import make_api_client
from omnikrux.kubernetes import hub_share
from omnikrux.security.identity import SCOPE_KEY, Grant, Identity
from tests.fakekube import kubeconfig_for


@pytest.fixture(autouse=True)
def fresh_reads():
    hub_share._read_at.clear()
    yield
    hub_share._read_at.clear()


def pod(ns, name, **status):
    return {"metadata": {"namespace": ns, "name": name, "uid": name}, "status": status}


def waiting(reason):
    return {"phase": "Running", "containerStatuses": [{"state": {"waiting": {"reason": reason}}}]}


def person(*grants):
    return Identity("user", "u", "u", "u", "sso", tuple(grants), None)


async def ask(server, who, monkeypatch=None, down=(), calls=None, fail=None, search=None):
    @asynccontextmanager
    async def api(cluster_id):
        if calls is not None:
            calls.append(cluster_id)
        if fail:
            raise fail
        if cluster_id in down:
            raise ConnectionError("no route")
        client = await make_api_client(kubeconfig_for(server))
        try:
            yield client
        finally:
            await client.close()

    clusters = [SimpleNamespace(id=i, name=n) for i, n in (("c1", "Prod EU"), ("c2", "Lab"))]

    async def listed():
        return clusters

    request = SimpleNamespace(
        scope={SCOPE_KEY: who},
        app=SimpleNamespace(
            state=SimpleNamespace(
                registry=SimpleNamespace(list=listed), connections=SimpleNamespace(api=api)
            )
        ),
    )
    if search is not None:
        return await hub_share.search(request, search)
    body = await hub_share.attention(request)
    AttentionAnswer.model_validate(body)
    return body


def seed(server):
    server.pods.clear()
    server.pods[("shop", "web-1")] = pod("shop", "web-1", **waiting("CrashLoopBackOff"))
    server.pods[("shop", "img-1")] = pod("shop", "img-1", **waiting("ImagePullBackOff"))
    server.pods[("shop", "dead-1")] = pod("shop", "dead-1", phase="Failed", reason="Evicted")
    server.pods[("shop", "ok-1")] = pod(
        "shop",
        "ok-1",
        phase="Running",
        containerStatuses=[{"ready": True, "state": {"running": {}}}],
    )
    server.pods[("ops", "hidden-1")] = pod("ops", "hidden-1", **waiting("CrashLoopBackOff"))


async def test_failing_pods_for_who_may_see_them(fake_api):
    seed(fake_api)
    body = await ask(fake_api, person(Grant("viewer", "kubernetes", "c1", "shop")), down={"c2"})
    got = {i["title"]: i for i in body["items"] if i["label"] == "Pod"}
    assert set(got) == {
        "web-1 is CrashLoopBackOff",
        "img-1 is ImagePullBackOff",
        "dead-1 is Evicted",
    }
    assert got["web-1 is CrashLoopBackOff"]["severity"] == "critical"
    assert got["dead-1 is Evicted"]["severity"] == "critical"
    assert got["img-1 is ImagePullBackOff"]["severity"] == "warning"
    assert got["web-1 is CrashLoopBackOff"]["detail"] == "shop on Prod EU"
    assert (
        got["web-1 is CrashLoopBackOff"]["link"]
        == "#kind=pods?cluster=c1&namespace=shop&name=web-1"
    )
    assert body["partial"] == []  # c2 is not this person's to see


async def test_everything_for_an_admin_and_unreachable_cluster_is_a_gap(fake_api):
    seed(fake_api)
    body = await ask(fake_api, person(Grant("admin", "kubernetes")), down={"c2"})
    titles = [i["title"] for i in body["items"]]
    assert "hidden-1 is CrashLoopBackOff" in titles and "Lab is not reachable" in titles
    assert body["items"][0]["severity"] == "critical"
    assert [g["name"] for g in body["partial"]] == ["Lab"]
    (lab,) = [i for i in body["items"] if i["title"] == "Lab is not reachable"]
    assert (lab["detail"], lab["link"]) == ("Its pods were not checked.", "#/kubernetes")


async def test_nothing_without_access(fake_api):
    seed(fake_api)
    assert await ask(fake_api, person(Grant("viewer", "monitoring"))) == {
        "items": [],
        "partial": [],
    }
    assert await ask(fake_api, None) == {"items": [], "partial": []}


async def test_a_cluster_too_slow_is_a_gap_only(fake_api, monkeypatch):
    seed(fake_api)
    fake_api.mode = "hang"
    monkeypatch.setattr(hub_share, "READ_SECONDS", 0.2)
    body = await ask(fake_api, person(Grant("admin", "kubernetes")))
    fake_api.release.set()
    assert {(i["title"], i["severity"], i["link"]) for i in body["items"]} == {
        ("Prod EU: pods were not checked", "warning", "#kind=pods?cluster=c1"),
        ("Lab: pods were not checked", "warning", "#kind=pods?cluster=c2"),
    }
    assert {g["name"] for g in body["partial"]} == {"Prod EU", "Lab"}


async def test_two_asks_share_one_read_and_scopes_still_apply(fake_api):
    seed(fake_api)
    calls: list[str] = []
    await ask(fake_api, person(Grant("admin", "kubernetes")), calls=calls)
    body = await ask(fake_api, person(Grant("viewer", "kubernetes", "c1", "shop")), calls=calls)
    assert sorted(calls) == ["c1", "c2"]  # the second ask reused the first read
    titles = [i["title"] for i in body["items"]]
    assert "web-1 is CrashLoopBackOff" in titles and "hidden-1 is CrashLoopBackOff" not in titles


async def test_an_unexpected_error_is_a_gap_not_an_unreachable_cluster(fake_api):
    seed(fake_api)
    body = await ask(fake_api, person(Grant("admin", "kubernetes")), fail=ValueError("odd"))
    assert {i["title"] for i in body["items"]} == {
        "Prod EU: pods were not checked",
        "Lab: pods were not checked",
    }
    assert {(g["name"], g["why"]) for g in body["partial"]} == {
        ("Prod EU", "Its pods could not be read."),
        ("Lab", "Its pods could not be read."),
    }


async def test_related_links_to_the_object_only_for_a_person_who_sees_it(monkeypatch):
    from omnikrux.hub.across import RelatedAnswer

    class Registry:
        async def list(self):
            return [SimpleNamespace(id="c1", name="Prod EU")]

    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(registry=Registry())))

    def asking(who, **q):
        request.scope = {SCOPE_KEY: who}
        request.query_params = q
        return hub_share.related(request)

    everyone = person(Grant("viewer", "kubernetes"))
    got = await asking(
        everyone,
        kind="workload",
        cluster="c1",
        namespace="shop",
        name="web 1",
        workload_kind="Deployment",
    )
    RelatedAnswer.model_validate(got)
    assert (
        got["items"][0]["link"] == "#kind=deployments.apps?cluster=c1&name=web%201&namespace=shop"
    )
    assert got["items"][0]["group"] == "Kubernetes" and "Prod EU" in got["items"][0]["detail"]
    empty = {"items": [], "partial": []}
    assert (
        await asking(
            everyone, kind="workload", cluster="gone", namespace="s", name="w", workload_kind="Pod"
        )
        == empty
    )
    assert (
        await asking(everyone, kind="workload", cluster="c1", name="w", workload_kind="Widget")
        == empty
    )
    other = person(Grant("viewer", "monitoring"))
    assert await asking(other, kind="cluster", cluster="c1") == empty


async def test_search_finds_clusters_the_person_may_see():
    clusters = [
        SimpleNamespace(id=i, name=n, provider="eks", region="eu-1")
        for i, n in (("c1", "Prod EU"), ("c2", "Lab"))
    ]

    async def listed():
        return clusters

    def request(who):
        state = SimpleNamespace(registry=SimpleNamespace(list=listed))
        return SimpleNamespace(scope={SCOPE_KEY: who}, app=SimpleNamespace(state=state))

    got = await hub_share.search(request(person(Grant("viewer", "kubernetes", "c1"))), " PROD ")
    assert [i["title"] for i in got["items"]] == ["Prod EU"]
    assert re.fullmatch(r"^#(/|kind=)\S{1,500}$", got["items"][0]["link"])
    assert (await hub_share.search(request(person(Grant("viewer", "kubernetes", "c1"))), "lab"))[
        "items"
    ] == []
    assert (await hub_share.search(request(None), "prod"))["items"] == []


async def test_search_finds_pods_by_name_the_person_may_see(fake_api):
    seed(fake_api)
    got = await ask(
        fake_api, person(Grant("viewer", "kubernetes", "c1", "shop")), down={"c2"}, search="-1"
    )
    pods = [i for i in got["items"] if i["group"] == "Resources"]
    assert {i["title"] for i in pods} == {
        "web-1",
        "img-1",
        "dead-1",
        "ok-1",
    }  # not hidden-1: other namespace
    assert pods[0]["link"].startswith("#kind=pods?cluster=c1&namespace=shop&name=")
    assert pods[0]["detail"] == "Pod, shop on Prod EU"
    assert [i for i in got["items"] if i["group"] != "Resources"] == []
    fake_api.pods.update({("shop", f"x{i}"): pod("shop", f"x{i}") for i in range(20)})
    hub_share._read_at.clear()
    got = await ask(fake_api, person(Grant("admin", "kubernetes")), down={"c2"}, search="x1")
    assert len([i for i in got["items"] if i["group"] == "Resources"]) <= hub_share.RESOURCES


async def test_attention_reads_with_a_limit_and_says_when_cut(fake_api, monkeypatch):
    seed(fake_api)
    monkeypatch.setattr(hub_share, "PAGES", 0)
    body = await ask(fake_api, person(Grant("admin", "kubernetes")))
    assert {g["name"] for g in body["partial"]} == {"Prod EU", "Lab"}
    assert "pods were read" in body["partial"][0]["why"]


async def test_a_long_list_says_it_was_cut(fake_api):
    fake_api.pods.clear()
    for i in range(60):
        fake_api.pods[("shop", f"p{i}")] = pod("shop", f"p{i}", **waiting("CrashLoopBackOff"))
    body = await ask(fake_api, person(Grant("admin", "kubernetes")), down={"c2"})
    assert len(body["items"]) == 50
    assert any("first 50 of" in g["why"] for g in body["partial"])


async def test_a_failure_is_kept_only_briefly(fake_api, monkeypatch):
    seed(fake_api)
    admin, calls = person(Grant("admin", "kubernetes")), []
    await ask(fake_api, admin, calls=calls, fail=ConnectionError("no route"))
    await ask(fake_api, admin, calls=calls)  # a refresh right after: no new read
    assert sorted(calls) == ["c1", "c2"]
    monkeypatch.setattr(hub_share, "FAILED_SECONDS", 0)  # the moment has passed
    body = await ask(fake_api, admin, calls=calls)
    assert sorted(calls) == ["c1", "c1", "c2", "c2"] and body["partial"] == []
