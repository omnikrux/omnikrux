"""Refresh and Sync of an Argo CD Application, Reconcile now of a Flux object: what the review
says, what exactly is written, and what is refused. The fakes hold the fields the real tools use
(Argo CD 3.6, Flux 2); no controller answers here."""

import copy

import pytest
import yaml

from omnikrux.actions.needs_person import asks_gitops
from tests.actions.clusters import apply, plan, records
from tests.actions.test_lock import caller, holding
from tests.fakekube import FakeResource

APPS = "applications.argoproj.io"
KS = "kustomizations.kustomize.toolkit.fluxcd.io"
HR = "helmreleases.helm.toolkit.fluxcd.io"
REPO = "helmrepositories.source.toolkit.fluxcd.io"
SHA = "9f1c2d3"

APP = {
    "apiVersion": "argoproj.io/v1alpha1",
    "kind": "Application",
    "metadata": {"name": "shop", "namespace": "argocd", "uid": "u-shop", "resourceVersion": "5"},
    "spec": {
        "source": {"repoURL": "https://git.example/shop", "path": "deploy", "targetRevision": "main"},
        "destination": {"server": "https://kubernetes.default.svc", "namespace": "shop"},
        "syncPolicy": {"syncOptions": ["ServerSideApply=true"], "retry": {"limit": 3}},
    },
    "status": {
        "sync": {"status": "OutOfSync", "revision": SHA},
        "health": {"status": "Healthy"},
        "resources": [
            {"kind": "Deployment", "namespace": "shop", "name": "web", "status": "OutOfSync"},
            {"kind": "Service", "namespace": "shop", "name": "web", "status": "Synced"},
            {"kind": "ConfigMap", "namespace": "shop", "name": "old", "status": "OutOfSync",
             "requiresPruning": True},
        ],
        "operationState": {"phase": "Succeeded", "message": "successfully synced",
                           "syncResult": {"revision": "older"}},
    },
}  # fmt: skip


def flux(kind: str, version: str, spec=None, status=None) -> dict:
    return {
        "apiVersion": version,
        "kind": kind,
        "metadata": {"name": "shop", "namespace": "flux", "uid": "u-f", "resourceVersion": "5"},
        "spec": spec or {},
        "status": status or {},
    }


def seed(env, key: str, obj: dict) -> None:
    plural, group = key.split(".", 1)
    fake = env.fakes["dev-a"]
    version = obj["apiVersion"].split("/")[1]
    fake.resources.append(FakeResource(group, version, plural, obj["kind"], True))
    md = obj["metadata"]
    fake.objects[key] = {(md["namespace"], md["name"]): copy.deepcopy(obj)}


def live(env, key: str) -> dict:
    [obj] = env.fakes["dev-a"].objects[key].values()
    return obj


async def ask(env, action: str, key: str) -> dict:
    ns = live(env, key)["metadata"]["namespace"]
    r = await plan(env, action, kind_key=key, namespace=ns, name="shop")
    assert r.status_code == 200, r.text
    return r.json()


async def test_the_sync_review_says_what_it_will_do(env):
    seed(env, APPS, APP)
    review = await ask(env, "argo_sync", APPS)
    said = " ".join(review["summary"])
    assert f"applies shop at revision {SHA} to cluster dev-a, namespace shop" in said
    assert "Deployment shop/web, ConfigMap shop/old (not in the source)" in said
    assert "Service" not in said
    assert "replace what is running" in said and "left alone" in said
    assert "ServerSideApply=true" in said
    assert review["blocked"] == [] and review["needs_person"] is True


async def test_sync_never_prunes_or_forces_and_pins_the_reviewed_revision(env):
    app = copy.deepcopy(APP)
    app["spec"]["syncPolicy"]["automated"] = {"prune": True}
    seed(env, APPS, app)
    r = await apply(env, (await ask(env, "argo_sync", APPS))["plan_id"])
    assert r.status_code == 200, r.text
    assert "Asked Argo CD" in r.json()["message"]  # never "synced": Argo CD has not said so
    assert live(env, APPS)["operation"] == {
        "initiatedBy": {"username": "OmniKrux"},
        "retry": {"limit": 3},
        "sync": {"revision": SHA, "prune": False, "syncOptions": ["ServerSideApply=true"]},
    }
    [record] = await records(env)
    assert (record.action, record.outcome) == ("argo_sync", "succeeded")


async def test_an_app_with_several_sources_pins_each(env):
    app = copy.deepcopy(APP)
    app["status"]["sync"] = {"status": "Synced", "revisions": ["a", "b"]}
    app["status"]["resources"] = []
    seed(env, APPS, app)
    review = await ask(env, "argo_sync", APPS)
    assert "Nothing is out of sync." in review["summary"]
    assert (await apply(env, review["plan_id"])).status_code == 200
    assert live(env, APPS)["operation"]["sync"]["revisions"] == ["a", "b"]


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda a: a.update(operation={"sync": {}}), "already running"),
        (
            lambda a: a["status"].update(
                operationState={"phase": "Running", "message": "blocked by sync window"}
            ),
            "blocked by sync window",
        ),
        (lambda a: a["status"].pop("sync"), "Refresh it first"),
        (
            lambda a: a["status"].update(
                sync={"status": "Unknown"},
                conditions=[{"type": "ComparisonError", "message": "repo not found"}],
            ),
            "repo not found",
        ),
        (lambda a: a["metadata"].update(deletionTimestamp="2026-12-26T10:00:00Z"), "being deleted"),
    ],
)
async def test_a_sync_that_cannot_start_says_why(env, change, words):
    app = copy.deepcopy(APP)
    change(app)
    seed(env, APPS, app)
    review = await ask(env, "argo_sync", APPS)
    assert words in " ".join(review["blocked"])
    assert (await apply(env, review["plan_id"])).status_code == 422


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda a: a.update(operation={"sync": {}}), "already running"),
        (lambda a: a["status"]["sync"].update(revision="newer"), "changed"),
        (lambda a: a["status"]["resources"][1].update(status="OutOfSync"), "changed"),
        (lambda a: a["spec"]["destination"].update(namespace="other"), "changed"),
        (lambda a: a["metadata"].update(uid="u-again"), "changed"),
    ],
)
async def test_what_moved_since_the_review_refuses_the_sync(env, change, words):
    seed(env, APPS, APP)
    review = await ask(env, "argo_sync", APPS)
    change(live(env, APPS))
    before = copy.deepcopy(live(env, APPS))
    r = await apply(env, review["plan_id"])
    assert r.status_code == 409 and words in r.json()["detail"]
    assert live(env, APPS) == before


async def test_a_status_write_alone_does_not_refuse_the_sync(env):
    seed(env, APPS, APP)
    review = await ask(env, "argo_sync", APPS)
    live(env, APPS)["metadata"].update(resourceVersion="99", generation=12)
    live(env, APPS)["status"]["reconciledAt"] = "2026-12-26T10:00:00Z"
    assert (await apply(env, review["plan_id"])).status_code == 200


async def test_warnings_for_another_cluster_and_replace(env):
    app = copy.deepcopy(APP)
    app["spec"]["destination"] = {"name": "prod-east", "namespace": "shop"}
    app["spec"]["syncPolicy"]["syncOptions"] = ["Replace=true"]
    seed(env, APPS, app)
    review = await ask(env, "argo_sync", APPS)
    said = " ".join(review["warnings"])
    assert "deploys to another cluster" in said and "Replace=true" in said
    assert "cluster prod-east" in " ".join(review["summary"])


async def test_refresh_sets_the_annotation_once(env):
    app = copy.deepcopy(APP)
    app["metadata"]["annotations"] = {"team": "shop"}
    seed(env, APPS, app)
    r = await apply(env, (await ask(env, "argo_refresh", APPS))["plan_id"])
    assert r.status_code == 200, r.text
    asked = {"team": "shop", "argocd.argoproj.io/refresh": "normal"}
    assert live(env, APPS)["metadata"]["annotations"] == asked
    assert "already asked" in " ".join((await ask(env, "argo_refresh", APPS))["blocked"])


@pytest.mark.parametrize(
    ("key", "kind", "version"),
    [
        (KS, "Kustomization", "kustomize.toolkit.fluxcd.io/v1"),
        (HR, "HelmRelease", "helm.toolkit.fluxcd.io/v2"),
        (REPO, "HelmRepository", "source.toolkit.fluxcd.io/v1"),
    ],
)
async def test_reconcile_now_asks_flux(env, key, kind, version):
    seed(env, key, flux(kind, version))
    r = await apply(env, (await ask(env, "flux_reconcile", key))["plan_id"])
    assert r.status_code == 200, r.text
    assert live(env, key)["metadata"]["annotations"]["reconcile.fluxcd.io/requestedAt"]
    assert "already asked" in " ".join((await ask(env, "flux_reconcile", key))["blocked"])


def reconciling(reason: str) -> dict:
    return {"conditions": [{"type": "Reconciling", "status": "True", "reason": reason}]}


@pytest.mark.parametrize(
    ("spec", "status", "words"),
    [
        ({"suspend": True}, {}, "suspended"),
        ({}, reconciling("Progressing"), "already working"),
        ({}, reconciling("ProgressingWithRetry"), ""),
    ],
)
async def test_suspended_or_running_flux_objects(env, spec, status, words):
    seed(env, KS, flux("Kustomization", "kustomize.toolkit.fluxcd.io/v1", spec, status))
    blocked = (await ask(env, "flux_reconcile", KS))["blocked"]
    assert bool(blocked) == bool(words) and words in " ".join(blocked)


async def test_suspended_after_the_review_is_refused(env):
    seed(env, KS, flux("Kustomization", "kustomize.toolkit.fluxcd.io/v1", {"prune": True}))
    review = await ask(env, "flux_reconcile", KS)
    assert "deletes objects" in " ".join(review["warnings"])
    live(env, KS)["spec"]["suspend"] = True
    r = await apply(env, review["plan_id"])
    assert r.status_code == 409 and "suspended" in r.json()["detail"]
    assert "annotations" not in live(env, KS)["metadata"]


async def test_a_token_prepares_a_sync_and_never_applies_it(env):
    seed(env, APPS, APP)
    target = {"cluster_id": env.ids["dev-a"], "kind_key": APPS, "namespace": "argocd",
              "name": "shop"}  # fmt: skip
    async with caller(env, holding(env, "bot", kind="token")) as bot:
        r = await bot.post("/api/actions/plan", json={"action": "argo_sync", "target": target})
        assert r.status_code == 200, r.text
        r = await bot.post(f"/api/actions/{r.json()['plan_id']}/apply", json={})
    assert r.status_code == 403 and "Only a person" in r.json()["detail"]
    assert "operation" not in live(env, APPS)


@pytest.mark.parametrize(
    "asks",
    [
        {"operation": {"sync": {"prune": True}}},
        {"metadata": {"annotations": {"argocd.argoproj.io/refresh": "hard"}}},
        {"metadata": {"annotations": {"reconcile.fluxcd.io/requestedAt": "now"}}},
        {"metadata": {"annotations": {"argocd.argoproj.io/refresh": ""}}},
    ],
)
def test_the_same_request_written_by_hand_counts_too(asks):
    assert asks_gitops("edit", {"metadata": {}}, asks) and asks_gitops("create", None, asks)
    assert not asks_gitops("edit", asks, asks | {"spec": {"project": "other"}})
    assert not asks_gitops("edit", asks, {"metadata": {}}) and not asks_gitops("delete", asks, None)


async def test_a_token_starts_no_sync_with_an_edit(env):
    seed(env, APPS, APP)
    target = {"cluster_id": env.ids["dev-a"], "kind_key": APPS, "namespace": "argocd",
              "name": "shop"}  # fmt: skip
    text = yaml.safe_dump(APP | {"operation": {"sync": {"prune": True}}})
    async with caller(env, holding(env, "bot", kind="token")) as bot:
        body = {"action": "edit", "target": target, "params": {"yaml": text}}
        r = await bot.post("/api/actions/plan", json=body)
        assert r.status_code == 200, r.text
        r = await bot.post(f"/api/actions/{r.json()['plan_id']}/apply", json={})
    assert r.status_code == 403 and "Only a person" in r.json()["detail"]
    assert "operation" not in live(env, APPS)
