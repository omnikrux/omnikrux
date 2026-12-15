import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from omnikrux.secops.imagefacts import ImageRef
from omnikrux.secops.tools import ToolError, cosign, trivy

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
            (0, load("cosign_verify.json"), "") if ".*" in a else (1, "", "no matching signatures")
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
    assert not seen["dir"].exists()


def test_bundle_identity():
    import base64
    from datetime import timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "t")])
    now = datetime.now(UTC)
    uri = "https://github.com/acme/api/.github/workflows/release.yml@refs/tags/v1"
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
    line = json.dumps({"verificationMaterial": {"certificate": {"rawBytes": der}}})
    assert cosign.parse_bundle_identity("junk\n" + line) == uri
    assert cosign.parse_bundle_identity("") == ""
