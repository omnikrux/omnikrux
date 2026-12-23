"""Security's own tables. Kept identical to `migrations/versions/`; a change is a new migration
file."""

import secrets
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


def now() -> datetime:
    return datetime.now(UTC)


def utc(moment: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without their zone; they were written in UTC."""
    return moment if moment is None or moment.tzinfo else moment.replace(tzinfo=UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


class Connection(Base):
    """A code platform account. `token` is encrypted with the app's SecretBox and never leaves
    this app: the API takes it and never gives it back."""

    __tablename__ = "secops_connections"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # github, gitlab, azure
    name: Mapped[str] = mapped_column(String)
    base_url: Mapped[str | None] = mapped_column(String, nullable=True)
    token: Mapped[bytes] = mapped_column(LargeBinary)
    mode: Mapped[str] = mapped_column(String)  # all, chosen
    chosen: Mapped[list] = mapped_column(JSON)  # full names, for mode "chosen"
    excluded: Mapped[list] = mapped_column(JSON)  # full names, for mode "all"
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class Repo(Base):
    """Every repo the connection's token listed, in scope or not, so Chosen can be ticked."""

    __tablename__ = "secops_repos"
    __table_args__ = (UniqueConstraint("connection_id", "platform_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    connection_id: Mapped[str] = mapped_column(String, index=True)
    platform_id: Mapped[str] = mapped_column(String)
    full_name: Mapped[str] = mapped_column(String)
    default_branch: Mapped[str] = mapped_column(String)
    head: Mapped[str] = mapped_column(String)
    public: Mapped[bool] = mapped_column(Boolean)
    archived: Mapped[bool] = mapped_column(Boolean)
    url: Mapped[str] = mapped_column(String)
    listed: Mapped[bool] = mapped_column(Boolean, default=True)  # in the token's last listing
    # not_checked, checked, partly (some wanted files not read), error
    state: Mapped[str] = mapped_column(String, default="not_checked")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    files_read: Mapped[int] = mapped_column(Integer, default=0)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Run history is read up to here; it moves only after a complete read.
    runs_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Finding(Base):
    """One hit of a check, kept across scans by (repo, check, path, evidence) so a line moving
    keeps its history, owner and acceptance."""

    __tablename__ = "secops_findings"
    __table_args__ = (UniqueConstraint("repo_id", "check_id", "path", "evidence"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    repo_id: Mapped[str] = mapped_column(String, index=True)
    check_id: Mapped[str] = mapped_column(String)
    area: Mapped[str] = mapped_column(String)
    system: Mapped[str] = mapped_column(String)
    severity: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    # The target is a kind plus fields: "file" uses repo_id, path and line; later kinds (cluster,
    # resource, image) keep their own fields in `target` and leave path "".
    target_kind: Mapped[str] = mapped_column(String, default="file")
    target: Mapped[dict] = mapped_column(JSON, default=dict)
    path: Mapped[str] = mapped_column(String)
    line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    why: Mapped[str] = mapped_column(Text)
    evidence: Mapped[str] = mapped_column(Text)
    edits: Mapped[list] = mapped_column(JSON)  # [{"path", "old", "new"}]
    steps: Mapped[str] = mapped_column(Text)
    # open, accepted, fixed (the check passes now), gone (file, repo or check no longer there)
    status: Mapped[str] = mapped_column(String)
    first_seen: Mapped[datetime] = mapped_column(DateTime)
    last_seen: Mapped[datetime] = mapped_column(DateTime)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    owner: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_id: Mapped[str | None] = mapped_column(String, nullable=True)  # the person (X158)
    owner_by: Mapped[str | None] = mapped_column(String, nullable=True)  # who gave it
    due: Mapped[date | None] = mapped_column(Date, nullable=True)
    accept_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    accept_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    accepted_by: Mapped[str | None] = mapped_column(String, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # For findings with no file: "Branch protection on main", "Organization acme".
    place: Mapped[str] = mapped_column(String, default="")


class CheckOff(Base):
    """A check turned off for one repo, or for all (`repo_id` None)."""

    __tablename__ = "secops_checks_off"
    __table_args__ = (UniqueConstraint("check_id", "repo_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    check_id: Mapped[str] = mapped_column(String)
    repo_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class Scan(Base):
    """One scan of a connection (or of one repo after its fix PR merged)."""

    __tablename__ = "secops_scans"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    connection_id: Mapped[str] = mapped_column(String, index=True)
    repo_id: Mapped[str | None] = mapped_column(String, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime)
    started_by: Mapped[str] = mapped_column(String)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    state: Mapped[str] = mapped_column(String)  # running, waiting (rate limited), done, failed
    resume_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    repos_total: Mapped[int] = mapped_column(Integer, default=0)
    repos_done: Mapped[int] = mapped_column(Integer, default=0)
    new_findings: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Fix(Base):
    """A fix PR: planned (the exact diff, nothing sent), then opened by an apply."""

    __tablename__ = "secops_fixes"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    finding_id: Mapped[str] = mapped_column(String, index=True)
    repo_id: Mapped[str] = mapped_column(String)
    head: Mapped[str] = mapped_column(String)  # the commit the files were read at
    branch: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    body: Mapped[str] = mapped_column(Text)
    files: Mapped[dict] = mapped_column(JSON)  # path to its full new text
    diff: Mapped[str] = mapped_column(Text)
    can_write: Mapped[bool] = mapped_column(Boolean)
    # planned, opening, open, merged, closed, failed
    status: Mapped[str] = mapped_column(String)
    number: Mapped[str | None] = mapped_column(String, nullable=True)
    url: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)
    opened_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    opened_by: Mapped[str | None] = mapped_column(String, nullable=True)


class RunRow(Base):
    """One finished pipeline run, summarised (no logs). Kept 90 days, one row per platform run."""

    __tablename__ = "secops_runs"
    __table_args__ = (UniqueConstraint("repo_id", "run_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    repo_id: Mapped[str] = mapped_column(String, index=True)
    run_id: Mapped[str] = mapped_column(String)
    pipeline: Mapped[str] = mapped_column(String)
    commit: Mapped[str] = mapped_column(String)
    branch: Mapped[str] = mapped_column(String)
    event: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    created: Mapped[datetime] = mapped_column(DateTime)
    finished: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    jobs: Mapped[list] = mapped_column(JSON)


class Gap(Base):
    """A part a scan could not read: the right the token needs. Replaced on every scan of its
    repo (`repo_id`) or organization (`org`)."""

    __tablename__ = "secops_gaps"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    connection_id: Mapped[str] = mapped_column(String, index=True)
    repo_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    org: Mapped[str | None] = mapped_column(String, nullable=True)
    field: Mapped[str] = mapped_column(String)
    need: Mapped[str] = mapped_column(String)


class RegistryConn(Base):
    """A container registry account (S3). `token` is encrypted like a platform token and never
    leaves this app."""

    __tablename__ = "secops_registries"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # ghcr, dockerhub, harbor, acr
    name: Mapped[str] = mapped_column(String)
    base_url: Mapped[str | None] = mapped_column(String, nullable=True)
    username: Mapped[str | None] = mapped_column(String, nullable=True)
    token: Mapped[bytes] = mapped_column(LargeBinary)
    mode: Mapped[str] = mapped_column(String)  # all, chosen
    chosen: Mapped[list] = mapped_column(JSON)  # repositories, for mode "chosen"
    excluded: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class Image(Base):
    """One image digest (or tag, when no digest is known) of a repository, seen running in a
    cluster and/or listed in a registry. Findings are per `key`, not per row."""

    __tablename__ = "secops_images"
    __table_args__ = (UniqueConstraint("key", "ident"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, index=True)  # registry/repository
    ident: Mapped[str] = mapped_column(String)  # the digest, else "tag:<tag>"
    host: Mapped[str] = mapped_column(String)  # docker.io, ghcr.io, harbor.acme.dev
    repository: Mapped[str] = mapped_column(String)
    tag: Mapped[str | None] = mapped_column(String, nullable=True)
    digest: Mapped[str | None] = mapped_column(String, nullable=True)
    workloads: Mapped[list] = mapped_column(JSON, default=list)  # where it runs
    registry_id: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    pushed: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    db_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # Trivy database used
    signature: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    signed_checked: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    packages_cut: Mapped[bool] = mapped_column(Boolean, default=False)
    seen_at: Mapped[datetime] = mapped_column(DateTime)


class ImageVuln(Base):
    __tablename__ = "secops_image_vulns"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    image_id: Mapped[str] = mapped_column(String, index=True)
    vuln_id: Mapped[str] = mapped_column(String)
    severity: Mapped[str] = mapped_column(String)
    package: Mapped[str] = mapped_column(String)
    installed: Mapped[str] = mapped_column(String)
    fixed: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(Text, default="")


class PackageRow(Base):
    """A package found in an image (`source_kind` image) or a repo (`repo`), for the search."""

    __tablename__ = "secops_packages"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_kind: Mapped[str] = mapped_column(String)
    source_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str] = mapped_column(String)
    name_lower: Mapped[str] = mapped_column(String, index=True)
    version: Mapped[str] = mapped_column(String)
    purl: Mapped[str] = mapped_column(String, default="")
    kind: Mapped[str] = mapped_column(String, default="")


class Sbom(Base):
    """The latest CycloneDX document of an image row or a repo; replaced on each scan."""

    __tablename__ = "secops_sboms"
    __table_args__ = (UniqueConstraint("source_kind", "source_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_kind: Mapped[str] = mapped_column(String)
    source_id: Mapped[str] = mapped_column(String)
    body: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class CodeRef(Base):
    """An image a repo's Dockerfile, manifest or Helm values names: where a newer tag is edited."""

    __tablename__ = "secops_image_refs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    repo_id: Mapped[str] = mapped_column(String, index=True)
    path: Mapped[str] = mapped_column(String)
    key: Mapped[str] = mapped_column(String, index=True)  # registry/repository
    tag: Mapped[str] = mapped_column(String)
    old: Mapped[str] = mapped_column(Text)  # the exact text window an edit replaces
    start: Mapped[int] = mapped_column(Integer)  # where the tag text begins inside `old`
    length: Mapped[int] = mapped_column(Integer)  # how long the tag text is


class Trust(Base):
    """What counts as "ours" besides the defaults: cosign public keys and keyless identities."""

    __tablename__ = "secops_signing"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # key, identity
    name: Mapped[str] = mapped_column(String)
    issuer: Mapped[str] = mapped_column(String, default="")
    identity: Mapped[str] = mapped_column(String, default="")  # regex
    pem: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class ClusterSummary(Base):
    """What the last scan read of one cluster: tools installed, CIS counts per section, when, and
    why a part was not read. One row per cluster, replaced on every scan."""

    __tablename__ = "secops_clusters"
    cluster_id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    environment: Mapped[str] = mapped_column(String, default="")
    read_at: Mapped[datetime] = mapped_column(DateTime)
    installed: Mapped[dict] = mapped_column(JSON, default=dict)
    cis: Mapped[dict] = mapped_column(JSON, default=dict)  # {section: {"pass": n, "fail": n}}
    policies: Mapped[list] = mapped_column(
        JSON, default=list
    )  # Kyverno policies there: name, kind, mode
    notes: Mapped[list] = mapped_column(JSON, default=list)  # plain reasons, as in Not checked
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class KyvernoResult(Base):
    """What one suggested policy would do to one place (a repo's manifests or a cluster's live
    workloads) in the last dry run."""

    __tablename__ = "secops_kyverno_results"
    __table_args__ = (UniqueConstraint("policy", "place"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    policy: Mapped[str] = mapped_column(String)
    place: Mapped[str] = mapped_column(String, index=True)  # "repo:<repo id>" or "cluster:<id>"
    would_fail: Mapped[int] = mapped_column(Integer)
    resources: Mapped[list] = mapped_column(
        JSON
    )  # the first failing ones: kind, namespace, name, file, line
    checked_at: Mapped[datetime] = mapped_column(DateTime)


class KyvernoPr(Base):
    """A Turn on pull request: a Kyverno policy file added to a repo."""

    __tablename__ = "secops_kyverno_prs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    policy: Mapped[str] = mapped_column(String, index=True)
    repo_id: Mapped[str] = mapped_column(String, index=True)
    path: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # ValidatingPolicy or ClusterPolicy
    mode: Mapped[str] = mapped_column(String)  # Enforce or Audit
    number: Mapped[str] = mapped_column(String)
    url: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)  # open, merged, closed
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class RepoObject(Base):
    """A Kubernetes object a repo file declares: what a live object managed by Argo CD or Flux is
    matched to, and where the repo's Kyverno policies are."""

    __tablename__ = "secops_repo_objects"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    repo_id: Mapped[str] = mapped_column(String, index=True)
    path: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    namespace: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    mode: Mapped[str] = mapped_column(String, default="")  # Kyverno policies: Enforce or Audit


class ExploitMeta(Base):
    """When the exploit data was last loaded (one row, id 1) and why a load failed."""

    __tablename__ = "secops_exploit_meta"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    loaded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # both lists loaded
    kev_date: Mapped[str | None] = mapped_column(String, nullable=True)
    epss_date: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class Kev(Base):
    """A CVE on CISA's Known Exploited Vulnerabilities list."""

    __tablename__ = "secops_kev"
    cve: Mapped[str] = mapped_column(String, primary_key=True)


class Epss(Base):
    """FIRST's EPSS: the chance (0 to 1) that a CVE is exploited in the next 30 days."""

    __tablename__ = "secops_epss"
    cve: Mapped[str] = mapped_column(String, primary_key=True)
    score: Mapped[float] = mapped_column(Float)


class ExposureObj(Base):
    """What entry points are made of, as one place last read it: Services, Ingresses and
    workloads of a repo (`repo:<id>`) or a live cluster (`cluster:<id>`), cloud exposure findings
    (`cloud:<account>`). Replaced whenever the place is read completely."""

    __tablename__ = "secops_exposure_objs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    place: Mapped[str] = mapped_column(String, index=True)
    kind: Mapped[str] = mapped_column(String)  # Service, Ingress, Workload, Cloud
    namespace: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    path: Mapped[str] = mapped_column(String)
    line: Mapped[int | None] = mapped_column(Integer, nullable=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    managed: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # live: {repo_id}


class ExposureSource(Base):
    """Whether a cluster or cloud account was read for entry points, and why not."""

    __tablename__ = "secops_exposure_sources"
    place: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    read: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ExposurePublic(Base):
    """An entry point marked public on purpose."""

    __tablename__ = "secops_exposure_public"
    entry_id: Mapped[str] = mapped_column(String, primary_key=True)
    reason: Mapped[str] = mapped_column(Text)
    by: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)


class IdentityPlace(Base):
    """A place identity is read from (S5d): OmniKrux's people or one cloud account. Replaced on
    every read; a place not read keeps its earlier findings and says why."""

    __tablename__ = "secops_identity_places"
    id: Mapped[str] = mapped_column(String, primary_key=True)  # also the repo_id of its findings
    kind: Mapped[str] = mapped_column(String)  # omnikrux, aws, gcp, azure, ...
    name: Mapped[str] = mapped_column(String)
    read: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    not_checked: Mapped[list] = mapped_column(JSON, default=list)


class SiemLink(Base):
    """The one Wazuh Security reads (S6c): linked by hand, or installed through Kubernetes. Every
    login is encrypted with the app's SecretBox and never leaves this app."""

    __tablename__ = "secops_siem_link"
    id: Mapped[str] = mapped_column(String, primary_key=True)  # always "wazuh"
    mode: Mapped[str] = mapped_column(String)  # linked, found, installing, installed
    cluster_id: Mapped[str | None] = mapped_column(
        String, nullable=True
    )  # found, installing, installed
    place: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # found: namespace and Services
    manager_url: Mapped[str | None] = mapped_column(String, nullable=True)
    manager_user: Mapped[str | None] = mapped_column(String, nullable=True)
    manager_password: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    indexer_url: Mapped[str | None] = mapped_column(String, nullable=True)
    indexer_user: Mapped[str | None] = mapped_column(String, nullable=True)
    indexer_password: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    ca_pem: Mapped[str | None] = mapped_column(Text, nullable=True)
    agent_address: Mapped[str | None] = mapped_column(String, nullable=True)
    enrollment_password: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class SiemState(Base):
    """What the last good SIEM read saw (key "read"), when each machine was first seen without
    an agent (key "seen") and when each log source last reported (key "sources")."""

    __tablename__ = "secops_siem_state"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class SiemDestination(Base):
    """Somewhere Security sends its findings and OmniKrux's audit log (S6d). The secret fields
    (token, API key, client secret, client key) are one encrypted JSON, write only."""

    __tablename__ = "secops_siem_destinations"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # wazuh, splunk, elastic, sentinel, syslog
    name: Mapped[str] = mapped_column(String)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    send_findings: Mapped[bool] = mapped_column(Boolean, default=True)
    send_audit: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    secret: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    dropped: Mapped[int] = mapped_column(Integer, default=0)
    fails: Mapped[int] = mapped_column(Integer, default=0)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class SiemQueued(Base):
    """One event waiting for one destination."""

    __tablename__ = "secops_siem_queue"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    destination_id: Mapped[str] = mapped_column(String, index=True)
    at: Mapped[datetime] = mapped_column(DateTime)
    event: Mapped[dict] = mapped_column(JSON)


class Detection(Base):
    """One match of a rule over an audit or alert event (S7c), unique per source event."""

    __tablename__ = "secops_detections"
    __table_args__ = (UniqueConstraint("source", "source_event_id"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    source: Mapped[str] = mapped_column(String)  # omnikrux, cloud, events, falco, k8saudit
    source_event_id: Mapped[str] = mapped_column(String)
    time: Mapped[datetime] = mapped_column(DateTime, index=True)
    rule_id: Mapped[str] = mapped_column(String)
    severity: Mapped[str] = mapped_column(String)
    actor: Mapped[str | None] = mapped_column(String, nullable=True)
    actor_kind: Mapped[str] = mapped_column(String)  # user, service, root, role, unknown
    place: Mapped[dict] = mapped_column(JSON)
    place_key: Mapped[str] = mapped_column(String)
    fields: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String, default="new")  # new, looked, dismissed
    state_by: Mapped[str | None] = mapped_column(String, nullable=True)
    state_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finding_id: Mapped[str | None] = mapped_column(String, nullable=True)
    sent: Mapped[bool] = mapped_column(Boolean, default=False)  # offered to the SIEM sending
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class DetectionRule(Base):
    """An Admin's choice for one rule; a rule with no row is on with its default settings."""

    __tablename__ = "secops_detection_rules"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)


class DetectionState(Base):
    """Cursors, each source's last read and error, and the notice times."""

    __tablename__ = "secops_detection_state"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    data: Mapped[dict] = mapped_column(JSON, default=dict)
