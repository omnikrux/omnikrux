from datetime import UTC, datetime

import pytest

from omnikrux.secops.clusterfacts import from_posture, from_yaml, not_rendered
from omnikrux.secops.rules import CHECKS, apply_edits
from omnikrux.secops.rules import clusters as rc

NOW = datetime(2026, 12, 15, tzinfo=UTC)
META = {"namespace": "shop"}


def obj(kind, name, ns="shop", spec=None, status=None, api="v1", **meta):
    o = {"apiVersion": api, "kind": kind, "metadata": {"name": name, "namespace": ns, **meta}}
    if spec is not None:
        o["spec"] = spec
    if status is not None:
        o["status"] = status
    return o


def sec(name, ns="a", type="Opaque", **meta):
    return obj("Secret", name, ns, **meta) | {"type": type}


def live(*raw, **kw):
    kw.setdefault("skipped", ["NetworkPolicy"])  # so workloads alone do not raise network findings
    return rc.ClusterRead("c1", objects=from_posture({"objects": list(raw)}, "c1"), **kw)


def ids(hits):
    return sorted(h.check for h in hits)


def deploy(name="web", ns="shop", **pod):
    return obj(
        "Deployment",
        name,
        ns,
        {
            "template": {
                "spec": {
                    "containers": [{"name": "a", "image": "x@sha256:1", **pod.pop("c", {})}],
                    **pod,
                }
            }
        },
        api="apps/v1",
    )


def test_every_check_is_registered():
    for h in rc.check_live(live(), NOW):
        assert h.check in CHECKS
    assert all(c.area == "clusters" for k, c in CHECKS.items() if k.startswith("clusters."))


APP = """\
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: shop-prod
  namespace: argocd
spec:
  revisionHistoryLimit: 0
  source:
    targetRevision: main
  destination:
    namespace: prod
  syncPolicy:
    automated:
      selfHeal: false
"""


def test_repo_argo_checks_and_exact_fixes():
    hits = {h.check: h for h in rc.check_repo("r1", {"argo/app.yaml": APP}, NOW)}
    assert set(hits) == {
        "clusters.gitops.no-prune",
        "clusters.gitops.no-selfheal",
        "clusters.gitops.no-history",
        "clusters.gitops.branch-target",
    }
    h = hits["clusters.gitops.no-prune"]
    assert h.target["source"] == "repo" and h.path == "argo/app.yaml" and h.line == 1
    fixed = apply_edits(APP, hits["clusters.gitops.no-prune"].edits)
    assert "    automated:\n      prune: true\n      selfHeal: false" in fixed
    fixed = apply_edits(APP, hits["clusters.gitops.no-selfheal"].edits)
    assert "selfHeal: true" in fixed
    assert "revisionHistoryLimit: 10" in apply_edits(APP, hits["clusters.gitops.no-history"].edits)
    assert (
        hits["clusters.gitops.branch-target"].steps
        and not hits["clusters.gitops.branch-target"].edits
    )


def test_multi_document_fix_hits_the_right_document():
    two = APP.replace("shop-prod", "other").replace("revisionHistoryLimit: 0", "") + "---\n" + APP
    hits = [h for h in rc.check_repo("r1", {"a.yaml": two}, NOW) if h.check.endswith("no-history")]
    assert len(hits) == 1 and hits[0].line > 1
    assert apply_edits(two, hits[0].edits).count("revisionHistoryLimit: 10") == 1


def test_non_kubernetes_and_templates_are_ignored():
    assert from_yaml("r", "a.yaml", "a: 1\n---\nkind: Foo\n") == []
    assert from_yaml("r", "t.yaml", "kind: {{ .x }}\n") == []
    assert not_rendered("charts/x/templates/d.yaml", "") and not_rendered(
        "a/kustomization.yaml", ""
    )


def test_live_argo_state():
    old = "2026-12-10T00:00:00Z"
    c = live(
        obj(
            "Application",
            "a",
            "argocd",
            {"syncPolicy": {"automated": {"prune": True}}},
            {
                "sync": {"status": "OutOfSync"},
                "health": {"status": "Degraded"},
                "operationState": {"finishedAt": old},
            },
            api="argoproj.io/v1alpha1",
        ),
        obj(
            "Application",
            "b",
            "argocd",
            {"syncPolicy": {"automated": {"prune": True}}},
            {
                "sync": {"status": "OutOfSync"},
                "operationState": {"finishedAt": "2026-12-14T20:00:00Z"},
            },
        ),
    )
    assert ids(rc.check_live(c, NOW)) == [
        "clusters.gitops.out-of-sync",
        "clusters.gitops.unhealthy",
    ]


def test_flux_and_project():
    k = "kustomize.toolkit.fluxcd.io/v1"
    c = live(
        obj(
            "Kustomization",
            "k",
            "flux-system",
            {"suspend": True},
            {"conditions": [{"type": "Ready", "status": "False"}]},
            api=k,
        ),
        obj(
            "AppProject",
            "default",
            "argocd",
            {"sourceRepos": ["*"], "destinations": [{"server": "*", "namespace": "*"}]},
        ),
    )
    assert ids(rc.check_live(c, NOW)) == [
        "clusters.gitops.flux-no-healthchecks", "clusters.gitops.flux-not-ready",
        "clusters.gitops.flux-suspended", "clusters.gitops.project-wildcard",
    ]  # fmt: skip


def test_selfheal_only_on_production_cluster():
    app = obj("Application", "a", "argocd", {"syncPolicy": {"automated": {"prune": True}}})
    assert ids(rc.check_live(live(app, environment="development"), NOW)) == []
    assert ids(rc.check_live(live(app, environment="production"), NOW)) == [
        "clusters.gitops.no-selfheal"
    ]


def test_access():
    b = lambda **k: {"kind": "ClusterRoleBinding", "namespace": None, "name": "n", "built_in": False,
                     "role": {"kind": "ClusterRole", "name": "r"},
                     "subjects": [{"kind": "User", "name": "ann"}], "flags": [], **k}  # fmt: skip
    ans = {"items": [
        b(flags=["cluster_admin", "secrets", "exec"]),
        b(name="x", built_in=True, flags=["cluster_admin"]),
        b(name="y", flags=None),
        b(name="z", kind="RoleBinding", namespace="shop", flags=["secrets"],
          subjects=[{"kind": "ServiceAccount", "name": "default", "namespace": "shop"}]),
    ]}  # fmt: skip
    hits = rc.access("c1", ans)
    assert ids(hits) == ["clusters.access.cluster-admin", "clusters.access.default-sa",
                         "clusters.access.exec", "clusters.access.secrets-read"]  # fmt: skip
    assert hits[0].target == {
        "source": "live",
        "cluster": "c1",
        "namespace": "",
        "kind": "ClusterRoleBinding",
        "name": "n",
    }


def test_workloads():
    bad = deploy(
        hostNetwork=True, hostPID=True,
        volumes=[{"name": "v", "hostPath": {"path": "/var"}}],
        c={"securityContext": {"privileged": True, "runAsUser": 0, "capabilities": {"add": ["SYS_ADMIN"]}}},
    )  # fmt: skip
    assert ids(rc.check_live(live(bad), NOW)) == [
        "clusters.workloads.capabilities", "clusters.workloads.host-namespace",
        "clusters.workloads.host-network", "clusters.workloads.host-path",
        "clusters.workloads.privileged", "clusters.workloads.root", "clusters.workloads.writable-root",
    ]  # fmt: skip
    ok = deploy(c={"securityContext": {"readOnlyRootFilesystem": True, "runAsNonRoot": True}})
    assert rc.check_live(live(ok, deploy("sys", "kube-system", hostNetwork=True)), NOW) == []


def test_network_live_and_repo():
    deny = obj("NetworkPolicy", "d", "a", {"podSelector": {}, "policyTypes": ["Ingress"]})
    c = live(deploy("w1", "a"), deploy("w2", "b"), deploy("w3", "c"), deny,
             obj("NetworkPolicy", "p", "c", {"podSelector": {"matchLabels": {"x": "y"}}, "ingress": [{}]}),
             deploy("w4", "kube-system"), skipped=[])  # fmt: skip
    hits = rc.check_live(c, NOW)
    assert [(h.check, h.target["name"]) for h in hits if ".network." in h.check] == [
        ("clusters.network.no-policy", "b"), ("clusters.network.no-default-deny", "c")]  # fmt: skip
    assert (
        "NetworkPolicy"
        in rc.not_checked(live(skipped=["NetworkPolicy"], security={}, access={}))[0]
    )
    assert not [
        h
        for h in rc.check_live(live(deploy("w", "b"), skipped=["NetworkPolicy"]), NOW)
        if ".network." in h.check
    ]  # unknown is not "none"
    text = "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: w, namespace: b}\nspec: {template: {spec: {containers: []}}}\n"
    h = rc.check_repo("r", {"d.yaml": text}, NOW)
    assert ids(h) == ["clusters.network.no-policy"] and "another repo" in h[0].why


def report(*controls):
    return obj(
        "ClusterComplianceReport",
        "cis",
        "",
        status={"summaryReport": {"controlCheck": list(controls)}},
    )


def test_cis():
    c = live(report({"id": "1.1.1", "name": "a", "severity": "HIGH", "totalFail": 2},
                    {"id": "1.1.2", "name": "b", "severity": "LOW", "totalFail": 0},
                    {"id": "1.2.1", "name": "c", "severity": "CRITICAL", "totalFail": 1}))  # fmt: skip
    hits = rc.cis(c.objects)
    assert [(h.severity, h.place) for h in hits] == [
        ("high", "c1/CIS 1.1.1"),
        ("critical", "c1/CIS 1.2.1"),
    ]
    assert rc.cis_summary(c.objects) == {
        "1.1": {"pass": 1, "fail": 1},
        "1.2": {"pass": 0, "fail": 1},
    }
    off = rc.not_checked(
        live(installed={"trivy_compliance": False}, security={}, access={}, skipped=[])
    )
    assert len(off) == 1 and "Trivy" in off[0]


def test_certificates_and_old_secrets():
    sec = {
        "certificates": {
            "tls": {"items": [
                {"namespace": "a", "name": "gone", "not_after": "2026-12-01T00:00:00+00:00"},
                {"namespace": "a", "name": "soon", "not_after": "2026-12-30T00:00:00+00:00"},
                {"namespace": "a", "name": "fine", "not_after": "2027-12-30T00:00:00+00:00"},
                {"namespace": "a", "name": "cm", "certificate": "x", "not_after": "2026-12-01T00:00:00+00:00"},
                {"namespace": "a", "name": "bad", "error": "can't be read"},
            ]},
            "cert_manager": {"installed": True, "items": [
                {"namespace": "a", "name": "x", "secret": "cm", "ready": False, "not_after": "2026-12-20T00:00:00Z"}]},
        },
        "secrets": {"items": [
            {"namespace": "a", "name": "old", "type": "Opaque", "created": "2024-01-01T00:00:00Z"},
            {"namespace": "a", "name": "new", "type": "Opaque", "created": "2026-06-01T00:00:00Z"},
        ]},
    }  # fmt: skip
    assert ids(rc.check_live(live(security=sec), NOW)) == [
        "clusters.secrets.cert-expired", "clusters.secrets.cert-expiring",
        "clusters.secrets.cert-expiring", "clusters.secrets.cert-not-ready", "clusters.secrets.old",
    ]  # fmt: skip


def test_an_annotation_does_not_hide_a_secret_only_a_real_certificate_does():
    names = ("claimed", "made")
    objs = [sec(n, annotations={"cert-manager.io/certificate-name": "x"}) for n in names]
    security = {
        "certificates": {
            "tls": {"items": [
                {"namespace": "a", "name": n, "certificate": "x", "not_after": "2026-12-01T00:00:00Z"}
                for n in names]},
            "cert_manager": {"installed": True, "items": [
                {"namespace": "a", "name": "x", "secret": "made", "ready": True,
                 "not_after": "2027-12-20T00:00:00Z"}]},
        },
        "secrets": {"items": [
            {"namespace": "a", "name": n, "type": "Opaque", "created": "2024-01-01T00:00:00Z"}
            for n in names]},
    }  # fmt: skip
    store = ext("ok", "True", "2026-12-14T23:30:00Z")
    hits = rc.check_live(live(*objs, store, security=security), NOW)
    assert sorted((h.check, h.target["name"]) for h in hits) == [
        ("clusters.secrets.bypass", "claimed"),
        ("clusters.secrets.cert-expired", "claimed"),
        ("clusters.secrets.old", "claimed"),
    ]


def test_a_cut_certificate_list_never_calls_a_tls_secret_old():
    sec_items = [
        {"namespace": "a", "name": n, "type": t, "created": "2024-01-01T00:00:00Z"}
        for n, t in (("tls", "kubernetes.io/tls"), ("plain", "Opaque"))
    ]
    cm = {"installed": True, "items": [], "truncated": True}
    security = {"certificates": {"cert_manager": cm}, "secrets": {"items": sec_items}}
    hits = rc.check_live(live(security=security), NOW)
    assert [(h.check, h.target["name"]) for h in hits] == [("clusters.secrets.old", "plain")]


def ext(name, ready, refreshed, **spec):
    return obj("ExternalSecret", name, "a", {"refreshInterval": "1h", **spec},
               {"conditions": [{"type": "Ready", "status": ready}], "refreshTime": refreshed})  # fmt: skip


def test_external_secrets_and_bypass():
    base = [sec("plain"), sec("made", ownerReferences=[{"kind": "ExternalSecret"}]),
            sec("tok", type="kubernetes.io/service-account-token"), sec("target")]  # fmt: skip
    # no store in use: nothing is a bypass
    assert rc.check_live(live(*base), NOW) == []
    c = live(*base, ext("bad", "False", "2026-12-15T00:00:00Z"),
             ext("old", "True", "2026-12-14T00:00:00Z"), ext("ok", "True", "2026-12-14T23:30:00Z"),
             ext("t", "True", "2026-12-14T23:30:00Z", target={"name": "target"}),
             obj("SecretStore", "s", "a", status={"conditions": [{"type": "Ready", "status": "False"}]}))  # fmt: skip
    hits = rc.check_live(c, NOW)
    assert ids(hits) == ["clusters.secrets.bypass", "clusters.secrets.external-failing",
                         "clusters.secrets.external-stale", "clusters.secrets.store-not-ready"]  # fmt: skip
    assert [h.target["name"] for h in hits if h.check.endswith("bypass")] == ["plain"]


def test_vault_agent_counts_as_a_store_and_no_secret_values_in_hits():
    w = deploy()
    w["spec"]["template"]["metadata"] = {
        "annotations": {"vault.hashicorp.com/agent-inject": "true"}
    }
    hits = rc.check_live(live(w, sec("plain", "shop")), NOW)
    assert "clusters.secrets.bypass" in ids(hits)


def test_image_tag_only_for_gitops_managed_live():
    d = deploy()
    d["spec"]["template"]["spec"]["containers"][0]["image"] = "nginx:1.25"
    assert ids(rc.check_live(live(d), NOW)) == ["clusters.workloads.writable-root"]
    d["metadata"]["labels"] = {"kustomize.toolkit.fluxcd.io/name": "apps"}
    assert "clusters.gitops.image-tag" in ids(rc.check_live(live(d), NOW))


@pytest.mark.parametrize("v,s", [("1h", 3600), ("1h30m", 5400), ("0", None), ("x", None)])
def test_interval(v, s):
    got = rc._interval(v)
    assert (got.total_seconds() if got else None) == s


def test_review_fixes():
    # CRLF file: the fix keeps one \r per line
    crlf = APP.replace("\n", "\r\n").replace(
        "      selfHeal: false\r\n", "      selfHeal: true\r\n"
    )
    h = next(h for h in rc.check_repo("r", {"a.yaml": crlf}, NOW) if h.check.endswith("no-prune"))
    assert "\r\r" not in apply_edits(crlf, h.edits)
    # a bad date or a huge file does not stop the scan
    assert from_yaml("r", "a.yaml", "kind: Pod\nmetadata: {name: a}\nx: 2024-02-30\n") == []
    assert from_yaml("r", "a.yaml", "#" * 1_000_001) == []
    # "non-prod" is not production; default policyTypes is a deny
    app = (
        APP.replace("prod", "non-prod").replace("main", "v1").replace("revisionHistoryLimit: 0", "")
    )
    assert "clusters.gitops.no-selfheal" not in ids(rc.check_repo("r", {"a.yaml": app}, NOW))
    assert not rc._denies(
        from_yaml(
            "r",
            "n.yaml",
            "kind: NetworkPolicy\nmetadata: {name: a}\nspec: {podSelector: {}, ingress: [{}]}",
        )[0]
    )
    assert rc._denies(
        from_yaml(
            "r", "n.yaml", "kind: NetworkPolicy\nmetadata: {name: a}\nspec: {podSelector: {}}"
        )[0]
    )
    # Jobs of a CronJob repeat nothing; a second compliance report is not CIS
    job = deploy(hostNetwork=True) | {"kind": "Job"}
    job["metadata"]["ownerReferences"] = [{"kind": "CronJob", "name": "c"}]
    nsa = obj(
        "ClusterComplianceReport",
        "k8s-nsa-1.0",
        "",
        status={"summaryReport": {"controlCheck": [{"id": "1.0", "name": "x", "totalFail": 1}]}},
    )
    assert rc.check_live(live(job, nsa), NOW) == []


def test_no_secret_value_reaches_a_hit():
    w = deploy(c={"env": [{"name": "TOKEN", "value": "<set>"}]})
    raw = sec("plain") | {"data": {"k": "TOPSECRETVALUE"}}
    c = live(w, raw, ext("e", "False", "2026-12-15T00:00:00Z"), security={"secrets": {"items": [
        {"namespace": "a", "name": "plain", "type": "Opaque", "created": "2020-01-01T00:00:00Z"}]}})  # fmt: skip
    hits = rc.check_live(c, NOW)
    assert hits and "TOPSECRETVALUE" not in repr(hits)
    assert "TOPSECRETVALUE" not in repr(
        from_yaml("r", "s.yaml", "kind: Secret\nmetadata: {name: a}\ndata: {k: TOPSECRETVALUE}\n")
    )
    assert "TOPSECRETVALUE" not in repr(c.objects)
