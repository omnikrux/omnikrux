import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from omnikrux.secops.imagefacts import ImageRef
from omnikrux.secops.tools import ToolError, cosign, kyverno, trivy

S = Path(__file__).parent / "samples"
REF = ImageRef("ghcr.io", "acme/api", "1.0", None)


def load(name):
    return (S / name).read_text()


def test_parse_fs_masks_and_maps():
    hits = trivy.parse_fs(json.loads(load("trivy_fs.json")))
    dep, unk, sec, cfg = hits
    assert (dep.kind, dep.severity, dep.package, dep.fixed) == (
        "dependency",
        "high",
        "lodash",
        "4.17.21",
    )
    assert unk.severity == "low" and unk.fixed is None
    assert sec.kind == "secret" and sec.line == 3 and "AKIA" not in repr(sec)
    assert (cfg.kind, cfg.check, cfg.line) == ("config", "AVD-AWS-0088", 12)


def test_parse_image_takes_digest_from_metadata():
    scan = trivy.parse_image(json.loads(load("trivy_image.json")), REF, b"{}", datetime.now(UTC))
    assert scan.ref.digest == "sha256:abc123"
    assert scan.vulns[0].fixed == "3.1.5" and scan.packages[0].kind == "alpine"
    assert scan.packages[0].purl.startswith("pkg:apk")


def test_parse_signer():
    assert cosign.parse_signer(load("cosign_verify.json"))[1].startswith("https://token.actions")
    assert cosign.parse_signer("nonsense") == ("", "")


def test_db_age(tmp_path):
    assert trivy.db_age(tmp_path) is None
    (tmp_path / "db").mkdir()
    (tmp_path / "db" / "metadata.json").write_text(
        '{"DownloadedAt":"2026-12-15T10:00:00.123456789Z"}'
    )
    assert trivy.db_age(tmp_path) == datetime(2026, 12, 15, 10, 0, 0, 123456, tzinfo=UTC)


def test_scan_image_keeps_login_off_the_command_line(monkeypatch, tmp_path):
    seen = {}

    async def fake(argv, env, timeout, secrets=()):
        seen.update(argv=argv, env=env)
        if "convert" in argv:
            Path(argv[argv.index("--output") + 1]).write_text("{}")
        else:
            Path(argv[argv.index("--output") + 1]).write_text(load("trivy_image.json"))
        return 0, "", ""

    monkeypatch.setattr(trivy, "run", fake)
    monkeypatch.setenv("OMNIKRUX_SECRET_KEY", "app-secret")
    scan = asyncio.run(trivy.scan_image(REF, tmp_path, ("u", "tok-123")))
    assert scan.sbom == b"{}"
    assert "tok-123" not in " ".join(seen["argv"])


def test_scan_image_env_and_errors(monkeypatch, tmp_path):
    calls = []

    async def fake(argv, env, timeout, secrets=()):
        calls.append((argv, env))
        return 1, "", "denied for ***"

    monkeypatch.setattr(trivy, "run", fake)
    monkeypatch.setenv("OMNIKRUX_SECRET_KEY", "app-secret")
    with pytest.raises(ToolError) as e:
        asyncio.run(trivy.scan_image(REF, tmp_path, ("u", "tok-123")))
    argv, env = calls[0]
    assert "tok-123" not in " ".join(argv) and "--skip-db-update" in argv
    assert env["TRIVY_PASSWORD"] == "tok-123" and "OMNIKRUX_SECRET_KEY" not in env
    assert "tok-123" not in e.value.message


def test_run_missing_binary_and_scrub():
    from omnikrux.secops.tools import run, scrub

    with pytest.raises(ToolError) as e:
        asyncio.run(run(["no-such-binary-xyz"], {}, 5))
    assert e.value.code == "missing"
    assert "tok" not in scrub("login tok failed", ["tok"])


def _fake_cosign(script):
    calls = []

    async def fake(argv, env, timeout, secrets=()):
        calls.append(argv)
        return script(argv, env)

    return fake, calls


def test_verify_keyless_with_provenance(monkeypatch):
    def script(argv, env):
        return 0, load("cosign_verify.json"), ""

    fake, _ = _fake_cosign(script)
    monkeypatch.setattr(cosign, "run", fake)
    sig = asyncio.run(
        cosign.verify(
            REF,
            [],
            [("https://token.actions.githubusercontent.com", "^https://github.com/acme/")],
            None,
        )
    )
    assert (sig.state, sig.provenance) == ("ours_keyless", True)
    assert sig.signer.endswith("release.yml@refs/heads/main")


def test_verify_states(monkeypatch):
    ident = [("https://i", "^x")]
    # signed by someone else: only the wildcard verify works
    fake, _ = _fake_cosign(
        lambda a, e: (
            (0, load("cosign_verify.json"), "")
            if "--certificate-identity-regexp=.*" in a
            else (1, "", "no matching signatures")
        )
    )
    monkeypatch.setattr(cosign, "run", fake)
    assert asyncio.run(cosign.verify(REF, [], ident, None)).state == "other"
    # nothing at all
    fake, _ = _fake_cosign(lambda a, e: (1, "", "no signatures found"))
    monkeypatch.setattr(cosign, "run", fake)
    assert asyncio.run(cosign.verify(REF, [], ident, None)).state == "unsigned"
    # registry says no: not checked, with a reason
    fake, _ = _fake_cosign(lambda a, e: (1, "", "UNAUTHORIZED: authentication required"))
    monkeypatch.setattr(cosign, "run", fake)
    sig = asyncio.run(cosign.verify(REF, [], ident, ("u", "p")))
    assert sig.state == "not_checked" and sig.note


def test_verify_login_file_is_private_and_removed(monkeypatch):
    seen = {}

    def script(argv, env):
        d = Path(env["DOCKER_CONFIG"])
        seen["mode"] = (d / "config.json").stat().st_mode & 0o077
        seen["dir"] = d
        assert "tok" not in " ".join(argv)
        return 1, "", "no signatures found"

    fake, _ = _fake_cosign(script)
    monkeypatch.setattr(cosign, "run", fake)
    asyncio.run(cosign.verify(REF, [], [("https://i", "^x")], ("u", "tok")))
    assert seen["mode"] == 0 or os.name == "nt"
    assert not seen["dir"].exists()


def _bundle_line(uri: str) -> str:
    import base64
    from datetime import timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "t")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + timedelta(minutes=10))
        .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri)]), False)
        .sign(key, hashes.SHA256())
    )
    der = base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode()
    return json.dumps({"verificationMaterial": {"certificate": {"rawBytes": der}}})


URI = "https://github.com/acme/api/.github/workflows/release.yml@refs/tags/v1"


def test_a_nul_in_a_signature_address_is_dropped():
    assert cosign.bundle_uris(_bundle_line("https://x/a\x00b")) == []


def test_bundle_identity():
    assert cosign.bundle_uris("junk\n" + _bundle_line(URI)) == [URI]
    assert cosign.bundle_uris("") == []
    assert cosign.bundle_uris(_bundle_line("https://x/" + "a" * 2001)) == []  # too long to keep


def test_the_accepted_pattern_runs_in_a_child_that_a_slow_pattern_cannot_hold(monkeypatch):
    async def download(*_):
        return 0, _bundle_line(URI), ""

    assert asyncio.run(cosign._identity(download, "^https://github.com/acme/")) == URI
    assert asyncio.run(cosign._identity(download, "^https://gitlab.com/")) == ""
    monkeypatch.setattr(cosign, "MATCH_SECONDS", 1)

    async def slow(*_):
        return 0, _bundle_line("https://" + "a" * 40 + "!"), ""

    assert asyncio.run(cosign._identity(slow, "https://(a+)+$")) == ""  # stopped after the limit


def test_target_follows_double_dash_and_bad_names_are_refused(monkeypatch):
    fake, calls = _fake_cosign(lambda a, e: (1, "", "no signatures found"))
    monkeypatch.setattr(cosign, "run", fake)
    asyncio.run(cosign.verify(REF, [], [("https://i", "^x")], None))
    assert all(a[-2:] == ["--", "ghcr.io/acme/api:1.0"] for a in calls)
    bad = ImageRef("--output=/tmp/x", "acme/api", "1", None)
    assert asyncio.run(cosign.verify(bad, [], [], None)).state == "not_checked"
    with pytest.raises(ToolError):
        asyncio.run(trivy.scan_image(ImageRef("ghcr.io", "-x", "1", None), Path("."), None))


def test_odd_cosign_error_is_not_unsigned(monkeypatch):
    fake, _ = _fake_cosign(lambda a, e: (1, "", "mkdir /root/.sigstore: read-only file system"))
    monkeypatch.setattr(cosign, "run", fake)
    assert asyncio.run(cosign.verify(REF, [], [("https://i", "^x")], None)).state == "not_checked"


def test_provenance_registry_failure_is_none(monkeypatch):
    def script(a, e):
        if "verify-attestation" in a:
            return 1, "", "TOOMANYREQUESTS"
        return 0, load("cosign_verify.json"), ""

    fake, _ = _fake_cosign(script)
    monkeypatch.setattr(cosign, "run", fake)
    assert (
        asyncio.run(
            cosign.verify(REF, [], [("https://i", "^https://github.com/")], None)
        ).provenance
        is None
    )


def test_cancel_kills_the_child():
    from omnikrux.secops.tools import run

    async def go():
        t = asyncio.create_task(run(["sleep", "30"], {"PATH": os.environ.get("PATH", "")}, 60))
        await asyncio.sleep(0.3)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t

    if os.name != "nt":
        asyncio.run(go())


# Kyverno


NAMES = [
    "disallow-default-namespace",
    "disallow-host-namespaces",
    "disallow-host-path",
    "disallow-latest-tag",
    "disallow-privileged-containers",
    "require-image-digest",
    "require-requests-limits",
    "require-run-as-nonroot",
]


@pytest.mark.parametrize(
    ("folder", "kind", "action"),
    [
        (kyverno.POLICIES, "ValidatingPolicy", lambda d: d["spec"]["validationActions"]),
        (
            kyverno.LEGACY_POLICIES,
            "ClusterPolicy",
            lambda d: [d["spec"]["validationFailureAction"]],
        ),
    ],
)
def test_kyverno_policies_are_complete(folder, kind, action):
    import yaml

    files = sorted(folder.glob("*.yaml"))
    assert [f.stem for f in files] == NAMES
    for f in files:
        doc = yaml.safe_load(f.read_text())
        notes = doc["metadata"]["annotations"]
        assert doc["metadata"]["name"] == f.stem and doc["kind"] == kind
        assert notes["policies.kyverno.io/title"] and notes["policies.kyverno.io/description"]
        assert "Audit" in action(doc)
    assert "Apache License" in (kyverno.POLICIES.parent / "LICENSE").read_text()
    assert (kyverno.POLICIES.parent / "NOTICE").exists()


def test_kyverno_parse_maps_file_and_line(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "a.yaml").write_text((S / "kyverno_resources.yaml").read_text())
    got = kyverno.parse_report(json.loads(load("kyverno_report.json")), kyverno.origins(tmp_path))
    bad = {(r.policy, r.name): r for r in got if r.result == "fail"}
    priv = bad["disallow-privileged-containers", "web"]
    assert (priv.resource_kind, priv.namespace, priv.file, priv.line) == (
        "Deployment",
        "default",
        "sub/a.yaml",
        1,
    )
    assert "Privileged mode" in priv.message
    assert not any(n == "ok" for _, n in bad)
    ok = [r for r in got if r.name == "ok"]
    assert ok and {r.line for r in ok} == {14}


def test_kyverno_legacy_report_skips_warnings(monkeypatch, tmp_path):
    (tmp_path / "a.yaml").write_text((S / "kyverno_resources.yaml").read_text())

    async def fake(argv, env, timeout, secrets=()):
        return 1, load("kyverno_legacy_report.txt"), ""

    monkeypatch.setattr(kyverno, "run", fake)
    got = asyncio.run(kyverno.dry_run(kyverno.LEGACY_POLICIES, tmp_path))
    bad = {r.policy for r in got if r.result == "fail"}
    assert bad == set(NAMES) - {"disallow-host-namespaces", "disallow-host-path"}
    assert {r.source for r in got} == {"kyverno"}
    assert {
        r.source for r in kyverno.parse_report(json.loads(load("kyverno_report.json")), {})
    } == {"KyvernoValidatingPolicy"}


def test_kyverno_dry_run_reads_every_file_and_tolerates_exit_one(monkeypatch, tmp_path):
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "a.yaml").write_text("kind: Pod\nmetadata: {name: p}\n")
    (tmp_path / "b.yml").write_text("kind: Pod\nmetadata: {name: q}\n")
    seen = {}

    async def fake(argv, env, timeout, secrets=()):
        seen["argv"] = argv
        return 1, load("kyverno_report.json"), ""

    monkeypatch.setattr(kyverno, "run", fake)
    got = asyncio.run(kyverno.dry_run(kyverno.POLICIES, tmp_path))
    assert any(r.result == "fail" for r in got)
    assert seen["argv"].count("--resource") == 2 and "--cluster" not in seen["argv"]


def test_kyverno_dry_run_errors(monkeypatch, tmp_path):
    (tmp_path / "a.yaml").write_text("kind: Pod\nmetadata: {name: p}\n")
    results = iter([(1, "", "bad policy"), (0, "", ""), (0, "nonsense", "")])

    async def fake(argv, env, timeout, secrets=()):
        return next(results)

    monkeypatch.setattr(kyverno, "run", fake)
    with pytest.raises(ToolError) as e:
        asyncio.run(kyverno.dry_run(kyverno.POLICIES, tmp_path))
    assert e.value.code == "failed" and "bad policy" in e.value.message
    assert asyncio.run(kyverno.dry_run(kyverno.POLICIES, tmp_path)) == []
    with pytest.raises(ToolError) as e:
        asyncio.run(kyverno.dry_run(kyverno.POLICIES, tmp_path))
    assert e.value.code == "bad_output"
    assert asyncio.run(kyverno.dry_run(kyverno.POLICIES, tmp_path / "none")) == []


def test_kyverno_files_skip_symlinks_and_broken_yaml(tmp_path):
    out = tmp_path / "secret.yaml"
    out.write_text("kind: Secret\nmetadata: {name: x}\n")
    d = tmp_path / "in"
    d.mkdir()
    (d / "ok.yaml").write_text("kind: Pod\nmetadata: {name: p}\n")
    (d / "tpl.yaml").write_text("name: {{ .Values.x }}\n")
    try:
        (d / "link.yaml").symlink_to(out)
    except OSError:
        pass  # no symlinks here (Windows without rights)
    assert [f.name for f in kyverno._files(d)] == ["ok.yaml"]


def test_kyverno_refuses_too_many_files(monkeypatch, tmp_path):
    monkeypatch.setattr(kyverno, "MAX_FILES", 1)
    for n in "ab":
        (tmp_path / f"{n}.yaml").write_text("kind: Pod\nmetadata: {name: p}\n")
    with pytest.raises(ToolError):
        asyncio.run(kyverno.dry_run(kyverno.POLICIES, tmp_path))
