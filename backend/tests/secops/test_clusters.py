"""Clusters (S4d): repo files without a cluster, a live read, matching, held findings, Not checked,
Kyverno results and Turn on."""

from omnikrux.secops.tools.kyverno import PolicyResult
from tests.secops.conftest import connect, settled

APP = """\
apiVersion: argoproj.io/v1alpha1
kind: Application
metadata:
  name: shop
  namespace: argocd
spec:
  project: default
  source:
    repoURL: https://example.test/acme/gitops
    path: k8s
  destination:
    server: https://kubernetes.default.svc
    namespace: shop
  revisionHistoryLimit: 0
  syncPolicy:
    automated:
      prune: false
"""
LAST_APPLIED = "kubectl.kubernetes.io/last-applied-configuration"
SECRET_VALUE = "s3cr3t-value-123"
ENV_VALUE = "env-value-456"


def live_app(**meta):
    return {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": "shop", "namespace": "argocd", **meta},
        "spec": {"project": "default", "source": {"repoURL": "https://example.test/acme/gitops",
                                                   "path": "k8s"},
                 "destination": {"server": "https://kubernetes.default.svc", "namespace": "shop"},
                 "syncPolicy": {"automated": {"prune": False}}},
    }  # fmt: skip


def serve_cluster(sec, objects, *, installed=None, skipped=(), security=None, access=None):
    sec.hub.clusters = [{"id": "c1", "name": "kind", "environment": "development"}]
    inst = {"argocd": True, "flux": False, "kyverno": False, "kyverno_validating_policy": False,
            "external_secrets": False, "trivy_compliance": True}  # fmt: skip
    sec.hub.kube["posture/c1/0"] = {
        "installed": installed or inst, "page": 0, "more": False, "objects": objects,
        "skipped": [{"kind": k, "reason": "forbidden"} for k in skipped], "truncated": False,
    }  # fmt: skip
    sec.hub.kube["security/c1"] = security or {"items": []}
    sec.hub.kube["access/c1"] = access or {"items": []}


async def scan_all(client) -> None:
    """Every connection and the images and clusters scan, settled."""
    answer = await client.post("/api/secops/scans", json={})
    assert answer.status_code == 202, answer.text
    for one in answer.json()["scans"]:
        await settled(client, one["id"])


async def findings(client, **q):
    got = await client.get("/api/secops/findings", params={"area": "clusters", **q})
    assert got.status_code == 200, got.text
    return got.json()["findings"]


async def test_repo_files_work_without_a_cluster(sec, app_for):
    sec.platform.files = {"acme/gitops": {"argocd/app.yaml": APP}}
    client = await app_for()
    await connect(client)
    found = {f["check"]: f for f in await findings(client)}
    assert {"clusters.gitops.no-prune", "clusters.gitops.no-history"} <= set(found)
    assert found["clusters.gitops.no-prune"]["path"] == "argocd/app.yaml"
    assert found["clusters.gitops.no-prune"]["fixable"] is True
    summary = (await client.get("/api/secops/clusters")).json()
    assert summary["clusters"] == [] and summary["no_cluster"] == "No cluster connected"
    assert summary["topics"]["gitops"] >= 2


async def test_fix_pr_for_a_repo_finding(sec, app_for):
    sec.platform.files = {"acme/gitops": {"argocd/app.yaml": APP}}
    client = await app_for()
    await connect(client)
    one = next(f for f in await findings(client) if f["check"] == "clusters.gitops.no-prune")
    plan = await client.post(f"/api/secops/findings/{one['id']}/fixes")
    assert plan.status_code == 201, plan.text
    done = await client.post(f"/api/secops/fixes/{plan.json()['id']}/apply")
    assert done.status_code == 200, done.text
    assert "prune: true" in sec.platform.opened[0]["files"]["argocd/app.yaml"]


WORKLOAD = """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: web
  namespace: shop
spec:
  template:
    spec:
      containers:
        - name: web
          image: nginx:1.25
"""

PRIV = WORKLOAD.replace(
    "image: nginx:1.25",
    "image: nginx:1.25\n          securityContext:\n            privileged: true",
)


async def test_live_read_and_one_finding_for_the_same_problem(sec, app_for):
    sec.platform.files = {"acme/gitops": {"argocd/app.yaml": APP, "k8s/web.yaml": PRIV}}
    live_web = {
        "apiVersion": "apps/v1", "kind": "Deployment",
        "metadata": {"name": "web", "namespace": "shop",
                     "labels": {"argocd.argoproj.io/instance": "shop"}},
        "spec": {"template": {"spec": {"containers": [
            {"name": "web", "image": "nginx:1.25", "securityContext": {"privileged": True}}]}}},
    }  # fmt: skip
    serve_cluster(sec, [live_app(), live_web])
    client = await app_for()
    await connect(client)
    await scan_all(client)
    rows = [f for f in await findings(client) if f["check"] == "clusters.gitops.image-tag"]
    assert len(rows) == 1 and rows[0]["path"] == "k8s/web.yaml"
    assert rows[0]["target"]["live"][0]["cluster"] == "c1"  # the cluster is a second place
    live = [f for f in await findings(client) if f["check"] == "clusters.workloads.writable-root"]
    assert live[0]["target"]["managed"]["path"] == "k8s/web.yaml"  # the live only one says where
    out = (await client.get("/api/secops/clusters")).json()
    assert out["no_cluster"] is None and out["clusters"][0]["name"] == "kind"


async def test_live_only_findings_use_the_cluster_place(sec, app_for):
    sec.platform.files = {"acme/other": {"README.md": "x"}}
    serve_cluster(sec, [live_app()])
    client = await app_for()
    await connect(client)
    await scan_all(client)
    rows = [f for f in await findings(client) if f["check"] == "clusters.gitops.no-prune"]
    assert len(rows) == 1
    got = (await client.get(f"/api/secops/findings/{rows[0]['id']}")).json()
    assert got["repo"] is None
    assert got["target"]["source"] == "live" and got["target"]["cluster"] == "c1"


async def test_cluster_cis_off_and_forbidden_kind_are_not_checked(sec, app_for):
    sec.platform.files = {"acme/other": {"README.md": "x"}}
    inst = {"argocd": False, "flux": False, "kyverno": False, "trivy_compliance": False}
    serve_cluster(sec, [], installed=inst, skipped=["NetworkPolicy"])
    client = await app_for()
    await connect(client)
    await scan_all(client)
    text = (await client.get("/api/secops/not-checked")).text
    assert "operator.clusterComplianceEnabled" in text
    assert "NetworkPolicy" in text and "get" in text


async def test_unreachable_cluster_holds_findings_and_never_shows_zero(sec, app_for):
    sec.platform.files = {"acme/other": {"README.md": "x"}}
    serve_cluster(sec, [live_app()])
    client = await app_for()
    await connect(client)
    await scan_all(client)
    assert any(f["check"] == "clusters.gitops.no-prune" for f in await findings(client))
    sec.hub.kube.clear()  # the Kubernetes app stops answering
    await scan_all(client)
    assert any(f["check"] == "clusters.gitops.no-prune" for f in await findings(client))
    row = (await client.get("/api/secops/clusters")).json()["clusters"][0]
    assert row["error"]


async def test_no_secret_value_env_value_or_last_applied_is_stored(sec, app_for):
    secret = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
              "metadata": {"name": "db", "namespace": "shop"},
              "data": {"password": SECRET_VALUE}}  # fmt: skip
    deploy = {"apiVersion": "apps/v1", "kind": "Deployment",
              "metadata": {"name": "web", "namespace": "shop",
                           "annotations": {LAST_APPLIED: "LASTAPPLIEDBLOB"}},
              "spec": {"template": {"spec": {"containers": [
                  {"name": "web", "image": "nginx:latest",
                   "env": [{"name": "TOKEN", "value": ENV_VALUE}]}]}}}}  # fmt: skip
    sec.platform.files = {"acme/other": {"README.md": "x"}}
    serve_cluster(sec, [secret, deploy, live_app()])
    client = await app_for()
    await connect(client)
    await scan_all(client)
    blob = (await client.get("/api/secops/findings", params={"limit": 500})).text
    for bad in (SECRET_VALUE, ENV_VALUE, "LASTAPPLIEDBLOB", LAST_APPLIED):
        assert bad not in blob
    blob = (await client.get("/api/secops/clusters")).text
    for bad in (SECRET_VALUE, ENV_VALUE, "LASTAPPLIEDBLOB"):
        assert bad not in blob


async def test_kyverno_results_temp_folder_gone_and_turn_on(sec, app_for):
    sec.platform.files = {"acme/gitops": {"k8s/web.yaml": WORKLOAD}}
    first = next(iter(__import__("omnikrux.secops.clusters", fromlist=["x"]).policy_names()))
    sec.state.tools.dry_results = [
        PolicyResult(
            first, "r", "Deployment", "shop", "web", "kyverno", "fail", "bad", "web.yaml", 1
        )
    ]
    client = await app_for()
    await connect(client)
    folder, names, _ = sec.state.tools.dry_folders[0]
    assert names and not folder.exists()
    got = (await client.get("/api/secops/clusters/kyverno")).json()
    row = next(p for p in got["policies"] if p["name"] == first)
    assert row["would_fail"] == 1 and row["state"] == "off"
    assert row["places"][0]["failing"][0]["name"] == "web"
    assert got["defaults"]["mode"] == "Audit" and got["defaults"]["folder"] == "kyverno"
    sent = await client.post("/api/secops/clusters/kyverno/turn-on", json={"policy": first})
    assert sent.status_code == 201, sent.text
    assert sec.hub.events.index("audit:secops_kyverno_turn_on") < sec.hub.events.index(
        "platform:open_fix"
    )
    assert f"kyverno/{first}.yaml" in sec.platform.opened[0]["files"]
    again = await client.post("/api/secops/clusters/kyverno/turn-on", json={"policy": first})
    assert again.status_code == 409
    state = (await client.get("/api/secops/clusters/kyverno")).json()["policies"]
    assert next(p for p in state if p["name"] == first)["state"] == "pr_open"


async def test_turn_on_checks_input_and_role(sec, app_for):
    sec.platform.files = {"acme/gitops": {"README.md": "x"}}
    admin = await app_for()
    await connect(admin)
    names = list(__import__("omnikrux.secops.clusters", fromlist=["x"]).policy_names())
    url = "/api/secops/clusters/kyverno/turn-on"
    assert (await admin.post(url, json={"policy": "nope"})).status_code == 404
    bad = await admin.post(url, json={"policy": names[0], "folder": "../x"})
    assert bad.status_code == 422
    viewer = await app_for("viewer", "u-vi")
    assert (await viewer.post(url, json={"policy": names[0]})).status_code == 403
    assert (await viewer.get("/api/secops/clusters")).status_code == 200
    assert sec.platform.opened == []


async def test_default_mode_is_audit_when_nothing_was_checked(sec, app_for):
    sec.platform.files = {"acme/gitops": {"README.md": "x"}}
    client = await app_for()
    await connect(client)
    got = (await client.get("/api/secops/clusters/kyverno")).json()
    assert got["defaults"]["mode"] == "Audit"


async def test_removing_a_connection_removes_its_cluster_rows(sec, app_for):
    sec.platform.files = {"acme/gitops": {"k8s/web.yaml": WORKLOAD}}
    client = await app_for()
    conn = await connect(client)
    from sqlalchemy import func, select

    from omnikrux.secops.models import KyvernoResult, RepoObject

    async def count(model):
        async with sec.state.sessionmaker() as session:
            return await session.scalar(select(func.count()).select_from(model))

    assert await count(RepoObject) > 0
    assert (await client.delete(f"/api/secops/connections/{conn['id']}")).status_code in (200, 204)
    assert await count(RepoObject) == 0 and await count(KyvernoResult) == 0
