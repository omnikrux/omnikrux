"""The Security area: each cluster's summary and the Cloud grade, read through the hub relay,
cut to what a scan keeps, and the cluster checks that replace K0."""

import copy
from datetime import UTC, datetime, timedelta

from omnikrux.compliance import checks, library, security
from tests.compliance.test_checks import FRESH
from tests.compliance.test_process import facts_are

NOW = datetime.now(UTC).replace(microsecond=0)  # the scan reads the real clock
PROD = [{"id": "c1", "name": "prod"}]


def ago(days: int) -> str:
    return f"{NOW - timedelta(days=days):%Y-%m-%dT%H:%M:%SZ}"


def until(days: int) -> str:
    return (NOW + timedelta(days=days)).isoformat()


def critical(cve: str, published: str | None, fixed: str | None = "3.0.9") -> dict:
    return {"id": cve, "severity": "CRITICAL", "package": "openssl", "installed": "3.0.1",
            "fixed": fixed, "published": published}  # fmt: skip


def report(workload: str, image: str, counts=(0, 0), top=(), updated=None) -> dict:
    return {"namespace": "shop", "workload": workload, "container": "app", "image": image,
            "updated": updated or ago(1),
            "counts": {"critical": counts[0], "high": counts[1], "medium": 2, "low": 0},
            "top": list(top)}  # fmt: skip


def secret(name: str, kind: str, days: int, account=None) -> dict:
    return {"namespace": "shop", "name": name, "type": kind, "created": ago(days),
            "service_account": account}  # fmt: skip


def summary() -> dict:
    """One cluster as the Kubernetes app answers GET /internal/security/{cluster}."""
    return {
        "read_at": NOW.isoformat(),
        "trivy": {
            "installed": True,
            "vulnerabilities": {"items": [
                report("ReplicaSet/web", "docker.io/shop:1.2", (3, 0), [
                    critical("CVE-2026-1", ago(40)), critical("CVE-2026-2", ago(5)),
                    critical("CVE-2026-3", ago(90), fixed=None),
                ]),
                report("ReplicaSet/api", "docker.io/api:1", (0, 1)),
                report("ReplicaSet/old", "docker.io/old:1", updated=ago(3)),
            ], "truncated": False, "newest": ago(1)},
            "config": {"items": [
                {"namespace": "shop", "workload": "Deployment/web", "container": None,
                 "updated": ago(1),
                 "failed": [{"id": "KSV017", "title": "Privileged container", "severity": "HIGH"}]},
            ], "truncated": False, "scanned": 12, "newest": ago(1)},
            "secrets": {"items": [], "truncated": False, "scanned": 3, "newest": ago(1)},
        },
        "certificates": {
            "tls": {"items": [
                {"namespace": "shop", "name": "web-tls", "certificate": "web",
                 "subject": "shop.example", "issuer": "Shop CA", "dns": ["shop.example"],
                 "not_after": until(10)},
            ], "truncated": False},
            "cert_manager": {"installed": True, "items": [
                {"namespace": "shop", "name": "web", "secret": "web-tls", "ready": True,
                 "not_after": until(10), "renewal": until(-20), "dns": ["shop.example"]},
            ], "truncated": False},
        },
        "secrets": {"items": [
            secret("settings", "Opaque", 700),
            secret("web-tls", "kubernetes.io/tls", 600),
            secret("db-password", "Opaque", 500),
            secret("builder-token", "kubernetes.io/service-account-token", 10, "builder"),
        ], "truncated": False},
    }  # fmt: skip


def results(kept: dict | None, clusters=PROD) -> dict[str, dict]:
    found = checks.evaluate(FRESH, clusters, set(), {"c1": kept} if kept else {}, NOW)
    return {r["check"]: r for r in found if r["target"] == "c1"}


def test_a_scan_keeps_counts_and_ids_not_whole_reports():
    kept = security.kept(summary())
    trivy = kept["trivy"]
    assert trivy["newest"] == ago(1)
    vulns = trivy["vulnerabilities"]
    assert (vulns["reports"], vulns["critical"], vulns["high"], vulns["truncated"]) == (
        3, 3, 1, False,
    )  # fmt: skip
    assert [r["workload"] for r in vulns["items"]] == ["ReplicaSet/web", "ReplicaSet/api"]
    assert trivy["config"] == summary()["trivy"]["config"]
    assert kept["certificates"] == summary()["certificates"]
    # Only what names a credential, oldest first; TLS secrets are the certificates' part.
    assert kept["secrets"] == {
        "count": 4, "credentials": 2, "truncated": False,
        "items": [secret("db-password", "Opaque", 500),
                  secret("builder-token", "kubernetes.io/service-account-token", 10, "builder")],
    }  # fmt: skip

    many = summary()
    many["secrets"]["items"] = [secret(f"key-{i}", "Opaque", 400) for i in range(300)]
    assert len(security.kept(many)["secrets"]["items"]) == security.KEEP_SECRETS


def test_every_cluster_check_names_real_controls_and_a_task():
    known = {c.id for c in library.CONTROLS}
    for check in checks.CLUSTER_CHECKS:
        assert check.controls and set(check.controls) <= known, check.id
        assert check.fix["kind"] == "task" and check.fix["steps"], check.id
        assert check.id in checks.BY_ID


def test_the_cluster_checks_read_the_summary():
    found = results(security.kept(summary()))
    assert "K0" not in found
    assert {c: r["status"] for c, r in found.items()} == {
        "K1": "pass", "K2": "fail", "K3": "fail", "K4": "pass", "K5": "pass", "K6": "fail",
        "K7": "fail",
    }  # fmt: skip
    assert all(r["title"].startswith("prod: ") for r in found.values())
    # A fix out for over 30 days; a newer one, or none, is not late yet.
    assert "CVE-2026-1" in found["K2"]["found"] and "docker.io/shop:1.2" in found["K2"]["found"]
    assert "CVE-2026-2" not in found["K2"]["found"] and "CVE-2026-3" not in found["K2"]["found"]
    assert "Deployment/web" in found["K3"]["found"] and "KSV017" in found["K3"]["found"]
    assert "shop/web-tls" in found["K6"]["found"]
    assert "shop/db-password" in found["K7"]["found"]
    assert "settings" not in found["K7"]["found"] and "builder" not in found["K7"]["found"]
    assert (found["K5"]["severity"], found["K6"]["severity"]) == ("blocker", "warning")


def test_k7_is_not_checked_on_a_cut_read_of_the_secrets():
    cut = summary()
    cut["secrets"]["truncated"] = True
    cut["secrets"]["items"] = [secret("new-key", "Opaque", 10)]
    k7 = results(security.kept(cut))["K7"]
    assert k7["status"] == "unread" and "Only part of the Secrets was read" in k7["found"]
    cut["secrets"]["items"].append(secret("db-password", "Opaque", 500))
    k7 = results(security.kept(cut))["K7"]  # an old one is a finding, read whole or not
    assert k7["status"] == "fail" and "Not every Secret was read." in k7["found"]


def test_an_expired_certificate_blocks():
    raw = summary()
    raw["certificates"]["tls"]["items"][0]["not_after"] = until(-1)
    found = results(security.kept(raw))
    assert found["K5"]["status"] == "fail" and "shop/web-tls" in found["K5"]["found"]
    assert checks.blocks(found["K5"], set())
    assert not checks.blocks(found["K5"], {("K5", "c1")})  # accepted as a risk
    # cert-manager's Certificate for that same Secret is not counted twice, nor as expiring
    assert found["K6"]["status"] == "pass"


def test_a_missing_fix_date_counts_as_old():
    raw = summary()
    raw["trivy"]["vulnerabilities"]["items"][0]["top"] = [critical("CVE-2026-9", None)]
    assert results(security.kept(raw))["K2"]["status"] == "fail"


def test_without_trivy_its_checks_say_so_and_the_rest_still_run():
    raw = summary()
    raw["trivy"] = {"installed": False}
    found = results(security.kept(raw))
    assert found["K1"]["status"] == "fail" and "not installed" in found["K1"]["found"]
    for check in ("K2", "K3", "K4"):
        assert found[check]["status"] == "unread"
        assert "Trivy Operator" in found[check]["found"]
    assert found["K6"]["status"] == "fail" and found["K7"]["status"] == "fail"


def test_old_trivy_reports_are_not_current():
    raw = summary()
    for part in ("vulnerabilities", "config", "secrets"):
        raw["trivy"][part]["newest"] = ago(3)
    found = results(security.kept(raw))
    assert found["K1"]["status"] == "fail" and "more than two days" in found["K1"]["found"]
    for check in ("K2", "K3", "K4"):  # old lists never pass as current
        assert found[check]["status"] == "unread" and "two days" in found[check]["found"]
    raw = summary()  # vulnerability scans stopped while configuration audits go on
    raw["trivy"]["vulnerabilities"]["newest"] = ago(9)
    found = results(security.kept(raw))
    assert found["K2"]["status"] == "unread" and found["K3"]["status"] == "fail"
    raw["trivy"]["vulnerabilities"] |= {"items": [], "newest": None}
    found = results(security.kept(raw))  # installed, no report yet
    assert found["K2"]["status"] == "unread" and "not written" in found["K2"]["found"]


def test_more_certificates_than_one_read_are_unread_never_a_pass():
    raw = summary()
    raw["certificates"]["tls"]["truncated"] = True
    found = results(security.kept(raw))
    assert found["K5"]["status"] == found["K6"]["status"] == "unread"


def test_an_unreadable_certificate_is_unread_never_a_pass():
    raw = summary()
    raw["certificates"]["tls"]["items"].append({"namespace": "shop", "name": "bad-tls",
        "certificate": None, "error": "The certificate in tls.crt can't be read."})  # fmt: skip
    found = results(security.kept(raw))
    assert found["K5"]["status"] == found["K6"]["status"] == "unread"
    assert "shop/bad-tls" in found["K5"]["found"]
    raw = summary()
    raw["certificates"]["cert_manager"] = {"installed": True, "error": "Not allowed."}
    assert results(security.kept(raw))["K5"]["found"] == "Not allowed."


def test_a_scan_keeps_a_few_named_vulnerabilities_per_image():
    raw = summary()
    raw["trivy"]["vulnerabilities"]["items"][0]["top"] = [
        critical(f"CVE-2026-{n}", ago(40)) for n in range(20)
    ]
    raw["trivy"]["config"]["items"] *= 60
    kept = security.kept(raw)["trivy"]
    assert len(kept["vulnerabilities"]["items"][0]["top"]) == security.KEEP_TOP[0]
    assert len(kept["config"]["items"]) == security.KEEP_REPORTS and kept["config"]["truncated"]
    assert kept["config"]["scanned"] == 12


def test_a_read_cut_at_the_source_never_passes():
    raw = summary()
    for part in ("vulnerabilities", "config", "secrets"):
        raw["trivy"][part]["truncated"] = True
    found = results(security.kept(raw))
    for check in ("K2", "K3", "K4"):
        assert found[check]["status"] == "unread" and "one read" in found[check]["found"]


async def test_a_check_decides_on_more_than_a_scan_keeps(comp, app_for):
    raw = summary()
    noisy = [report(f"ReplicaSet/n{i}", "n:1", (5, 0), [critical("CVE-2026-5", ago(2))])
             for i in range(security.KEEP_REPORTS)]  # fmt: skip
    late = report("ReplicaSet/late", "late:1", (1, 0), [critical("CVE-2026-7", ago(99))])
    raw["trivy"]["vulnerabilities"]["items"] = [*noisy, late]  # the late one is past the cap
    comp.hub.clusters, comp.hub.security = PROD, {"c1": raw}
    read = await security.read(comp.app.state, PROD)
    kept, checked = read["clusters"]["c1"], read["checked"]["c1"]
    assert "checked" not in kept and len(kept["trivy"]["vulnerabilities"]["items"]) == 50
    assert results(checked)["K2"]["found"].count("CVE-2026-7") == 1
    assert results(kept)["K2"]["status"] == "unread"  # what is kept alone would not do


def test_a_part_that_could_not_be_read_is_unread_never_a_pass():
    raw = summary()
    raw["secrets"] = {"error": "Not allowed to list secrets."}
    raw["certificates"]["tls"] = {"error": "Not allowed to list TLS secrets."}
    raw["trivy"]["config"] = {"error": "Not allowed to list configuration audit reports."}
    found = results(security.kept(raw))
    assert found["K7"] == found["K7"] | {
        "status": "unread",
        "found": "Not allowed to list secrets.",
    }
    assert found["K5"]["status"] == found["K6"]["status"] == "unread"
    assert found["K3"]["status"] == "unread"
    odd = summary()
    odd["secrets"]["items"][2]["created"] = 12  # db-password
    assert results(security.kept(odd))["K7"]["status"] == "unread"


def test_a_cluster_that_did_not_answer_shows_as_such():
    found = results({"error": "Kubernetes is not responding."})
    assert list(found) == ["K0"]
    assert found["K0"]["status"] == "unread" and found["K0"]["severity"] == "warning"
    assert "Kubernetes is not responding." in found["K0"]["found"]
    assert "prod" in found["K0"]["title"]
    assert list(results(None)) == ["K0"]  # not read at all


async def test_a_scan_reads_through_the_relay_and_keeps_each_read(comp, app_for):
    facts_are(comp, FRESH)
    comp.hub.clusters = [
        {"id": i, "name": n} for i, n in (("c1", "prod"), ("c2", "test"), ("c3", "edge"))
    ]
    down = summary() | {"trivy": {"error": "Can't reach the cluster."},
                        "secrets": {"error": "Can't reach the cluster."}}  # fmt: skip
    down["certificates"] = {
        "tls": {"error": "Can't reach the cluster."},
        "cert_manager": {"installed": False},
    }
    comp.hub.security = {
        "c3": down,
        "c1": summary(),
        "c2": (503, {"code": "app_not_responding", "message": "Kubernetes is not responding."}),
    }
    account = {"id": "a1", "name": "Shop AWS", "provider": "aws", "graded_at": ago(1),
               "updated_at": ago(1), "error": None, "score": 80, "letter": "B",
               "findings": [{"rule": "s3_public", "title": "Bucket is public",
                             "severity": "high", "resource": "logs", "type": "s3_bucket",
                             "region": "eu-west-1", "found_at": ago(2)}] * 60}  # fmt: skip
    comp.hub.cloud = {"accounts": [account], "truncated": False}
    view = (await (await app_for()).post("/api/compliance/scans")).json()
    kept = (
        await (await app_for("viewer")).get(f"/api/compliance/scans/{view['scan']['id']}")
    ).json()
    read = kept["facts"]["security"]
    assert read["clusters"]["c1"] == {"name": "prod", **security.kept(summary())}
    assert read["clusters"]["c2"] == {"name": "test", "error": "Kubernetes is not responding."}
    assert read["clusters"]["c3"] == {
        "name": "edge",
        "error": "Can't reach the cluster.",
    }  # nothing read
    [cloud] = read["cloud"]["accounts"]
    assert cloud["open"] == 60 and len(cloud["findings"]) == security.KEEP_FINDINGS
    assert cloud["graded_at"] == ago(1) and cloud["score"] == 80  # the grade's own, as given
    # read as the app itself, so no person's scopes leave a cluster out
    assert {p for p, _ in comp.hub.relayed if "/security" in p} == {
        "/internal/relay/kubernetes/security/c1",
        "/internal/relay/kubernetes/security/c2",
        "/internal/relay/kubernetes/security/c3",
        "/internal/relay/infra/security",
    }
    assert not any(person for _, person in comp.hub.relayed)
    statuses = {(r["check"], r["target"]): r["status"] for r in kept["results"]}
    assert statuses[("K0", "c2")] == "unread" and ("K1", "c2") not in statuses
    assert statuses[("K2", "c1")] == "fail" and ("K0", "c1") not in statuses


async def test_no_cloud_app_or_kubernetes_app_is_said_plainly(comp, app_for):
    facts_are(comp, FRESH)
    comp.hub.clusters = copy.deepcopy(PROD)
    view = (await (await app_for()).post("/api/compliance/scans")).json()
    kept = (await (await app_for()).get(f"/api/compliance/scans/{view['scan']['id']}")).json()
    read = kept["facts"]["security"]
    assert read["cloud"] is None  # no Cloud app
    assert read["clusters"]["c1"] == {
        "name": "prod",
        "error": "The Kubernetes app is not installed.",
    }

    comp.hub.cloud = (503, {"code": "app_not_responding", "message": "Cloud is not responding."})
    view = (await (await app_for()).post("/api/compliance/scans")).json()
    kept = (await (await app_for()).get(f"/api/compliance/scans/{view['scan']['id']}")).json()
    assert kept["facts"]["security"]["cloud"] == {"error": "Cloud is not responding."}


def test_a_cluster_id_the_relay_cant_carry_is_never_sent():
    assert security.relayable("0a1b2c3d") and not security.relayable("../hub")
