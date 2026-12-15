"""The running images read for the Security app: grouping by digest, paging under the relay
budget, Trivy Operator missing, a report with no digest."""

from omnikrux.kube.client import make_api_client
from omnikrux.kubernetes import images as mod
from omnikrux.kubernetes.images import images
from tests.fakekube import FakeResource, kubeconfig_for
from tests.kubernetes.test_security import TRIVY, trivy_labels

DIGEST = "sha256:" + "a" * 64


def seed(server, *, with_sbom=True) -> None:
    server.resources.append(
        FakeResource(TRIVY, "v1alpha1", "vulnerabilityreports", "VulnerabilityReport", True)
    )
    server.resources.append(FakeResource(TRIVY, "v1alpha1", "sbomreports", "SbomReport", True))
    art = {"repository": "acme/api", "tag": "1.8.3", "digest": DIGEST}
    reg = {"server": "ghcr.io"}

    def vuln(ns, name, v):
        server.objects[f"vulnerabilityreports.{TRIVY}"][(ns, name)] = {
            "metadata": {"name": name, "namespace": ns,
                         "labels": trivy_labels("ReplicaSet", name, ns, "app")},
            "report": {"artifact": art, "registry": reg, "updateTimestamp": "2026-12-14T06:00:00Z",
                       "vulnerabilities": v},
        }  # fmt: skip

    one = {"vulnerabilityID": "CVE-1", "resource": "openssl", "installedVersion": "3.0.1",
           "fixedVersion": "3.0.9", "severity": "CRITICAL", "title": "Overflow"}  # fmt: skip
    vuln("shop", "web", [one, {**one, "vulnerabilityID": "CVE-2", "severity": "LOW",
                               "fixedVersion": ""}])  # fmt: skip
    vuln("shop", "worker", [one])  # same image, other workload, same CVE
    server.objects[f"vulnerabilityreports.{TRIVY}"][("x", "nodigest")] = {
        "metadata": {"name": "nodigest", "namespace": "x",
                     "labels": trivy_labels("Pod", "nodigest", "x", "c")},
        "report": {"artifact": {"repository": "library/old", "tag": "1"}, "vulnerabilities": []},
    }  # fmt: skip
    if with_sbom:
        server.objects[f"sbomreports.{TRIVY}"][("shop", "web")] = {
            "metadata": {"name": "web", "namespace": "shop",
                         "labels": trivy_labels("ReplicaSet", "web", "shop", "app")},
            "report": {"artifact": art, "registry": reg, "components": {"components": [
                {"name": "openssl", "version": "3.0.1", "type": "library",
                 "purl": "pkg:apk/alpine/openssl@3.0.1",
                 "properties": [{"name": "aquasecurity:trivy:PkgType", "value": "alpine"}]},
                {"name": "alpine", "version": "3.19", "type": "operating-system"},
            ]}},
        }  # fmt: skip


async def read(server, page=0) -> dict:
    api = await make_api_client(kubeconfig_for(server))
    try:
        return await images(api, page)
    finally:
        await api.close()


async def test_images_are_grouped_by_digest_with_every_vulnerability(fake_api):
    seed(fake_api)
    got = await read(fake_api)
    assert (got["installed"], got["page"], got["more"]) == (True, 0, False)
    by = {i["image"]: i for i in got["images"]}
    api = by["ghcr.io/acme/api:1.8.3"]
    assert (api["registry"], api["repository"], api["tag"], api["digest"]) == (
        "ghcr.io", "acme/api", "1.8.3", DIGEST)  # fmt: skip
    assert {w["workload"] for w in api["workloads"]} == {"ReplicaSet/web", "ReplicaSet/worker"}
    assert [(v["id"], v["severity"], v["fixed"]) for v in api["vulns"]] == [
        ("CVE-1", "critical", "3.0.9"), ("CVE-2", "low", None)]  # fmt: skip
    assert api["packages"] == [
        {"name": "openssl", "version": "3.0.1", "purl": "pkg:apk/alpine/openssl@3.0.1",
         "kind": "alpine"}]  # fmt: skip
    old = by["library/old:1"]  # no digest: kept by its image text
    assert old["digest"] is None and old["vulns"] == []
    assert api["vuln_report"] is True and old["vuln_report"] is True


async def test_an_image_with_only_an_sbom_report_says_its_vulnerabilities_are_not_read(fake_api):
    seed(fake_api)
    fake_api.objects[f"vulnerabilityreports.{TRIVY}"].clear()
    fake_api.objects[f"vulnerabilityreports.{TRIVY}"][("z", "z")] = {}  # an odd one, skipped
    got = await read(fake_api)
    [api] = [i for i in got["images"] if i["digest"]]
    assert api["vuln_report"] is False and api["vulns"] == [] and api["packages"]


async def test_without_sbom_reports_vulnerabilities_still_come(fake_api):
    seed(fake_api, with_sbom=False)
    fake_api.resources = [r for r in fake_api.resources if r.plural != "sbomreports"]
    got = await read(fake_api)
    assert got["installed"] and got["images"][0]["packages"] == []


async def test_trivy_operator_missing(fake_api):
    assert await read(fake_api) == {"installed": False, "page": 0, "more": False, "images": []}


async def test_pages_stay_under_the_budget_and_a_huge_image_drops_packages(fake_api, monkeypatch):
    seed(fake_api)
    monkeypatch.setattr(mod, "BUDGET", 800)
    first = await read(fake_api, 0)
    assert first["more"] is True
    seen = list(first["images"])
    page = 1
    while first["more"]:
        first = await read(fake_api, page)
        seen += first["images"]
        page += 1
    assert len(seen) == 2 and await read(fake_api, 9) | {"truncated": 0} == {
        "installed": True, "page": 9, "more": False, "images": [], "truncated": 0}  # fmt: skip
    monkeypatch.setattr(mod, "BUDGET", 500)
    cut = [i for i in (await read(fake_api, 1))["images"] if i["digest"]]
    assert cut[0]["packages_cut"] is True and cut[0]["packages"] == []
    assert len(cut[0]["vulns"]) == 2


async def test_a_vulnerability_report_and_an_sbom_report_of_one_digest_merge_to_scanned(fake_api):
    seed(fake_api)
    got = await read(fake_api)
    [api] = [i for i in got["images"] if i["digest"]]
    assert api["vuln_report"] is True and api["vulns"] and api["packages"]
