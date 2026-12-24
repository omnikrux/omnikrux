"""Images and code (S3d): names, the images scan from clusters and registries, code scans,
signing, search, and who may change what."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from omnikrux.secops import imagenames, images
from omnikrux.secops.code import bump_edit, fix_version, refs_in, to_hits
from omnikrux.secops.imagefacts import CodeHit, ImageRef, ImageScan, Package, Signature, Vuln
from omnikrux.secops.models import Connection, Finding, Image, RegistryConn, Repo, Scan
from omnikrux.secops.registries import RegistryError
from omnikrux.secops.tools import ToolError
from tests.secops import fakes
from tests.secops.conftest import connect, rescan, settled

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
            "dependency",
            "package.json",
            None,
            "CVE-2",
            "medium",
            "t",
            "",
            "lodash",
            "4.17.0",
            "4.17.12",
        ),
    ]
    hits = to_hits(raw, {"package.json": '{"dependencies": {"lodash": "4.17.0"}}'})
    assert [h.check for h in hits] == ["code.secret", "code.dependency"]
    assert SECRET not in repr(hits)
    assert hits[1].severity == "high" and hits[1].target["fixed"] == "4.17.21"


def test_fix_version_ignores_lower_branch_fix():
    assert fix_version("3.0.1", ["3.0.5, 3.2.13", "3.1.9"]) == "3.2.13"


def test_a_fix_version_is_newer_and_fixes_everything_or_there_is_none():
    django = ["3.2.13, 2.2.28", "3.0.14, 3.1.8, 2.2.20", "3.2.4, 3.1.12, 2.2.24"]
    assert fix_version("3.2.0", django) == "3.2.13"  # never 3.1.9 for an installed 3.2.0
    assert fix_version("4.17.0", ["4.17.21", "4.17.12"]) == "4.17.21"
    assert fix_version("v1.2.0", ["2.0.1, 1.2.9"]) == "1.2.9"  # stays on the major
    assert fix_version("1.2.0", ["1.2.9", "2.0.0"]) == "2.0.0"
    assert fix_version("3.2.0", ["3.2.13, 4.0.4", "4.0.2"]) == "4.0.4"
    assert fix_version("3.2.0", ["3.2.13, 4.1.2-1", "4.0.5"]) is None  # 4.0.5 may not fix it
    for installed, fixes in [
        ("3.2.0", ["3.1.9"]),  # older than installed
        ("1.0.0", ["1.0.1", ""]),  # one has no fix
        ("1.0.0", ["2.0.0rc1"]),
        ("0.0.0-20220314234659-1baeb1ce4c0b", ["0.1.0"]),
    ]:
        assert fix_version(installed, fixes) is None, (installed, fixes)
    raised = {"package.json": '{\n  "dependencies": {\n    "lodash": "^5.0.0"\n  }\n}'}
    assert bump_edit("package-lock.json", raised, "lodash", "4.17.0", "4.17.21") is None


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
                "vuln_report": True,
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
    await _idle(sec)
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


# ---------------------------------------------------------------- newer tag, fix PR, signatures

DIGESTS = {"1.0.0": "sha256:a0", "1.0.1": "sha256:a1", "1.0.2": "sha256:a2"}
OLD = (
    Vuln("CVE-1", "critical", "openssl", "3.0.1", "3.0.2", "bad"),
    Vuln("CVE-2", "high", "zlib", "1.2", "1.3", "bad"),
)
FILES = {
    "Dockerfile": "FROM ghcr.io/acme/api:1.0.0\nRUN true\n",
    "k8s/deploy.yaml": "spec:\n  containers:\n    - image: ghcr.io/acme/api:1.0.0\n",
}


def running_api(sec):
    sec.hub.clusters = [{"id": "k1", "name": "prod"}]
    sec.hub.relay["k1"] = {"installed": True, "page": 0, "more": False, "images": [{
        "image": "ghcr.io/acme/api:1.0.0", "registry": "ghcr.io", "repository": "acme/api",
        "tag": "1.0.0", "digest": DIGESTS["1.0.0"], "updated": None, "vuln_report": True,
        "workloads": [{"namespace": "d", "workload": "api", "container": "api"}],
        "vulns": [{"id": v.id, "severity": v.severity, "package": v.package,
                   "installed": v.installed, "fixed": v.fixed, "title": v.title} for v in OLD],
        "packages": [],
    }]}  # fmt: skip


async def api_finding(sec, app_for, by_tag: dict[str, tuple[Vuln, ...]]):
    """The api image runs at 1.0.0; the registry also has 1.0.1 and 1.0.2, scanned as given."""
    sec.platform.files = {"acme/web": dict(FILES)}
    running_api(sec)
    refs = [ImageRef("ghcr.io", "acme/api", t, d) for t, d in reversed(DIGESTS.items())]
    reg = FakeRegistry({"acme/api": refs})
    sec.state.make_registry = lambda *a, **k: reg

    async def scan(ref, cache, auth):
        sec.state.tools.writable.append(await fakes.writable_soon(sec.state))
        return ImageScan(ref, by_tag[ref.tag], (), b'{"components": []}', None)

    sec.state.tools.scan_image = scan
    admin = await app_for("admin")
    await connect(admin)
    await admin.post(
        "/api/secops/registries", json={"kind": "ghcr", "name": "G", "token": fakes.TOKEN}
    )
    await _idle(sec)
    await run_images(admin)
    found = (await admin.get("/api/secops/findings?area=images")).json()["findings"]
    return admin, next(f for f in found if f["target"]["image"] == "ghcr.io/acme/api")


async def test_a_newer_tag_that_fixes_gives_a_fix_pr_for_dockerfile_and_manifest(sec, app_for):
    better = (Vuln("CVE-2", "high", "zlib", "1.2", "1.3", "bad"),)
    admin, finding = await api_finding(
        sec,
        app_for,
        {"1.0.0": OLD, "1.0.1": better, "1.0.2": OLD + (Vuln("CVE-3", "critical", "x", "1", "2"),)},
    )
    proof = finding["target"]["proof"]
    assert proof["tag"] == "1.0.1" and proof["fixes"] == 1  # 1.0.2 adds a new critical
    full = (await admin.get(f"/api/secops/findings/{finding['id']}")).json()
    assert {e["path"] for e in full["edits"]} == {"Dockerfile", "k8s/deploy.yaml"}
    operator = await app_for("operator")
    fix = (await operator.post(f"/api/secops/findings/{finding['id']}/fixes")).json()
    assert "-FROM ghcr.io/acme/api:1.0.0\n+FROM ghcr.io/acme/api:1.0.1\n" in fix["diff"]
    assert (
        "-    - image: ghcr.io/acme/api:1.0.0\n+    - image: ghcr.io/acme/api:1.0.1\n"
        in fix["diff"]
    )


async def test_a_scan_holds_no_database_lock_while_it_waits_on_the_network(sec, app_for):
    better = (Vuln("CVE-2", "high", "zlib", "1.2", "1.3", "bad"),)
    await api_finding(sec, app_for, {"1.0.0": OLD, "1.0.1": better, "1.0.2": better})
    assert len(sec.state.tools.writable) > 2 and all(sec.state.tools.writable)


async def test_a_newer_tag_with_a_new_critical_gives_written_steps_only(sec, app_for):
    worse = OLD + (Vuln("CVE-3", "critical", "x", "1", "2"),)
    admin, finding = await api_finding(sec, app_for, {"1.0.0": OLD, "1.0.1": worse, "1.0.2": worse})
    assert finding["target"]["proof"] is None
    full = (await admin.get(f"/api/secops/findings/{finding['id']}")).json()
    assert not full["edits"]
    operator = await app_for("operator")
    assert (await operator.post(f"/api/secops/findings/{finding['id']}/fixes")).status_code == 409


async def test_signature_states_and_the_trust_that_was_asked(sec, app_for):
    asked = []
    states = {"sha256:a0": "ours_keyless", "sha256:a1": "ours_key", "sha256:a2": "other"}

    async def verify(ref, keys, identities, auth):
        asked.append((keys, identities))
        return Signature(states.get(ref.digest, "not_checked"), signer="s", note="no answer")

    sec.state.tools.verify = verify
    admin, _ = await api_finding(sec, app_for, {"1.0.0": OLD, "1.0.1": OLD, "1.0.2": OLD})
    pem = "-----BEGIN PUBLIC KEY-----\nabc\n-----END PUBLIC KEY-----"
    assert (
        await admin.put("/api/secops/settings/signing", json={"keys": [{"name": "k", "pem": pem}]})
    ).status_code == 200
    await _idle(sec)
    await run_images(admin)
    await _idle(sec)  # run_images waits for the repo scan only; the images scan runs beside it
    keys, ids = next(a for a in reversed(asked) if a[0])  # the scan that ran with the key
    assert keys[0][0] == "k" and any("acme" in rx for _, rx in ids)  # the connected org is ours
    detail = (await admin.get("/api/secops/images/detail?id=ghcr.io/acme/api")).json()
    seen = {r["digest"]: r["signature"]["state"] for r in detail["rows"]}
    assert seen["sha256:a0"] == "ours_keyless"
    assert set(seen.values()) <= {"ours_keyless", "ours_key", "other", "not_checked"}


async def test_a_docker_hub_login_failure_is_not_checked_in_plain_words(sec, app_for):
    class Refused(FakeRegistry):
        async def repositories(self):
            raise RegistryError("auth", "login")

    sec.state.make_registry = lambda *a, **k: Refused()
    admin = await app_for("admin")
    added = await admin.post(
        "/api/secops/registries",
        json={"kind": "dockerhub", "name": "Hub", "token": fakes.TOKEN, "username": "bob"},
    )
    assert added.status_code == 201
    await _idle(sec)
    need = [g["need"] for g in (await admin.get("/api/secops/images")).json()["not_checked"]]
    assert any("Docker Hub refused the login" in n for n in need)
    assert fakes.TOKEN not in str(need)


async def test_a_secret_is_masked_when_stored_and_in_every_answer(sec, app_for):
    from sqlalchemy import select

    from omnikrux.secops.models import Finding

    sec.platform.files = {"acme/web": {".env": f"KEY={SECRET}"}}
    sec.state.tools.hits = [
        CodeHit("secret", ".env", 1, "aws-access-key-id", "critical", "AWS key", f"KEY={SECRET}")
    ]
    admin = await app_for("admin")
    await connect(admin)
    async with sec.state.sessionmaker() as session:
        stored = [
            f.evidence for f in await session.scalars(select(Finding).where(Finding.area == "code"))
        ]
    assert stored and all(SECRET not in e for e in stored)
    listing = (await admin.get("/api/secops/findings?area=code")).json()["findings"]
    one = (await admin.get(f"/api/secops/findings/{listing[0]['id']}")).text
    assert SECRET not in str(listing) and SECRET not in one


async def test_a_new_secret_above_an_accepted_one_does_not_take_its_place(sec, app_for):
    from datetime import timedelta

    other = "AKIAIOSFODNN7OTHER99"
    sec.platform.files = {"acme/web": {".env": f"KEY={SECRET}"}}
    sec.state.tools.hits = [
        CodeHit("secret", ".env", 1, "aws-access-key-id", "critical", "AWS key", f"KEY={SECRET}")
    ]
    admin = await app_for("admin")
    conn = await connect(admin)
    listed = (await admin.get("/api/secops/findings?area=code")).json()["findings"]
    until = (sec.state.clock().date() + timedelta(days=30)).isoformat()
    ok = await admin.post(f"/api/secops/findings/{listed[0]['id']}/accept",
                          json={"reason": "Known test key", "until": until})  # fmt: skip
    assert ok.status_code == 200
    sec.platform.files = {"acme/web": {".env": f"NEW={other}\nKEY={SECRET}"}}
    sec.state.tools.hits = [
        CodeHit("secret", ".env", 1, "aws-access-key-id", "critical", "AWS key", f"NEW={other}"),
        CodeHit("secret", ".env", 2, "aws-access-key-id", "critical", "AWS key", f"KEY={SECRET}"),
    ]
    await rescan(admin, conn["id"])
    now = (await admin.get("/api/secops/findings?area=code&status=all")).json()["findings"]
    by_status = {f["status"]: f for f in now}
    assert by_status["accepted"]["id"] == listed[0]["id"]
    assert by_status["open"]["id"] != listed[0]["id"]


async def test_a_replaced_secret_does_not_inherit_the_old_acceptance(sec, app_for):
    from datetime import timedelta

    other = "AKIAIOSFODNN7OTHER99"
    sec.platform.files = {"acme/web": {".env": f"KEY={SECRET}"}}
    sec.state.tools.hits = [
        CodeHit("secret", ".env", 1, "aws-access-key-id", "critical", "AWS key", f"KEY={SECRET}")
    ]
    admin = await app_for("admin")
    conn = await connect(admin)
    listed = (await admin.get("/api/secops/findings?area=code")).json()["findings"]
    assert "lh" not in listed[0]["target"]
    until = (sec.state.clock().date() + timedelta(days=30)).isoformat()
    await admin.post(f"/api/secops/findings/{listed[0]['id']}/accept",
                     json={"reason": "Known test key", "until": until})  # fmt: skip
    sec.platform.files = {"acme/web": {".env": f"KEY={other}"}}
    sec.state.tools.hits = [
        CodeHit("secret", ".env", 1, "aws-access-key-id", "critical", "AWS key", f"KEY={other}")
    ]
    await rescan(admin, conn["id"])
    now = (await admin.get("/api/secops/findings?area=code")).json()["findings"]
    assert [f["status"] for f in now] == ["open"] and now[0]["id"] != listed[0]["id"]


async def test_long_code_and_search_lists_say_when_they_are_cut(sec, app_for, monkeypatch):
    from omnikrux.secops import api

    sec.platform.files = {"acme/web": {"package-lock.json": "{}", ".env": f"KEY={SECRET}"}}
    sec.state.tools.hits = [
        CodeHit("secret", ".env", i, "aws-access-key-id", "critical", "AWS key", SECRET)
        for i in range(1, 4)
    ]
    sec.state.tools.sbom = b'{"components": [{"name": "lodash", "version": "4.17.0"}]}'
    monkeypatch.setattr(api, "CODE_LIST_LIMIT", 2)
    monkeypatch.setattr(api, "SEARCH_ROW_LIMIT", 1)
    admin = await app_for("admin")
    await connect(admin)
    got = (await admin.get("/api/secops/code")).json()
    assert len(got["findings"]) == 2 and got["total"] == 3
    assert (await admin.get("/api/secops/search?q=lodash")).json()["truncated"] is True


def test_compose_files_with_the_current_names_are_read():
    from omnikrux.secops.code import wanted

    assert all(wanted(n) for n in ("compose.yaml", "deploy/compose.prod.yml", "docker-compose.yml"))
    assert not wanted("composer.json")


# ---------------------------------------------------------------- review fixes


async def test_a_lockfile_that_cannot_be_read_keeps_its_findings(sec, app_for):
    sec.platform.files = {"acme/web": {"package-lock.json": "{}"}}
    sec.state.tools.hits = [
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
        )
    ]
    admin = await app_for("admin")
    conn = await connect(admin)
    assert len((await admin.get("/api/secops/findings?area=code")).json()["findings"]) == 1
    sec.platform.files["acme/web"]["package-lock.json"] = None  # too big to read
    sec.state.tools.hits = []
    answer = await admin.post("/api/secops/scans", json={"connection_id": conn["id"]})
    await settled(admin, answer.json()["scans"][0]["id"])
    assert len((await admin.get("/api/secops/findings?area=code")).json()["findings"]) == 1
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert repo["state"] == "partly" and "could not be read" in repo["note"]


async def test_an_operator_that_is_gone_does_not_close_running_images(sec, app_for):
    admin, finding = await api_finding(sec, app_for, {t: OLD for t in DIGESTS})
    sec.hub.relay["k1"] = {"installed": False, "page": 0, "more": False, "images": []}
    sec.state.make_registry = lambda *a, **k: FakeRegistry({})
    await run_images(admin)
    open_ = (await admin.get("/api/secops/findings?area=images")).json()["findings"]
    assert finding["id"] in {f["id"] for f in open_}


async def test_one_image_that_fails_does_not_block_the_others(sec, app_for):
    scanned = []

    async def scan(ref, cache, auth):
        scanned.append(ref.tag)
        if ref.tag == "1.0.2":
            raise ToolError("failed", "Trivy scan failed: unsupported")
        return image_scan(ref)

    sec.state.make_registry = lambda *a, **k: FakeRegistry(
        {"acme/api": [ImageRef("ghcr.io", "acme/api", t, d) for t, d in reversed(DIGESTS.items())]}
    )
    sec.state.tools.scan_image = scan
    admin = await app_for("admin")
    await admin.post(
        "/api/secops/registries", json={"kind": "ghcr", "name": "G", "token": fakes.TOKEN}
    )
    await _idle(sec)
    assert "1.0.1" in scanned and "1.0.0" in scanned
    need = [g["need"] for g in (await admin.get("/api/secops/images")).json()["not_checked"]]
    assert any("1.0.2" in n for n in need)


async def test_a_running_image_without_its_vulnerability_report_is_not_scanned(sec, app_for):
    running_api(sec)
    entry = sec.hub.relay["k1"]["images"][0]
    entry["vuln_report"] = False  # SBOM only: Trivy Operator has not written the report yet
    entry["vulns"] = []
    entry["packages"] = [{"name": "zlib", "version": "1.2", "purl": "", "kind": "alpine"}]
    sec.state.make_registry = lambda *a, **k: FakeRegistry({})
    admin = await app_for("admin")
    await connect(admin)
    await admin.post(  # a registry makes Scan now include the images scan
        "/api/secops/registries", json={"kind": "ghcr", "name": "G", "token": fakes.TOKEN}
    )
    await run_images(admin)
    await _idle(sec)
    [row] = (await admin.get("/api/secops/images")).json()["images"]
    assert row["scanned"] is False and row["worst"] is None and row["scanned_at"] is None
    assert "acme/api" not in str((await admin.get("/api/secops/findings?area=images")).json())
    needs = (await admin.get("/api/secops/images")).json()["not_checked"]
    assert "Vulnerability report pending for 1 running images" in str(needs)

    entry["vuln_report"] = True  # the report arrives: now it is counted
    await run_images(admin)
    await _idle(sec)
    [row] = (await admin.get("/api/secops/images")).json()["images"]
    assert row["scanned"] is True


async def test_an_older_kubernetes_app_without_the_flag_is_never_clean(sec, app_for):
    running_api(sec)
    del sec.hub.relay["k1"]["images"][0]["vuln_report"]
    sec.state.make_registry = lambda *a, **k: FakeRegistry({})
    admin = await app_for("admin")
    await connect(admin)
    await admin.post(  # a registry makes Scan now include the images scan
        "/api/secops/registries", json={"kind": "ghcr", "name": "G", "token": fakes.TOKEN}
    )
    await run_images(admin)
    await _idle(sec)
    [row] = (await admin.get("/api/secops/images")).json()["images"]
    assert row["scanned"] is False


async def test_an_image_scanned_before_keeps_its_data_while_its_report_is_rewritten(sec, app_for):
    sec.platform.files = {"acme/web": dict(FILES)}
    running_api(sec)  # runs with a vulnerability report
    sec.state.make_registry = lambda *a, **k: FakeRegistry({})
    admin = await app_for("admin")
    await connect(admin)
    await admin.post(
        "/api/secops/registries", json={"kind": "ghcr", "name": "G", "token": fakes.TOKEN}
    )
    await run_images(admin)
    await _idle(sec)
    before = (await admin.get("/api/secops/images")).json()["images"]
    assert before[0]["scanned"] is True and before[0]["fixable"]
    sec.hub.relay["k1"]["images"][0]["vuln_report"] = False  # Operator is rescanning
    sec.hub.relay["k1"]["images"][0]["vulns"] = []
    await run_images(admin)
    await _idle(sec)
    after = (await admin.get("/api/secops/images")).json()["images"]
    assert after[0]["counts"] == before[0]["counts"] and after[0]["scanned"] is True
    assert (await admin.get("/api/secops/findings?area=images")).json()["findings"]


def test_a_new_running_digest_without_a_report_is_not_judged_by_an_older_digest():
    from types import SimpleNamespace as R

    from omnikrux.secops.images import current_rows

    now = datetime(2026, 12, 15, tzinfo=UTC)
    old = R(workloads=[], scanned_at=now, pushed=now)
    new = R(workloads=[{"workload": "api"}], scanned_at=None, pushed=None)
    assert current_rows([old, new]) == []
    assert current_rows([old]) == [old]


async def _idle(sec):
    """Wait for every scan to end; a loaded machine gets 30 s, and a scan that never ends fails."""
    for _ in range(1500):
        if not sec.state.scans:
            return
        await asyncio.sleep(0.02)
    raise AssertionError("a scan did not finish in 30 s")


async def test_scan_now_scans_images_when_only_a_cluster_is_joined(sec, app_for):
    operator = await app_for("operator")
    assert (await operator.post("/api/secops/scans", json={})).status_code == 409  # nothing at all
    sec.hub.clusters = [{"id": "k1", "name": "prod"}]
    sec.hub.relay["k1"] = {"installed": True, "page": 0, "more": False, "images": []}
    answer = await operator.post("/api/secops/scans", json={})
    assert answer.status_code == 202
    scans = answer.json()["scans"]
    assert [s["connection_id"] for s in scans] == ["images"]
    assert (await settled(operator, scans[0]["id"]))["state"] == "done"


async def test_a_saved_dependency_fix_that_would_lower_the_version_gets_no_pr(sec, app_for):
    sec.platform.files = {"acme/web": {"requirements.txt": "django==3.2.0\n"}}
    sec.state.tools.hits = [
        CodeHit(
            "dependency",
            "requirements.txt",
            None,
            "CVE-1",
            "high",
            "t",
            "",
            "django",
            "3.2.0",
            "3.2.13",
        )
    ]
    admin = await app_for("admin")
    await connect(admin)
    found = (await admin.get("/api/secops/findings?area=code")).json()["findings"]
    async with sec.state.sessionmaker() as session:
        row = await session.get(Finding, found[0]["id"])
        row.target = {**row.target, "fixed": "3.1.9"}  # as an older version saved it
        await session.commit()
    operator = await app_for("operator")
    got = await operator.post(f"/api/secops/findings/{found[0]['id']}/fixes")
    assert got.status_code == 409 and "Scan again" in got.text


def test_image_title_names_the_image_and_the_flaws_in_words():
    from omnikrux.secops.images import image_title

    assert (
        image_title("nginx", {"critical": 12, "high": 65}, 3)
        == "nginx has 12 critical and 65 high flaws, some with a fix"
    )
    assert (
        image_title("nginx", {"critical": 0, "high": 0}, 0)
        == "nginx has known flaws, none with a fix yet"
    )


def test_two_versions_of_one_package_make_one_hit_with_the_worst_severity():
    def dep(cve, severity, installed, fixed):
        return CodeHit("dependency", "package-lock.json", None, cve, severity, "t", "",
                       "lodash", installed, fixed)  # fmt: skip

    raw = [dep("CVE-1", "medium", "3.10.1", "3.10.2"), dep("CVE-2", "critical", "4.0.0", "4.0.1")]
    (hit,) = to_hits(raw, {})
    assert hit.severity == "critical"
    assert "3.10.1, 4.0.0" in hit.title and hit.target["installed"] == "3.10.1, 4.0.0"
    assert hit.target["fixed"] is None and not hit.edits
    assert {v["installed"] for v in hit.target["vulns"]} == {"3.10.1", "4.0.0"}


async def test_registry_images_over_the_budget_all_get_scanned_over_two_runs(
    sec, app_for, monkeypatch
):
    monkeypatch.setattr("omnikrux.secops.images.MAX_SCANS", 2)
    names = ["acme/a", "acme/b", "acme/c"]
    reg = FakeRegistry({n: [ImageRef("ghcr.io", n, "1", None)] for n in names})
    sec.state.make_registry = lambda *a, **k: reg
    sec.state.tools.scan_image = lambda ref, cache, auth: _await(image_scan(ref))
    admin = await app_for("admin")
    added = await admin.post(
        "/api/secops/registries",
        json={"kind": "ghcr", "name": "GHCR", "token": fakes.TOKEN, "username": "bob"},
    )
    assert added.status_code == 201
    await _idle(sec)
    await run_images(admin)
    sec.state.tools.age = sec.state.clock() + timedelta(hours=1)  # the next day's database
    await run_images(admin)
    async with sec.state.sessionmaker() as session:
        rows = list(await session.scalars(select(Image)))
    assert {r.repository: r.scanned_at is not None for r in rows} == dict.fromkeys(names, True)


async def test_an_image_that_always_fails_does_not_starve_the_others(sec, app_for, monkeypatch):
    from omnikrux.secops.tools import ToolError

    monkeypatch.setattr("omnikrux.secops.images.MAX_SCANS", 1)
    names = ["acme/a", "acme/b"]
    reg = FakeRegistry({n: [ImageRef("ghcr.io", n, "1", None)] for n in names})
    sec.state.make_registry = lambda *a, **k: reg

    async def scan(ref, cache, auth):
        if ref.repository == "acme/a":
            raise ToolError("failed", "cannot read this image")
        return image_scan(ref)

    sec.state.tools.scan_image = scan
    admin = await app_for("admin")
    await admin.post(
        "/api/secops/registries",
        json={"kind": "ghcr", "name": "GHCR", "token": fakes.TOKEN, "username": "bob"},
    )
    await _idle(sec)
    await run_images(admin)
    await run_images(admin)
    async with sec.state.sessionmaker() as session:
        rows = list(await session.scalars(select(Image)))
    assert {r.repository: r.scanned_at is not None for r in rows}["acme/b"] is True


async def test_images_of_an_organization_the_token_cannot_list_are_kept(sec, app_for):
    reg = FakeRegistry({"acme/lib": [ImageRef("ghcr.io", "acme/lib", "2.0", "sha256:bb")]})
    sec.state.make_registry = lambda *a, **k: reg
    sec.state.tools.scan_image = lambda ref, cache, auth: _await(image_scan(ref))
    admin = await app_for("admin")
    await admin.post(
        "/api/secops/registries",
        json={"kind": "ghcr", "name": "GHCR", "token": fakes.TOKEN, "username": "bob"},
    )
    await _idle(sec)
    await run_images(admin)
    assert len((await admin.get("/api/secops/findings?area=images")).json()["findings"]) == 1
    reg.refs.clear()  # the organization is not listed today ...
    reg.skipped = ["acme"]  # ... because the token may not list it
    await run_images(admin)
    assert [i["id"] for i in (await admin.get("/api/secops/images")).json()["images"]] == [
        "ghcr.io/acme/lib"
    ]
    assert len((await admin.get("/api/secops/findings?area=images")).json()["findings"]) == 1


async def test_only_owners_of_repos_in_scope_are_trusted_signers(sec, app_for):
    admin = await app_for("admin")
    await connect(admin)
    async with sec.state.sessionmaker() as session:
        conn = await session.scalar(select(Connection))
        conn.mode, conn.excluded = "all", ["other/b"]
        await session.execute(delete(Repo))
        for i, (name, listed) in enumerate(
            (("mine/a", True), ("other/b", True), ("gone/c", False))
        ):
            session.add(Repo(id=f"r{i}", connection_id=conn.id, platform_id=str(i), full_name=name,
                             default_branch="main", head="h", public=False, archived=False,
                             url="https://x", listed=listed))  # fmt: skip
        await session.commit()
        _, ids = await images.keyless_and_keys(session)
    text = " ".join(rx for _, rx in ids)
    assert "mine" in text and "other" not in text and "gone" not in text


async def test_one_repository_the_token_may_not_read_does_not_stop_the_others(sec):
    class Partly(FakeRegistry):
        async def tags(self, repo):
            if repo == "acme/a":
                raise RegistryError("forbidden", "no")
            return self.refs[repo]

    refs = {
        n: [ImageRef("ghcr.io", n, "1", f"sha256:{n[-1]}")] for n in ("acme/a", "acme/b", "acme/c")
    }
    sec.state.make_registry = lambda *a, **k: Partly(refs)

    async def scan(ref, cache, auth):
        return image_scan(ref)

    sec.state.tools.scan_image = scan
    reg = RegistryConn(id="r1", kind="ghcr", name="G", token=sec.state.box.encrypt(b"t"),
                       mode="all", chosen=[], excluded=[])  # fmt: skip
    out, gaps, complete, _ = await images.read_registry(
        sec.state, reg, None, {"scans": 10}, {"fresh": set(), "running": set()}
    )
    assert sorted(ref.repository for ref, _ in out) == ["acme/b", "acme/c"]
    assert not complete and any("acme/a" in words for _, _, words in gaps)


async def test_images_that_cannot_be_checked_do_not_take_every_turn(sec):
    asked, start = [], datetime(2026, 12, 1, tzinfo=UTC)

    async def verify(ref, keys, identities, auth):
        asked.append(ref.repository)
        return Signature("not_checked", note="no login")

    sec.state.tools.verify = verify
    async with sec.state.sessionmaker() as session:
        for i in range(41):
            session.add(Image(id=f"i{i}", key=f"ghcr.io/acme/{i:02}", ident=f"sha256:{i}",
                              host="ghcr.io", repository=f"acme/{i:02}", digest=f"sha256:{i}",
                              workloads=[], scanned_at=start, seen_at=start))  # fmt: skip
        session.add(
            Scan(id="s", connection_id="", started_at=start, started_by="t", state="running")
        )
        await session.commit()
        for day in (0, 1):
            now = start + timedelta(days=day, hours=1)
            sec.state.clock = lambda at=now: at
            budget = {"verify": images.MAX_VERIFY, "proofs": 0, "scans": 0}
            await images.findings(sec.state, session, "s", now, False, set(), {}, budget, None)
    assert "acme/40" in asked[images.MAX_VERIFY :]


def test_a_file_of_equal_image_lines_is_not_searched_without_end():
    from omnikrux.secops import code

    assert code.refs_in("k8s/a.yaml", "image: nginx:1.0\n" * 300) == []
    many = "".join(f"image: nginx:1.{i}\n" for i in range(code.MAX_REFS + 50))
    assert len(code.refs_in("k8s/a.yaml", many)) == code.MAX_REFS
