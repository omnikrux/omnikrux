"""Trivy runs and parsers. Scans never update the databases: `refresh_db` is its own step."""

import json
import re
import tempfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from omnikrux.secops.imagefacts import CodeHit, ImageRef, ImageScan, Package, Vuln
from omnikrux.secops.rules.base import Severity, mask
from omnikrux.secops.tools import ToolError, child_env, run

TRIVY = "trivy"
_SEV: dict[str, Severity] = {
    "CRITICAL": "critical",
    "HIGH": "high",
    "MEDIUM": "medium",
    "LOW": "low",
}
_COMMON = (
    "--quiet",
    "--no-progress",
    "--skip-db-update",
    "--skip-java-db-update",
    "--skip-check-update",
)


def _sev(s: str | None) -> Severity:
    return _SEV.get((s or "").upper(), "low")  # UNKNOWN counts as low


def _time(text: str) -> datetime:
    # Go writes nanoseconds, Python reads six digits.
    t = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", text))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def db_age(cache: Path) -> datetime | None:
    """When the vulnerability database was last downloaded here, None when there is none."""
    meta = cache / "db" / "metadata.json"
    try:
        return _time(json.loads(meta.read_text())["DownloadedAt"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        return datetime.fromtimestamp(meta.stat().st_mtime, UTC)
    except OSError:
        return None


async def refresh_db(cache: Path) -> datetime:
    """Vulnerability and Java databases, then the misconfiguration checks bundle."""
    cache.mkdir(parents=True, exist_ok=True)
    c = ["--cache-dir", str(cache), "--quiet", "--no-progress"]
    with tempfile.TemporaryDirectory(dir=cache) as empty:
        for argv in (
            ["image", "--download-db-only", *c],
            ["image", "--download-java-db-only", *c],
            # A scan of an empty folder is what makes Trivy fetch the checks bundle.
            ["fs", "--scanners", "misconfig", *c, empty],
        ):
            code, _, err = await run([TRIVY, *argv], child_env(), 900)
            if code:
                raise ToolError("failed", f"Trivy could not download its databases: {err}")
    at = db_age(cache)
    if at is None:
        raise ToolError("bad_output", "Trivy finished but left no database")
    return at


def _packages(results: list[dict]) -> tuple[Package, ...]:
    return tuple(
        Package(
            p.get("Name", ""),
            p.get("Version", ""),
            (p.get("Identifier") or {}).get("PURL", ""),
            r.get("Type", ""),
        )
        for r in results
        for p in r.get("Packages") or []
        if p.get("Name")
    )


def _vulns(r: dict) -> list[Vuln]:
    return [
        Vuln(
            v["VulnerabilityID"],
            _sev(v.get("Severity")),
            v.get("PkgName", ""),
            v.get("InstalledVersion", ""),
            v.get("FixedVersion") or None,
            v.get("Title") or "",
        )
        for v in r.get("Vulnerabilities") or []
    ]


def parse_fs(data: dict) -> list[CodeHit]:
    hits: list[CodeHit] = []
    for r in data.get("Results") or []:
        path = r.get("Target", "")
        for v in r.get("Vulnerabilities") or []:
            hits.append(
                CodeHit(
                    "dependency",
                    path,
                    None,
                    v["VulnerabilityID"],
                    _sev(v.get("Severity")),
                    v.get("Title") or v["VulnerabilityID"],
                    mask(f"{v.get('PkgName', '')} {v.get('InstalledVersion', '')}"),
                    v.get("PkgName", ""),
                    v.get("InstalledVersion", ""),
                    v.get("FixedVersion") or None,
                )
            )
        for s in r.get("Secrets") or []:
            # Never Trivy's Match or Code lines: they hold the secret.
            title = s.get("Title") or s["RuleID"]
            hits.append(
                CodeHit(
                    "secret",
                    path,
                    s.get("StartLine"),
                    s["RuleID"],
                    _sev(s.get("Severity")),
                    title,
                    mask(f"{title} ({s['RuleID']})"),
                )
            )
        for m in r.get("Misconfigurations") or []:
            hits.append(
                CodeHit(
                    "config",
                    path,
                    (m.get("CauseMetadata") or {}).get("StartLine") or None,
                    m["ID"],
                    _sev(m.get("Severity")),
                    m.get("Title") or m["ID"],
                    mask(m.get("Message") or ""),
                )
            )
    return hits


def parse_image(data: dict, ref: ImageRef, sbom: bytes | None, now: datetime) -> ImageScan:
    results = data.get("Results") or []
    digest = ref.digest
    if not digest:
        for d in (data.get("Metadata") or {}).get("RepoDigests") or []:
            digest = d.rsplit("@", 1)[-1]
            break
    return ImageScan(
        replace(ref, digest=digest),
        tuple(v for r in results for v in _vulns(r)),
        _packages(results),
        sbom,
        now,
    )


async def _json_and_sbom(
    argv: list[str], env: dict[str, str], timeout: float, secrets: tuple[str, ...] = ()
):
    """One scan to JSON with every package listed, then `trivy convert` makes the CycloneDX SBOM from it."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "r.json"
        code, _, err = await run(
            [TRIVY, *argv, "--format", "json", "--list-all-pkgs", "--output", str(out)],
            env,
            timeout,
            secrets,
        )
        if code:
            raise ToolError("failed", f"Trivy scan failed: {err}")
        try:
            data = json.loads(out.read_text())
        except (OSError, ValueError):
            raise ToolError("bad_output", "Trivy gave no readable result") from None
        sbom_path = Path(tmp) / "s.json"
        code, _, err = await run(
            [TRIVY, "convert", "--format", "cyclonedx", "--output", str(sbom_path), str(out)],
            env,
            300,
            secrets,
        )
        sbom = sbom_path.read_bytes() if code == 0 and sbom_path.exists() else None
    return data, sbom


async def scan_fs(folder: Path, cache: Path) -> tuple[list[CodeHit], bytes]:
    argv = [
        "fs",
        *_COMMON,
        "--cache-dir",
        str(cache),
        "--scanners",
        "vuln,secret,misconfig",
        str(folder),
    ]
    data, sbom = await _json_and_sbom(argv, child_env(), 600)
    if sbom is None:
        raise ToolError("bad_output", "Trivy could not write the SBOM")
    return parse_fs(data), sbom


_PARTS = (
    ("registry", r"[A-Za-z0-9][A-Za-z0-9.\-]*(:\d+)?"),
    ("repository", r"[A-Za-z0-9][A-Za-z0-9._/\-]*"),
)


def ref_text(ref: ImageRef) -> str:
    """The image as one argument. Parts that could pass for a flag or hold spaces are refused."""
    for (what, rx), v in zip(_PARTS, (ref.registry, ref.repository), strict=True):
        if not re.fullmatch(rx, v):
            raise ToolError("failed", f"The image {what} is not a valid name")
    if ref.digest:
        if not re.fullmatch(r"sha256:[0-9a-f]{16,}", ref.digest):
            raise ToolError("failed", "The image digest is not valid")
        return f"{ref.registry}/{ref.repository}@{ref.digest}"
    if ref.tag and not re.fullmatch(r"\w[\w.\-]*", ref.tag):
        raise ToolError("failed", "The image tag is not valid")
    return f"{ref.registry}/{ref.repository}:{ref.tag or 'latest'}"


async def scan_image(ref: ImageRef, cache: Path, auth: tuple[str, str] | None) -> ImageScan:
    # The login lives only in the child's environment, never on the command line.
    env = child_env({"TRIVY_USERNAME": auth[0], "TRIVY_PASSWORD": auth[1]} if auth else None)
    argv = [
        "image",
        *_COMMON,
        "--cache-dir",
        str(cache),
        "--image-src",
        "remote",
        "--scanners",
        "vuln",
        ref_text(ref),
    ]
    data, sbom = await _json_and_sbom(argv, env, 900, tuple(auth) if auth else ())
    return parse_image(data, ref, sbom, datetime.now(UTC))
