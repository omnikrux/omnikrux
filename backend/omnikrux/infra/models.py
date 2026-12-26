"""Cloud's own tables: a local copy of what the clouds listed, read by search and the landing.
Kept identical to the migrations in `migrations/versions/`; a later change is a new migration."""

from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


def utc(moment: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without their zone; they were written in UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


class Account(Base):
    """One hub cloud login and how its last syncs went. Only ids and names; no secret."""

    __tablename__ = "infra_accounts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    provider: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    scopes: Mapped[int] = mapped_column(Integer, default=0)
    resources: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    tried_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {code, message, fix}
    notices: Mapped[list] = mapped_column(JSON, default=list)
    problems: Mapped[list] = mapped_column(JSON, default=list)
    regions: Mapped[list] = mapped_column(JSON, default=list)  # [{region, enabled}]
    # a second hub login of the same provider that applies changes; scans never use it
    write_login_id: Mapped[str | None] = mapped_column(String, nullable=True)


class Resource(Base):
    __tablename__ = "infra_resources"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    account_id: Mapped[str] = mapped_column(String)
    provider: Mapped[str] = mapped_column(String)
    native_id: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    type: Mapped[str] = mapped_column(String)
    kind: Mapped[str | None] = mapped_column(String, nullable=True)
    scope: Mapped[str] = mapped_column(String)
    region: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str | None] = mapped_column(String, nullable=True)
    tags: Mapped[dict] = mapped_column(JSON, default=dict)
    ips: Mapped[list] = mapped_column(JSON, default=list)
    facts: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    first_seen: Mapped[datetime] = mapped_column(DateTime)
    last_seen: Mapped[datetime] = mapped_column(DateTime)
    service: Mapped[str | None] = mapped_column(String, nullable=True)  # suggested, from tags
    environment: Mapped[str | None] = mapped_column(String, nullable=True)
    team: Mapped[str | None] = mapped_column(String, nullable=True)
    looks: Mapped[str] = mapped_column(String, default=" ")  # " public_buckets no_owner "
    search_text: Mapped[str] = mapped_column(Text, default="")  # lower case, for LIKE
    tags_text: Mapped[str] = mapped_column(Text, default="")  # "\nkey=value" lines, lower case
    # codable, cloud_made, elsewhere or omnikrux, with a one-line reason
    ownership: Mapped[str] = mapped_column(String, default="codable")
    ownership_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    parent_id: Mapped[str | None] = mapped_column(String, nullable=True)  # our resource id
    environment_id: Mapped[str | None] = mapped_column(String, nullable=True)
    cells: Mapped[dict] = mapped_column(JSON, default=dict)  # the type's typed columns

    __table_args__ = (
        Index("ix_infra_resources_account", "account_id"),
        Index("ix_infra_resources_service", "service", "environment"),
        Index("ix_infra_resources_type", "type"),
    )


class Properties(Base):
    """Everything the scan read about one resource, redacted before it is written."""

    __tablename__ = "infra_properties"
    resource_id: Mapped[str] = mapped_column(String, primary_key=True)
    account_id: Mapped[str] = mapped_column(String)
    doc: Mapped[dict] = mapped_column(JSON)
    read_at: Mapped[datetime] = mapped_column(DateTime)

    __table_args__ = (Index("ix_infra_properties_account", "account_id"),)


class Coverage(Base):
    """What the last scan of one service in one region gave: read, denied (with the action the
    cloud refused), not_enabled or failed (with its message)."""

    __tablename__ = "infra_coverage"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    account_id: Mapped[str] = mapped_column(String)
    service: Mapped[str] = mapped_column(String)
    region: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    count: Mapped[int] = mapped_column(Integer, default=0)
    action: Mapped[str | None] = mapped_column(Text, nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    read_at: Mapped[datetime] = mapped_column(DateTime)

    __table_args__ = (Index("ix_infra_coverage_account", "account_id"),)


class Detail(Base):
    """The rich detail last read live, with its own time."""

    __tablename__ = "infra_details"
    resource_id: Mapped[str] = mapped_column(String, primary_key=True)
    fields: Mapped[list] = mapped_column(JSON, default=list)
    sections: Mapped[list] = mapped_column(JSON, default=list)
    rich: Mapped[bool] = mapped_column(Boolean, default=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime)


class Change(Base):
    """What OmniKrux saw change between two of its own syncs."""

    __tablename__ = "infra_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime)
    change: Mapped[str] = mapped_column(String)  # appeared, disappeared, state
    resource_id: Mapped[str | None] = mapped_column(String, nullable=True)
    account_id: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str | None] = mapped_column(String, nullable=True)
    provider: Mapped[str] = mapped_column(String)
    before: Mapped[str | None] = mapped_column(String, nullable=True)
    after: Mapped[str | None] = mapped_column(String, nullable=True)


class Group(Base):
    """A service and environment suggested from tags. Kept so L3 can adopt one (status)."""

    __tablename__ = "infra_groups"
    service: Mapped[str] = mapped_column(String, primary_key=True)
    environment: Mapped[str] = mapped_column(String, primary_key=True)  # "" when untagged
    status: Mapped[str] = mapped_column(String, default="suggested")
    resources: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class Read(Base):
    """The last answer of one live debug read, shown with its age when the cloud fails.
    Key: "<what>:<resource id>[:<more>]"."""

    __tablename__ = "infra_reads"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    body: Mapped[dict] = mapped_column(JSON)
    fetched_at: Mapped[datetime] = mapped_column(DateTime)


class Price(Base):
    """One list price in USD as read from a cloud's public price list; None when it lists none."""

    __tablename__ = "infra_prices"
    provider: Mapped[str] = mapped_column(String, primary_key=True)
    region: Mapped[str] = mapped_column(String, primary_key=True)
    sku: Mapped[str] = mapped_column(String, primary_key=True)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime)


class Template(Base):
    """A saved starting point: neutral definitions (no secrets) and the fields that become
    parameters when it is used."""

    __tablename__ = "infra_templates"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, unique=True)
    description: Mapped[str] = mapped_column(String, default="")
    provider: Mapped[str] = mapped_column(String)
    source: Mapped[str] = mapped_column(String)  # "service/environment" it was saved from
    definitions: Mapped[list] = mapped_column(JSON, default=list)
    params: Mapped[list] = mapped_column(JSON, default=list)  # [{key, path, label}]
    prefix: Mapped[bool] = mapped_column(Boolean, default=False)  # ask for a name prefix
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Spend(Base):
    """What an account really spent on one day, in total (kind "total", name ""), by service or by
    environment (the tags the landing uses); "Untagged" holds what carries none."""

    __tablename__ = "infra_spend"
    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    day: Mapped[str] = mapped_column(String, primary_key=True)  # ISO date
    kind: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, primary_key=True)
    amount: Mapped[float] = mapped_column(Float)


class SpendSource(Base):
    """How the last read of an account's billing data went; for AWS also where its export is."""

    __tablename__ = "infra_spend_sources"
    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    bucket: Mapped[str | None] = mapped_column(String, nullable=True)  # AWS only
    prefix: Mapped[str | None] = mapped_column(String, nullable=True)
    region: Mapped[str | None] = mapped_column(String, nullable=True)
    currency: Mapped[str | None] = mapped_column(String, nullable=True)
    tried_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {code, message, fix}


class SpendLimit(Base):
    """What an account may spend in a month before OmniKrux says so. It only tells: nothing is
    stopped. `told_step` (0, 80 or 100) is the last notice sent in `told_month`."""

    __tablename__ = "infra_spend_limits"
    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String)
    told_month: Mapped[str | None] = mapped_column(String, nullable=True)  # "2026-12"
    told_step: Mapped[int] = mapped_column(Integer, default=0)
    set_by: Mapped[str | None] = mapped_column(String, nullable=True)
    set_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Environment(Base):
    """A service's environment: its definitions, OpenTofu state (encrypted with the app's key)
    and the definitions as last applied (what drift compares the clouds with)."""

    __tablename__ = "infra_environments"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    service: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    region: Mapped[str | None] = mapped_column(String, nullable=True)
    protected: Mapped[bool] = mapped_column(Boolean, default=False)
    account_ids: Mapped[list] = mapped_column(JSON, default=list)
    definitions: Mapped[list] = mapped_column(JSON, default=list)
    applied: Mapped[list | None] = mapped_column(JSON, nullable=True)
    state: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # encrypted
    lock_file: Mapped[str | None] = mapped_column(Text, nullable=True)  # provider checksums
    adopted_from: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {service, environment}
    # file name to text, written from the cloud by Write the code; Build plans it, not definitions
    code: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_apply_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # the last automatic drift check: {status, checked_at, found_at, counts, history_id,
    # message, failures, noticed}; None until checked, and again after an apply
    drift: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    # where the state lives: None inside OmniKrux, else {kind: s3|azurerm, bucket, key, ...};
    # in a bucket `state` stays OmniKrux's encrypted read copy, refreshed after each run
    place: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    state_key: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # encrypted
    # pushed commits waiting for apply: [{sha, author, message, at, plan_id}]
    incoming: Mapped[list] = mapped_column(JSON, default=list)

    __table_args__ = (UniqueConstraint("service", "name", name="uq_infra_environments_name"),)


class Repo(Base):
    """An account's Git repo: OmniKrux commits each state's code there and pulls pushed changes."""

    __tablename__ = "infra_repos"
    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    url: Mapped[str] = mapped_column(String)
    branch: Mapped[str] = mapped_column(String)
    folder: Mapped[str] = mapped_column(String)
    token: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # encrypted
    connected_at: Mapped[datetime] = mapped_column(DateTime)
    last_pull_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    seen: Mapped[str | None] = mapped_column(String, nullable=True)  # last pulled commit
    last_commit: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {sha, message, at}
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {code, message}


class PlaceMove(Base):
    """Moving one environment's state between OmniKrux and a bucket: its checks, then the move."""

    __tablename__ = "infra_place_moves"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    environment_id: Mapped[str] = mapped_column(String)
    source: Mapped[dict] = mapped_column(JSON)
    target: Mapped[dict] = mapped_column(JSON)
    checks: Mapped[list] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String)  # planned, moving, done, failed
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    actor: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Plan(Base):
    """One `tofu plan` and, once confirmed, its apply. The saved plan file holds secret values,
    so it is kept encrypted, like the state."""

    __tablename__ = "infra_plans"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    environment_id: Mapped[str] = mapped_column(String)
    status: Mapped[str] = mapped_column(String)
    definitions: Mapped[list] = mapped_column(JSON, default=list)  # what was planned
    code: Mapped[dict] = mapped_column(JSON, default=dict)
    changes: Mapped[list] = mapped_column(JSON, default=list)
    destructive: Mapped[bool] = mapped_column(Boolean, default=False)
    adopt: Mapped[bool] = mapped_column(Boolean, default=False)
    # an adopt plan: the imported value of each changed argument, per key, for "keep" (no secrets)
    live: Mapped[dict] = mapped_column(JSON, default=dict)
    planfile: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # encrypted
    output: Mapped[list] = mapped_column(JSON, default=list)
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    audit_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the open apply record
    # what each delete leaves as a final snapshot, read at plan time (`snapshots.finals`)
    finals: Mapped[list] = mapped_column(JSON, default=list)
    apply_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    actor: Mapped[str | None] = mapped_column(String, nullable=True)  # who planned, then applied
    # compliance mode's change request (`approvals`): who asked, until when, the decision
    approval: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)

    __table_args__ = (Index("ix_infra_plans_environment", "environment_id", "created_at"),)


class Secret(Base):
    """A value OmniKrux generated for a sensitive variable (a database password), encrypted."""

    __tablename__ = "infra_secrets"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    environment_id: Mapped[str] = mapped_column(String)
    variable: Mapped[str] = mapped_column(String)
    value: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime)

    __table_args__ = (
        UniqueConstraint("environment_id", "variable", name="uq_infra_secrets_variable"),
    )


class Snapshot(Base):
    """A final snapshot OmniKrux took (or a Cloud SQL final backup Google Cloud keeps), recorded
    when taken and removed by OmniKrux after `remove_after` unless kept. Ids only; no secret."""

    __tablename__ = "infra_snapshots"
    id: Mapped[str] = mapped_column(String, primary_key=True)  # also the value of its cloud tag
    environment_id: Mapped[str] = mapped_column(String)
    account_id: Mapped[str] = mapped_column(String)
    provider: Mapped[str] = mapped_column(String)
    region: Mapped[str | None] = mapped_column(String, nullable=True)
    type: Mapped[str] = mapped_column(String)  # rds, ebs, gcp_disk, azure_disk, cloud_sql
    kind: Mapped[str] = mapped_column(String)  # database or disk
    source: Mapped[str] = mapped_column(String)  # the definition key it was taken from
    name: Mapped[str | None] = mapped_column(String, nullable=True)  # None until found
    native_id: Mapped[str | None] = mapped_column(String, nullable=True)  # how the cloud finds it
    ref: Mapped[dict] = mapped_column(JSON, default=dict)  # what finding it needs, its unique id
    tagged: Mapped[bool] = mapped_column(Boolean, default=False)
    delete_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String)  # waiting removing removed kept failed left
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    taken_at: Mapped[datetime] = mapped_column(DateTime)
    remove_after: Mapped[datetime] = mapped_column(DateTime)
    removed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (Index("ix_infra_snapshots_environment", "environment_id", "taken_at"),)


class Split(Base):
    """The one split proposal (row 1) and the scan it was made from."""

    __tablename__ = "infra_split"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    status: Mapped[str] = mapped_column(String)  # running, ready or failed
    made_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scan_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class SplitState(Base):
    """One proposed state; once accepted it is the environment `environment_id`."""

    __tablename__ = "infra_states"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    account_id: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # service or foundation
    service: Mapped[str | None] = mapped_column(String, nullable=True)  # from tags
    environment: Mapped[str | None] = mapped_column(String, nullable=True)
    reasons: Mapped[list] = mapped_column(JSON, default=list)  # the "why" chips
    environment_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class SplitMember(Base):
    """One resource's place: a state's id, "no_clear_home" or "left_out"."""

    __tablename__ = "infra_state_members"
    resource_id: Mapped[str] = mapped_column(String, primary_key=True)
    account_id: Mapped[str] = mapped_column(String)
    state_id: Mapped[str] = mapped_column(String)
    type: Mapped[str] = mapped_column(String)
    why: Mapped[str] = mapped_column(Text)
    sure: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(
        String, default="not_yet"
    )  # or in_code, exceptions, needs_you
    exception_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    address: Mapped[str | None] = mapped_column(String, nullable=True)  # its block, once in code

    __table_args__ = (Index("ix_infra_state_members_state", "state_id"),)


class CodifyRun(Base):
    """One Write the code run: each state's step, kept so a restart picks it up again."""

    __tablename__ = "infra_codify_runs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    status: Mapped[str] = mapped_column(String)  # running, done, failed or cancelled
    actor: Mapped[str] = mapped_column(String)
    cancel: Mapped[bool] = mapped_column(Boolean, default=False)
    # [{state_id, environment_id, name, step, changes_left, message}]
    states: Mapped[list] = mapped_column(JSON, default=list)
    planned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Question(Base):
    """A guided question about one resource; its open questions keep it out of the code. Never
    holds a secret value: a returned secret is read again from the cloud once answered."""

    __tablename__ = "infra_questions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    state_id: Mapped[str] = mapped_column(String)
    resource_id: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # never_returned returned_secret two_states failed
    path: Mapped[str | None] = mapped_column(String, nullable=True)  # the argument it is about
    label: Mapped[str] = mapped_column(String)
    message: Mapped[str] = mapped_column(Text)
    choices: Mapped[list] = mapped_column(JSON, default=list)  # [{id, label}]
    suggested: Mapped[str] = mapped_column(String)
    answer: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {choice, secret_id, reason}
    created_at: Mapped[datetime] = mapped_column(DateTime)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (Index("ix_infra_questions_resource", "resource_id"),)


class Setting(Base):
    """Cloud's own settings (row 1): how often drift is checked (0 is off), when it last was, and
    whether the activity logs are watched for changes."""

    __tablename__ = "infra_settings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    drift_hours: Mapped[int] = mapped_column(Integer, default=6)
    drift_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    drift_watch: Mapped[bool] = mapped_column(Boolean, default=True)  # read the activity logs


class History(Base):
    """One plan, apply, drift check or drift decision of an environment; the last 100 per environment are kept.
    Its changes are redacted like the plan's, its output has the environment's secrets hidden."""

    __tablename__ = "infra_history"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    environment_id: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # also decision and move, which are not checks
    plan_id: Mapped[str | None] = mapped_column(String, nullable=True)
    actor: Mapped[str] = mapped_column(String)  # "Automatic" for a drift check
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime] = mapped_column(DateTime)
    result: Mapped[str] = mapped_column(String)  # done, failed or cancelled
    added: Mapped[int] = mapped_column(Integer, default=0)
    changed: Mapped[int] = mapped_column(Integer, default=0)
    removed: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    changes: Mapped[list] = mapped_column(JSON, default=list)
    output: Mapped[list] = mapped_column(JSON, default=list)

    __table_args__ = (Index("ix_infra_history_environment", "environment_id", "finished_at"),)


class Drift(Base):
    """One changed field (or a missing or extra resource) a drift check found: a decision to make.
    `code` and `cloud` are null for a sensitive field. `source` caches the activity-log answer."""

    __tablename__ = "infra_drift"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    environment_id: Mapped[str] = mapped_column(String)
    key: Mapped[str] = mapped_column(String)
    resource_type: Mapped[str] = mapped_column(String)
    provider: Mapped[str] = mapped_column(String)
    field: Mapped[str | None] = mapped_column(String, nullable=True)
    missing: Mapped[bool] = mapped_column(Boolean, default=False)
    extra: Mapped[bool] = mapped_column(Boolean, default=False)
    sensitive: Mapped[bool] = mapped_column(Boolean, default=False)
    code: Mapped[object | None] = mapped_column(JSON, nullable=True)
    cloud: Mapped[object | None] = mapped_column(JSON, nullable=True)
    found_at: Mapped[datetime] = mapped_column(DateTime)
    seen_at: Mapped[datetime] = mapped_column(DateTime)
    suggestion: Mapped[str | None] = mapped_column(String, nullable=True)  # accept or put_back
    # pending, accepted, put_back, expected or resolved
    outcome: Mapped[str] = mapped_column(String)
    rule_id: Mapped[str | None] = mapped_column(String, nullable=True)
    plan_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    __table_args__ = (Index("ix_infra_drift_environment", "environment_id", "outcome"),)


class ExpectedRule(Base):
    """A kind of change drift checks expect (autoscaling, tags a cloud adds): never a card."""

    __tablename__ = "infra_expected_rules"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    provider: Mapped[str] = mapped_column(String)
    resource_type: Mapped[str] = mapped_column(String)
    field: Mapped[str] = mapped_column(String)
    source: Mapped[str] = mapped_column(String)  # builtin or user
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)

    __table_args__ = (
        UniqueConstraint("provider", "resource_type", "field", name="uq_infra_expected_rules"),
    )


class Finding(Base):
    """One grade rule that fired on one resource. A dismissed finding counts as passed; one whose
    rule stops firing turns resolved. Kept while the resource is in the scan."""

    __tablename__ = "infra_findings"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    account_id: Mapped[str] = mapped_column(String)
    resource_id: Mapped[str] = mapped_column(String)
    rule: Mapped[str] = mapped_column(String)
    category: Mapped[str] = mapped_column(String)  # security, reliability, cost or tidiness
    severity: Mapped[str] = mapped_column(String)  # high, medium or low
    status: Mapped[str] = mapped_column(String)  # open, dismissed or resolved
    found_at: Mapped[datetime] = mapped_column(DateTime)
    seen_at: Mapped[datetime] = mapped_column(DateTime)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    dismissed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    dismissed_until: Mapped[date | None] = mapped_column(Date, nullable=True)  # last day put aside
    saves_usd: Mapped[float | None] = mapped_column(Float, nullable=True)  # a month, list price

    __table_args__ = (
        UniqueConstraint("resource_id", "rule", name="uq_infra_findings_rule"),
        Index("ix_infra_findings_account", "account_id", "status"),
    )


class Grade(Base):
    """The last grade run of one account: which rules each resource was checked against, which
    could not run on it, and the reads the scan missed (each with the rules that needed it)."""

    __tablename__ = "infra_grades"
    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    graded_at: Mapped[datetime] = mapped_column(DateTime)
    checks: Mapped[dict] = mapped_column(JSON, default=dict)  # resource id: "rule rule"
    skipped: Mapped[dict] = mapped_column(JSON, default=dict)  # resource id: {rule: reason}
    gaps: Mapped[list] = mapped_column(JSON, default=list)  # [{service, reason, rules}]


class AgentPlan(Base):
    """A Wazuh agent install on VMs through the cloud's run command (`agents`), asked by Security.
    The enrollment password is kept encrypted only until the run ends."""

    __tablename__ = "infra_agent_plans"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    # ready, approval, running, done, failed, rejected or expired
    status: Mapped[str] = mapped_column(String)
    actor: Mapped[str] = mapped_column(String)  # who made it, then who applied it
    manager_address: Mapped[str] = mapped_column(String)
    agent_group: Mapped[str] = mapped_column(String)
    secret: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)  # encrypted
    # [{id, name, account_id, provider, native_id, region, os, method, command_masked, status,
    #   message}] and [{id, name, why_not, command}]
    machines: Mapped[list] = mapped_column(JSON, default=list)
    skipped: Mapped[list] = mapped_column(JSON, default=list)
    approval: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # as `Plan.approval`
    audit_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # the open run record
    created_at: Mapped[datetime] = mapped_column(DateTime)
