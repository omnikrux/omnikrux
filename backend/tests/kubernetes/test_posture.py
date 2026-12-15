"""The cluster posture read for the Security app: no secret value, env value, last-applied
annotation or managedFields ever comes out; a missing CRD is "not installed"; a forbidden kind
is named; pages stay under the relay budget."""

import json

from omnikrux.kube.client import make_api_client
from omnikrux.kubernetes import posture as mod
from omnikrux.kubernetes.posture import KINDS, posture
from tests.fakekube import FakeResource, kubeconfig_for

ARGO = "argoproj.io"
LAST = "kubectl.kubernetes.io/last-applied-configuration"
LEAK = "hunter2-must-not-leave"


def workload(env_value=LEAK, **extra) -> dict:
    return {
        "metadata": {
            "name": "web", "namespace": "shop", "uid": "u1",
            "annotations": {LAST: json.dumps({"password": LEAK}), "keep": "yes"},
            "managedFields": [{"manager": LEAK}],
        },
        "spec": {"template": {"spec": {"containers": [
            {"name": "app", "image": "x:1", "env": [
                {"name": "DB_PASSWORD", "value": env_value},
                {"name": "FROM", "valueFrom": {"secretKeyRef": {"name": "s", "key": "k"}}},
            ]},
        ]}}},
        **extra,
    }  # fmt: skip


async def read(server, page=0) -> dict:
    api = await make_api_client(kubeconfig_for(server))
    try:
        return await posture(api, page)
    finally:
        await api.close()


def seed(server) -> None:
    server.objects["deployments.apps"][("shop", "web")] = workload()
    server.objects["secrets"][("shop", "db")] = {
        "type": "Opaque",
        "data": {"password": LEAK},
        "stringData": {"p": LEAK},
        "metadata": {"name": "db", "namespace": "shop", "annotations": {LAST: LEAK},
                     "managedFields": [{"manager": LEAK}]},
    }  # fmt: skip


async def test_nothing_secret_comes_out(fake_api):
    seed(fake_api)
    got = await read(fake_api)
    assert LEAK not in json.dumps(got)
    objs = {o["kind"]: o for o in got["objects"]}
    env = objs["Deployment"]["spec"]["template"]["spec"]["containers"][0]["env"]
    assert env[0] == {"name": "DB_PASSWORD", "value": "<set>"}
    assert "valueFrom" in env[1]
    assert objs["Deployment"]["metadata"]["annotations"] == {"keep": "yes"}
    secret = objs["Secret"]
    assert (secret["type"], "spec" in secret, "data" in secret) == ("Opaque", False, False)
    assert "annotations" not in secret["metadata"] or LAST not in secret["metadata"]["annotations"]


async def test_gitops_values_are_masked_and_status_kept(fake_api):
    fake_api.resources.append(FakeResource(ARGO, "v1alpha1", "applications", "Application", True))
    fake_api.objects[f"applications.{ARGO}"][("argocd", "shop")] = {
        "metadata": {"name": "shop", "namespace": "argocd"},
        "spec": {"source": {"helm": {"values": f"pw: {LEAK}", "parameters": [
            {"name": "p", "value": LEAK}]}}},
        "status": {"sync": {"status": "OutOfSync"}},
    }  # fmt: skip
    got = await read(fake_api)
    assert LEAK not in json.dumps(got)
    assert got["installed"]["argocd"] is True and got["installed"]["flux"] is False
    app = next(o for o in got["objects"] if o["kind"] == "Application")
    assert app["status"] == {"sync": {"status": "OutOfSync"}}


async def test_argo_status_and_flux_substitutions_are_masked(fake_api):
    flux = "kustomize.toolkit.fluxcd.io"
    fake_api.resources.append(FakeResource(ARGO, "v1alpha1", "applications", "Application", True))
    fake_api.resources.append(FakeResource(flux, "v1", "kustomizations", "Kustomization", True))
    src = {"helm": {"values": LEAK, "parameters": [{"name": "p", "value": LEAK}]}}
    fake_api.objects[f"applications.{ARGO}"][("argocd", "a")] = {
        "metadata": {"name": "a", "namespace": "argocd"}, "spec": {},
        "status": {"sync": {"comparedTo": {"source": src}}, "history": [{"source": src}]},
    }  # fmt: skip
    fake_api.objects[f"kustomizations.{flux}"][("flux", "k")] = {
        "metadata": {"name": "k", "namespace": "flux"},
        "spec": {"postBuild": {"substitute": {"TOKEN": LEAK}}},
    }  # fmt: skip
    got = await read(fake_api)
    assert LEAK not in json.dumps(got)
    assert got["installed"]["flux"] is True


async def test_probe_headers_and_secret_annotations_are_masked(fake_api):
    probe = {"httpGet": {"httpHeaders": [{"name": "Authorization", "value": LEAK}]}}
    fake_api.objects["deployments.apps"][("shop", "p")] = {
        "metadata": {"name": "p", "namespace": "shop"},
        "spec": {"template": {"spec": {"containers": [{"name": "c", "livenessProbe": probe}]}}},
    }  # fmt: skip
    fake_api.objects["secrets"][("shop", "a")] = {
        "type": "Opaque", "metadata": {"name": "a", "namespace": "shop",
                                       "annotations": {"note": LEAK}},
    }  # fmt: skip
    assert LEAK not in json.dumps(await read(fake_api))


async def test_one_kind_failing_does_not_break_the_rest(fake_api):
    seed(fake_api)
    fake_api.fail_lists["/apis/apps/v1/daemonsets"] = [500]
    got = await read(fake_api)
    assert got["skipped"] == [{"kind": "DaemonSet", "reason": "unreadable"}]
    assert any(o["kind"] == "Deployment" for o in got["objects"])


async def test_missing_crds_are_not_installed_and_not_an_error(fake_api):
    got = await read(fake_api)
    assert "error" not in got
    assert not any(got["installed"].values())
    assert got["skipped"] == []


async def test_pods_with_an_owner_are_left_out(fake_api):
    fake_api.objects["pods"][("shop", "own")] = {
        "metadata": {"name": "own", "namespace": "shop",
                     "ownerReferences": [{"kind": "ReplicaSet", "name": "r"}]},
        "spec": {},
    }  # fmt: skip
    fake_api.objects["pods"][("shop", "bare")] = {
        "metadata": {"name": "bare", "namespace": "shop"}, "spec": {}}  # fmt: skip
    got = await read(fake_api)
    assert [o["metadata"]["name"] for o in got["objects"] if o["kind"] == "Pod"] == [
        "web-1",
        "bare",
    ]  # web-1 is the fake's own


async def test_a_forbidden_kind_is_named_and_the_rest_is_read(fake_api):
    seed(fake_api)
    fake_api.forbidden_kinds.add("daemonsets.apps")
    got = await read(fake_api)
    assert got["skipped"] == [{"kind": "DaemonSet", "reason": "forbidden"}]
    assert any(o["kind"] == "Deployment" for o in got["objects"])


async def test_pages_stay_under_the_budget(fake_api, monkeypatch):
    monkeypatch.setattr(mod, "ROOM", 3000)
    for i in range(30):
        fake_api.objects["deployments.apps"][("shop", f"d{i:02}")] = workload()
    first = await read(fake_api, 0)
    assert first["more"] is True
    seen, page = [], 0
    while True:
        got = await read(fake_api, page)
        assert len(json.dumps(got["objects"])) <= 3000 + 1500
        seen += [o["metadata"]["name"] for o in got["objects"] if o["kind"] == "Deployment"]
        if not got["more"]:
            break
        page += 1
    assert seen == sorted(seen) and len(seen) == 30


def test_every_kind_is_listed_once():
    assert len({k.kind for k in KINDS}) == len(KINDS)


async def test_validating_policies_are_read_when_kyverno_serves_them(fake_api):
    group = "policies.kyverno.io"
    assert (await read(fake_api))["installed"]["kyverno_validating_policy"] is False
    fake_api.resources.append(
        FakeResource(group, "v1", "validatingpolicies", "ValidatingPolicy", False)
    )
    fake_api.objects[f"validatingpolicies.{group}"][("", "no-privileged")] = {
        "metadata": {"name": "no-privileged"},
        "spec": {"validationActions": ["Audit"]},
    }
    got = await read(fake_api)
    assert got["installed"]["kyverno_validating_policy"] is True
    assert got["installed"]["kyverno"] is False
    policy = next(o for o in got["objects"] if o["kind"] == "ValidatingPolicy")
    assert (policy["apiVersion"], policy["spec"]) == (
        "policies.kyverno.io/v1", {"validationActions": ["Audit"]})  # fmt: skip


async def test_services_and_ingresses_are_read_with_their_addresses(fake_api):
    fake_api.objects["services"][("shop", "web")] = {
        "metadata": {"name": "web", "namespace": "shop", "annotations": {LAST: LEAK},
                     "managedFields": [{"manager": LEAK}]},
        "spec": {"type": "LoadBalancer", "selector": {"app": "web"},
                 "ports": [{"port": 80, "targetPort": 8080}]},
        "status": {"loadBalancer": {"ingress": [{"ip": "203.0.113.5"}]}},
    }  # fmt: skip
    fake_api.objects["ingresses.networking.k8s.io"][("shop", "site")] = {
        "metadata": {"name": "site", "namespace": "shop", "annotations": {
            "nginx.ingress.kubernetes.io/server-snippet": LEAK, "keep": "yes"}},
        "spec": {"rules": [{"host": "a.example.com"}], "tls": [{"secretName": "tls-a"}]},
        "status": {"loadBalancer": {"ingress": [{"hostname": "lb.example.com"}]}},
    }  # fmt: skip
    got = await read(fake_api)
    assert LEAK not in json.dumps(got)
    objs = {o["kind"]: o for o in got["objects"] if o["metadata"]["namespace"] == "shop"}
    assert objs["Service"]["spec"]["type"] == "LoadBalancer"
    assert objs["Service"]["status"]["loadBalancer"]["ingress"] == [{"ip": "203.0.113.5"}]
    assert objs["Ingress"]["spec"]["rules"][0]["host"] == "a.example.com"
    assert objs["Ingress"]["status"]["loadBalancer"]["ingress"][0]["hostname"] == "lb.example.com"
