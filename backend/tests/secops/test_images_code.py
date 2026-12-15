"""Images and code (S3d): names, the images scan from clusters and registries, code scans,
signing, search, and who may change what."""

import asyncio
from dataclasses import dataclass, field
from datetime import timedelta

from omnikrux.secops import imagenames
from omnikrux.secops.code import refs_in, to_hits
from omnikrux.secops.imagefacts import CodeHit, ImageRef, ImageScan, Package, Vuln
from omnikrux.secops.tools import ToolError
from tests.secops import fakes
from tests.secops.conftest import connect, settled

SECRET = "AKIAIOSFODNN7EXAMPLE"


@dataclass
class FakeRegistry:
    refs: dict[str, list[ImageRef]] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)

    async def repositories(self):
        return list(self.refs)

    async def tags(self, repo):
        return self.refs[repo]

    def auth(self):
        return ("u", "t")

    async def aclose(self):
        pass


def test_names_are_one_spelling():
    assert imagenames.split("nginx:1.25") == ("docker.io", "library/nginx", "1.25", None)
    assert imagenames.split("index.docker.io/acme/api:2")[0] == "docker.io"
    assert imagenames.split("ghcr.io/Acme/Api@sha256:ab")[1:] == ("acme/api", None, "sha256:ab")
    assert imagenames.split("$IMAGE") is None and imagenames.split("scratch") is None
    assert imagenames.key_of("registry-1.docker.io", "Acme/X") == "docker.io/acme/x"


def test_refs_in_dockerfile_and_yaml():
    refs = refs_in("Dockerfile", "FROM node:20 AS build\nFROM scratch\n")
    assert [(r["key"], r["tag"]) for r in refs] == [("docker.io/library/node", "20")]
    refs = refs_in("k8s/a.yaml", "spec:\n  containers:\n    - image: ghcr.io/acme/api:1.2.3\n")
    assert [(r["key"], r["tag"]) for r in refs] == [("ghcr.io/acme/api", "1.2.3")]


def test_secrets_are_masked_and_dependencies_group():
    raw = [
        CodeHit("secret", "a.env", 2, "aws-access-key-id", "critical", "AWS key", SECRET),
        CodeHit(
            "dependency",
            "package.json",
            None,
            "CVE-1",
            "high",
            "t",
            "",
            "lodash",
            "4.17.0",
            "4.17.21",
        ),
        CodeHit(
            "dependency", "package.json", None, "CVE-2", "medium", "t", "", "lodash", "4.17.0", None
        ),
    ]
    hits = to_hits(raw, {"package.json": '{"dependencies": {"lodash": "4.17.0"}}'})
    assert [h.check for h in hits] == ["code.secret", "code.dependency"]
    assert SECRET not in repr(hits)
    assert hits[1].severity == "high" and hits[1].target["fixed"] == "4.17.21"


async def test_code_scan_makes_findings_packages_and_sbom(sec, app_for):
    sec.platform.files = {"acme/web": {"package-lock.json": "{}", ".env": f"KEY={SECRET}"}}
    tools = sec.state.tools
    tools.hits = [
        CodeHit("secret", ".env", 1, "aws-access-key-id", "critical", "AWS key", SECRET),
        CodeHit(
            "dependency",
            "package-lock.json",
            None,
            "CVE-1",
            "high",
            "t",
            "",
            "lodash",
            "4.17.0",
            "4.17.21",
        ),
    ]
    tools.sbom = b'{"components": [{"name": "lodash", "version": "4.17.0", "purl": "pkg:npm/lodash@4.17.0"}]}'
    admin = await app_for("admin")
    await connect(admin)
    found = (await admin.get("/api/secops/findings?area=code")).json()["findings"]
    assert {f["check"] for f in found} == {"code.secret", "code.dependency"}
    assert SECRET not in (await admin.get("/api/secops/findings?area=code")).text
    hit = (await admin.get("/api/secops/search?q=lodash")).json()["matches"]
    assert [(m["package"], m["version"], m["in"]["kind"]) for m in hit] == [
        ("lodash", "4.17.0", "repo")
    ]
    assert (await admin.get("/api/secops/search?q=lodash<4.17.21")).json()["matches"]
    assert not (await admin.get("/api/secops/search?q=lodash<4.0")).json()["matches"]


async def test_missing_or_old_database_is_not_checked_never_a_pass(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": "FROM node:22\n"}}
    sec.state.tools.age = sec.state.clock() - timedelta(days=5)
    sec.state.tools.error = ToolError(
        "db_failed", "The vulnerability database could not be updated."
    )
    admin = await app_for("admin")
    await connect(admin)
    need = [g["need"] for g in (await admin.get("/api/secops/not-checked")).json()["not_checked"]]
    assert any("database" in n for n in need)


def image_scan(ref: ImageRef) -> ImageScan:
    return ImageScan(
        ref,
        (Vuln("CVE-9", "critical", "openssl", "3.0.1", "3.0.2", "bad"),),
        (Package("openssl", "3.0.1", "pkg:apk/openssl@3.0.1", "alpine"),),
        b'{"components": []}',
        None,
    )


async def run_images(admin) -> dict:
    answer = await admin.post("/api/secops/scans", json={})
    assert answer.status_code == 202, answer.text
    return await settled(admin, answer.json()["scans"][0]["id"])


async def test_cluster_images_are_scanned_and_rows_never_show_tokens(sec, app_for):
    sec.hub.clusters = [{"id": "k1", "name": "prod"}]
    sec.hub.relay["k1"] = {
        "installed": True,
        "page": 0,
        "more": False,
        "truncated": False,
        "images": [
            {
                "image": "index.docker.io/acme/api:1.0",
                "registry": "index.docker.io",
                "repository": "acme/api",
                "tag": "1.0",
                "digest": "sha256:aa",
                "updated": None,
                "workloads": [{"namespace": "default", "workload": "api", "container": "api"}],
                "vulns": [
                    {
                        "id": "CVE-9",
                        "severity": "critical",
                        "package": "openssl",
                        "installed": "3.0.1",
                        "fixed": "3.0.2",
                        "title": "bad",
                    }
                ],
                "packages": [{"name": "openssl", "version": "3.0.1", "purl": "", "kind": "alpine"}],
            }
        ],
    }
    admin = await app_for("admin")
    reg = FakeRegistry({"acme/lib": [ImageRef("ghcr.io", "acme/lib", "2.0", "sha256:bb")]})
    reg.skipped = ["secret-org"]
    sec.state.make_registry = lambda *a, **k: reg
    sec.state.tools.scan_image = lambda ref, cache, auth: _await(image_scan(ref))
    added = await admin.post(
        "/api/secops/registries",
        json={"kind": "ghcr", "name": "GHCR", "token": fakes.TOKEN, "username": "bob"},
    )
    assert added.status_code == 201 and fakes.TOKEN not in added.text
    assert fakes.TOKEN not in (await admin.get("/api/secops/registries")).text
    for _ in range(250):  # adding a registry starts the scan
        await asyncio.sleep(0.02)
        if not sec.state.scans:
            break
    scan = await run_images(admin)
    assert scan["state"] == "done"
    shown = (await admin.get("/api/secops/images")).json()
    keys = {i["id"] for i in shown["images"]}
    assert keys == {"docker.io/acme/api", "ghcr.io/acme/lib"}
    assert any("secret-org" in g["need"] for g in shown["not_checked"])
    finds = (await admin.get("/api/secops/findings?area=images")).json()["findings"]
    assert {f["check"] for f in finds} == {"img.vulnerable"} and len(finds) == 2
    assert fakes.TOKEN not in str(finds)
    # An unreachable Kubernetes app is not checked, and the images found stay open.
    sec.hub.relay["k1"] = {"error": "cluster is down"}
    await run_images(admin)
    assert len((await admin.get("/api/secops/findings?area=images")).json()["findings"]) == 2
    assert any(
        "cluster is down" in g["need"]
        for g in (await admin.get("/api/secops/images")).json()["not_checked"]
    )


async def _await(value):
    return value


async def test_registries_and_signing_are_admin_only(sec, app_for):
    admin, viewer, operator = (
        await app_for("admin"),
        await app_for("viewer"),
        await app_for("operator"),
    )
    body = {"kind": "ghcr", "name": "G", "token": fakes.TOKEN}
    assert (await viewer.get("/api/secops/registries")).status_code == 200
    for client in (viewer, operator):
        assert (await client.post("/api/secops/registries", json=body)).status_code == 403
        assert (await client.put("/api/secops/settings/signing", json={})).status_code == 403
    assert (
        await admin.put(
            "/api/secops/settings/signing",
            json={"identities": [{"name": "x", "identity": ".*", "issuer": "http://x"}]},
        )
    ).status_code == 422
    ok = await admin.put("/api/secops/settings/signing", json={})
    assert ok.status_code == 200
    assert [a["action"] for a in sec.hub.audit if a["action"].startswith("secops_signing")] == [
        "secops_signing_change"
    ]
    delete = await admin.delete("/api/secops/registries/nope")
    assert delete.status_code == 404
