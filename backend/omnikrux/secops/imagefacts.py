"""What the image, registry and code readers return (S3). Plain values, no I/O."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from omnikrux.secops.rules.base import Severity


@dataclass(frozen=True)
class Vuln:
    id: str  # CVE-2024-3094, GHSA-...
    severity: Severity  # Trivy's UNKNOWN counts as low
    package: str
    installed: str
    fixed: str | None  # the version that fixes it, None when there is none yet
    title: str = ""


@dataclass(frozen=True)
class Package:
    name: str
    version: str
    purl: str = ""
    kind: str = ""  # alpine, debian, npm, pypi, gomod, ...


@dataclass(frozen=True)
class ImageRef:
    registry: str  # ghcr.io, docker.io, harbor.acme.dev, acme.azurecr.io
    repository: str  # acme/payments-api
    tag: str | None
    digest: str | None  # sha256:..., None when not known yet
    pushed: datetime | None = None


@dataclass(frozen=True)
class ImageScan:
    ref: ImageRef
    vulns: tuple[Vuln, ...]
    packages: tuple[Package, ...]
    sbom: bytes | None  # CycloneDX JSON
    scanned: datetime | None


@dataclass(frozen=True)
class Signature:
    state: Literal["ours_keyless", "ours_key", "other", "unsigned", "not_checked"]
    signer: str = ""  # certificate identity, or the key's name
    issuer: str = ""
    provenance: bool | None = None  # verified SLSA provenance from an accepted signer
    note: str = ""  # why not checked, in plain words


@dataclass(frozen=True)
class CodeHit:
    kind: Literal["dependency", "secret", "config"]
    path: str
    line: int | None
    check: str  # CVE id, Trivy secret rule id, or misconfiguration id
    severity: Severity
    title: str
    evidence: str  # already masked
    package: str = ""
    installed: str = ""
    fixed: str | None = None
