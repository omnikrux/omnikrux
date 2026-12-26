"""Monitoring tables. Kept identical to the Monitoring chain's migrations
(`tests/test_db.py` compares them)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    false,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


def now() -> datetime:
    return datetime.now(UTC)


def utc(moment: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without their zone; they were written in UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


@asynccontextmanager
async def writing(
    sessionmaker: async_sessionmaker[AsyncSession], session: AsyncSession | None
) -> AsyncIterator[AsyncSession]:
    """The caller's session (it commits once, at the end of its operation) or a new one that
    commits when the block ends."""
    if session is not None:
        yield session
        return
    async with sessionmaker.begin() as own:
        yield own


class SourceRecord(Base):
    __tablename__ = "monitoring_sources"
    __table_args__ = (UniqueConstraint("name", name="uq_monitoring_sources_name"),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    type: Mapped[str] = mapped_column(String)
    reach: Mapped[str] = mapped_column(String)
    url: Mapped[str | None] = mapped_column(String)
    cluster_id: Mapped[str | None] = mapped_column(String)
    namespace: Mapped[str | None] = mapped_column(String)
    service: Mapped[str | None] = mapped_column(String)
    port: Mapped[str | None] = mapped_column(String)
    scheme: Mapped[str] = mapped_column(String, server_default="http")
    path_prefix: Mapped[str] = mapped_column(String, server_default="")
    auth_type: Mapped[str] = mapped_column(String)
    # JSON: username, header_name, client_cert_pem (none of them secret).
    auth_settings: Mapped[str] = mapped_column(Text)
    header_names: Mapped[str] = mapped_column(Text)  # JSON list; the values are secrets
    ca_pem: Mapped[str | None] = mapped_column(Text)
    # SecretBox-encrypted JSON: password, token, api_key, client_key_pem, headers {name: value}.
    secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_by_project_id: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    check_ok: Mapped[bool | None] = mapped_column(Boolean)
    check_message: Mapped[str | None] = mapped_column(Text)
    version: Mapped[str | None] = mapped_column(String)
    # OmniKrux installed this tool itself (M5): only then may contact-point secrets go into it.
    installed_by_omnikrux: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )


class ProjectRecord(Base):
    __tablename__ = "monitoring_projects"
    __table_args__ = (UniqueConstraint("name", name="uq_monitoring_projects_name"),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    cluster_id: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ProjectSourceRecord(Base):
    """A project's link to a source, with the filter that keeps the project's data apart."""

    __tablename__ = "monitoring_project_sources"

    project_id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    filter: Mapped[str] = mapped_column(Text)  # JSON list of {label, op, value}
    filter_origin: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GroupRecord(Base):
    __tablename__ = "monitoring_groups"
    __table_args__ = (UniqueConstraint("name", name="uq_monitoring_groups_name"),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GroupMemberRecord(Base):
    __tablename__ = "monitoring_group_members"

    group_id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(String, primary_key=True, index=True)


class DashboardRow(Base):
    """A dashboard as it is now: its owner (a project or a group), its title (the document's) and
    the document itself, at `version`."""

    __tablename__ = "monitoring_dashboards"
    __table_args__ = (
        UniqueConstraint(
            "owner_kind", "owner_id", "title", name="uq_monitoring_dashboards_owner_title"
        ),
        Index("ix_monitoring_dashboards_owner", "owner_kind", "owner_id"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_kind: Mapped[str] = mapped_column(String)
    owner_id: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    spec: Mapped[str] = mapped_column(Text)  # JSON: the normalised document
    version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DashboardVersionRow(Base):
    """Every version a dashboard has had, the current one included."""

    __tablename__ = "monitoring_dashboard_versions"

    dashboard_id: Mapped[str] = mapped_column(String, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    spec: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String)
    panel_count: Mapped[int] = mapped_column(Integer)
    # created, copied, saved, restored, imported or updated (from its source)
    origin: Mapped[str] = mapped_column(String)
    restored_from: Mapped[int | None] = mapped_column(Integer)
    copied_from: Mapped[str | None] = mapped_column(String)
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AlertRuleRow(Base):
    """An alert rule: a query and a condition, for a project or a group. A panel rule
    (`origin` "panel") belongs to a dashboard panel. A deleted rule keeps its row (`deleted_at`)
    until its last target is removed."""

    __tablename__ = "monitoring_alert_rules"
    __table_args__ = (
        Index("ix_monitoring_alert_rules_scope", "scope_kind", "scope_id"),
        Index("ix_monitoring_alert_rules_panel", "dashboard_id", "panel_id"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    scope_kind: Mapped[str] = mapped_column(String)
    scope_id: Mapped[str] = mapped_column(String)
    source_type: Mapped[str] = mapped_column(String)
    source_id: Mapped[str | None] = mapped_column(String)
    expr: Mapped[str] = mapped_column(Text)
    cond_of: Mapped[str] = mapped_column(String)
    cond_op: Mapped[str] = mapped_column(String)
    threshold: Mapped[float] = mapped_column(Float)
    for_seconds: Mapped[int] = mapped_column(Integer)
    every_seconds: Mapped[int] = mapped_column(Integer)
    severity: Mapped[str] = mapped_column(String)
    message: Mapped[str] = mapped_column(Text)
    contact_point_ids: Mapped[str] = mapped_column(Text)  # JSON list
    engine: Mapped[str] = mapped_column(String)
    channel: Mapped[str | None] = mapped_column(Text)  # JSON {receiver, labels}
    paused: Mapped[bool] = mapped_column(Boolean)
    origin: Mapped[str] = mapped_column(String)  # page or panel
    dashboard_id: Mapped[str | None] = mapped_column(String)
    panel_id: Mapped[str | None] = mapped_column(String)
    # JSON {ref, source, expr}: the query attaching added to the panel (taken off with the rule).
    added_query: Mapped[str | None] = mapped_column(Text)
    instructions_url: Mapped[str | None] = mapped_column(String)  # M24
    version: Mapped[int] = mapped_column(Integer)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AlertTargetRow(Base):
    """Where a rule runs for one project: checked by OmniKrux, or applied in a tool."""

    __tablename__ = "monitoring_alert_targets"
    __table_args__ = (
        UniqueConstraint("rule_id", "project_id", name="uq_monitoring_alert_targets_rule_project"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    rule_id: Mapped[str] = mapped_column(String, index=True)
    project_id: Mapped[str] = mapped_column(String, index=True)
    engine: Mapped[str] = mapped_column(String)
    engine_note: Mapped[str | None] = mapped_column(Text)
    source_id: Mapped[str | None] = mapped_column(String)
    eval_expr: Mapped[str] = mapped_column(Text)
    rule_text: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String)
    state_since: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    message: Mapped[str | None] = mapped_column(Text)
    last_eval_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_eval_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failures: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    tool_kind: Mapped[str | None] = mapped_column(String)
    tool_object: Mapped[str | None] = mapped_column(Text)  # JSON ToolObject
    tool_state: Mapped[str | None] = mapped_column(String)
    tool_message: Mapped[str | None] = mapped_column(Text)
    applied_version: Mapped[int | None] = mapped_column(Integer)
    leaving: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AlertInstanceRow(Base):
    """One series of a target that is pending or firing, by its labels' fingerprint."""

    __tablename__ = "monitoring_alert_instances"

    target_id: Mapped[str] = mapped_column(String, primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String, primary_key=True)
    labels: Mapped[str] = mapped_column(Text)  # JSON {name: value}
    state: Mapped[str] = mapped_column(String)
    active_since: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    value: Mapped[float | None] = mapped_column(Float)
    last_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    silenced: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # JSON {contact point id: when it took the firing notice}: told per contact point.
    told_to: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")


class AlertOwedRow(Base):
    """A notice no contact point took yet (a resolve, "can't check", "checking again", a rule
    deleted while firing): sent again until it is taken. One row per target, contact point and
    incident key; a newer notice replaces the older one."""

    __tablename__ = "monitoring_alert_owed"
    __table_args__ = (
        UniqueConstraint(
            "target_id", "contact_point_id", "dedup_key", name="uq_monitoring_alert_owed"
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_id: Mapped[str] = mapped_column(String)
    contact_point_id: Mapped[str] = mapped_column(String)
    dedup_key: Mapped[str] = mapped_column(String)
    notice: Mapped[str] = mapped_column(Text)  # JSON
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class AlertHistoryRow(Base):
    """What happened to a target; kept for 7 days and within bounds (`AlertStore.prune`)."""

    __tablename__ = "monitoring_alert_history"
    __table_args__ = (
        Index("ix_monitoring_alert_history_rule_at", "rule_id", "at"),
        Index("ix_monitoring_alert_history_at", "at"),
        Index("ix_monitoring_alert_history_project_id", "project_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    target_id: Mapped[str] = mapped_column(String)
    rule_id: Mapped[str] = mapped_column(String)
    # The target's project: the entry still names it once the target is gone.
    project_id: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(String)
    labels: Mapped[str | None] = mapped_column(Text)  # JSON {name: value}
    value: Mapped[float | None] = mapped_column(Float)
    message: Mapped[str | None] = mapped_column(Text)


class ContactPointRow(Base):
    """Where notifications go. Secret values are SecretBox-encrypted JSON."""

    __tablename__ = "monitoring_contact_points"
    __table_args__ = (UniqueConstraint("name", name="uq_monitoring_contact_points_name"),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    type: Mapped[str] = mapped_column(String)
    settings: Mapped[str] = mapped_column(Text)  # JSON, nothing secret
    secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    last_delivery_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_delivery_ok: Mapped[bool | None] = mapped_column(Boolean)
    last_delivery_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SilenceRow(Base):
    """An OmniKrux silence: instances whose labels match stay quiet until it ends."""

    __tablename__ = "monitoring_silences"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    matchers: Mapped[str] = mapped_column(Text)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    comment: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeliveryRow(Base):
    """One notification sent (or not) to a contact point; kept for 7 days and within a bound."""

    __tablename__ = "monitoring_alert_deliveries"
    __table_args__ = (Index("ix_monitoring_alert_deliveries_at", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    contact_point_id: Mapped[str] = mapped_column(String)
    target_id: Mapped[str | None] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    ok: Mapped[bool] = mapped_column(Boolean)
    message: Mapped[str | None] = mapped_column(Text)


class InstallRow(Base):
    """What OmniKrux installed into a cluster (one record per cluster); JSON columns hold the
    components, the settings and the chart versions. Nothing secret."""

    __tablename__ = "monitoring_installs"
    __table_args__ = (UniqueConstraint("cluster_id", name="uq_monitoring_installs_cluster"),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    cluster_id: Mapped[str] = mapped_column(String)
    namespace: Mapped[str] = mapped_column(String)
    components: Mapped[str] = mapped_column(Text)  # JSON list
    settings: Mapped[str] = mapped_column(Text)  # JSON
    charts: Mapped[str] = mapped_column(Text)  # JSON {release: version}
    state: Mapped[str] = mapped_column(String)
    message: Mapped[str | None] = mapped_column(Text)
    job_id: Mapped[str | None] = mapped_column(String)
    project_id: Mapped[str | None] = mapped_column(String)
    prometheus_source_id: Mapped[str | None] = mapped_column(String)
    alertmanager_source_id: Mapped[str | None] = mapped_column(String)
    loki_source_id: Mapped[str | None] = mapped_column(String)
    contacts_digest: Mapped[str | None] = mapped_column(String)
    contacts_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    contacts_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    installed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class GrafanaRow(Base):
    """A Grafana OmniKrux reads dashboards from (M6). The password or token is SecretBox-encrypted
    JSON and never leaves the backend."""

    __tablename__ = "monitoring_grafana"
    __table_args__ = (UniqueConstraint("name", name="uq_monitoring_grafana_name"),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    reach: Mapped[str] = mapped_column(String)
    url: Mapped[str | None] = mapped_column(String)
    cluster_id: Mapped[str | None] = mapped_column(String)
    namespace: Mapped[str | None] = mapped_column(String)
    service: Mapped[str | None] = mapped_column(String)
    port: Mapped[str | None] = mapped_column(String)
    scheme: Mapped[str] = mapped_column(String, server_default="http")
    path_prefix: Mapped[str] = mapped_column(String, server_default="")
    auth_type: Mapped[str] = mapped_column(String)  # none, basic or bearer
    username: Mapped[str | None] = mapped_column(String)
    # SecretBox-encrypted JSON: password, token.
    secret_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DashboardOriginRow(Base):
    """Where an imported dashboard came from (an OmniKrux export or a Grafana), with the source
    mapping and the digest of what was imported, so it can be updated from its source. Deleted
    with its dashboard; a removed Grafana connection only clears `grafana_id`."""

    __tablename__ = "monitoring_dashboard_origins"
    __table_args__ = (Index("ix_monitoring_dashboard_origins_grafana_id", "grafana_id"),)

    dashboard_id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # omnikrux or grafana
    via: Mapped[str] = mapped_column(String)  # file, paste or grafana
    label: Mapped[str] = mapped_column(String)
    grafana_id: Mapped[str | None] = mapped_column(String)
    grafana_uid: Mapped[str | None] = mapped_column(String)
    grafana_version: Mapped[int | None] = mapped_column(Integer)
    export_id: Mapped[str | None] = mapped_column(String)
    source_title: Mapped[str] = mapped_column(String)
    mapping: Mapped[str] = mapped_column(Text)  # JSON {ref key: {source_id, leave_out}}
    # JSON {the source's panel identity: panel id}: keeps panel ids stable across updates.
    panels: Mapped[str] = mapped_column(Text, server_default="{}")
    # JSON [[where, what, reason]]: what the import or last update left out, shown on the page.
    skipped: Mapped[str] = mapped_column(Text, server_default="[]")
    digest: Mapped[str] = mapped_column(String)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    imported_version: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_version: Mapped[int | None] = mapped_column(Integer)


async def lock_first(session: AsyncSession) -> None:
    """Take SQLite's write lock now, before the transaction reads anything: a write that matches
    no row still opens the write transaction, so a delete running beside it waits until this one
    commits and what it reads next can't change under it (no link or member to a project or
    source deleted in between)."""
    await session.execute(
        update(ProjectRecord).where(false()).values(updated_at=ProjectRecord.updated_at)
    )


class DashboardReadyOriginRow(Base):
    """The ready-made view a saved copy was made from: its project and key, the digest of the view
    as copied or last updated (`ready_update.view_digest`), and which copy panel each view panel
    became, so the copy can be offered the view's newer version. Deleted with its dashboard."""

    __tablename__ = "monitoring_dashboard_ready_origins"

    dashboard_id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(String)
    key: Mapped[str] = mapped_column(String)  # a ReadyKey
    digest: Mapped[str] = mapped_column(String)
    # JSON {view panel id: copy panel id}; a copy panel the user removed stays named here.
    panels: Mapped[str] = mapped_column(Text)
    copied_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MadeRow(Base):
    """Who made a thing in Monitoring and when. Only things made after this table was added have a
    row: older ones show nothing, never a guess. Rows of deleted things are left (small)."""

    __tablename__ = "monitoring_made"

    kind: Mapped[str] = mapped_column(String, primary_key=True)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    made_by: Mapped[str] = mapped_column(String)
    made_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class IncidentRow(Base):
    """One incident (X196): opened for a firing target or by hand, told to who is on call."""

    __tablename__ = "monitoring_incidents"
    __table_args__ = (
        # The target it holds: one open incident per target, kept after a close while firing
        # until the target was OK once.
        UniqueConstraint("holds", name="uq_monitoring_incidents_holds"),
        Index("ix_monitoring_incidents_closed_at", "closed_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    severity: Mapped[str] = mapped_column(String)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    taken_by: Mapped[str | None] = mapped_column(String)
    taken_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[str | None] = mapped_column(String)
    what: Mapped[str | None] = mapped_column(Text)
    rule_id: Mapped[str | None] = mapped_column(String)
    target_id: Mapped[str | None] = mapped_column(String)
    project_name: Mapped[str | None] = mapped_column(String)
    by_hand: Mapped[bool] = mapped_column(Boolean)
    # Where it happens, a "#..." address inside this OmniKrux (X240)
    link: Mapped[str | None] = mapped_column(String)
    # M25: shown on the public status page, with words written for the public
    on_status_page: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    public_text: Mapped[str | None] = mapped_column(Text)
    holds: Mapped[str | None] = mapped_column(String)
    # What the watch last saw of the target (firing, silenced, ok, cant_check, gone), and since
    seen: Mapped[str | None] = mapped_column(String)
    seen_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Telling: the steps done (3: no more), when the next is due, the step being sent and its
    # tries (stored before the message goes out), and who step 1 told.
    step: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sending: Mapped[int | None] = mapped_column(Integer)
    tries: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    first_id: Mapped[str | None] = mapped_column(String)
    first_name: Mapped[str | None] = mapped_column(String)
    first_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # M28: what failed, as JSON frozen when it opened (null for older ones and alert rules)
    proof: Mapped[str | None] = mapped_column(Text)


class IncidentEventRow(Base):
    """One line of an incident's timeline."""

    __tablename__ = "monitoring_incident_events"
    __table_args__ = (Index("ix_monitoring_incident_events_incident_id", "incident_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    incident_id: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(String)
    who: Mapped[str | None] = mapped_column(String)
    text: Mapped[str] = mapped_column(Text)


class IncidentSettingsRow(Base):
    """The one row of incident settings (id 1); none yet means the defaults."""

    __tablename__ = "monitoring_incident_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    open_for: Mapped[str] = mapped_column(String)
    channel_id: Mapped[str | None] = mapped_column(String)
    wait_minutes: Mapped[int] = mapped_column(Integer)
    everybody: Mapped[bool] = mapped_column(Boolean)


class StatusPageRow(Base):
    """The one row (id 1) of the public status page (M25); none means it is not set up."""

    __tablename__ = "monitoring_status_page"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    checks: Mapped[str] = mapped_column(Text)  # JSON: [{"id": ..., "name": the public one}]


class CheckRow(Base):
    """A website check (M22): an address watched on a schedule, with its certificate."""

    __tablename__ = "monitoring_checks"
    __table_args__ = (Index("ix_monitoring_checks_secret_digest", "secret_digest", unique=True),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    url: Mapped[str] = mapped_column(String)
    every_minutes: Mapped[int] = mapped_column(Integer)
    expect_status: Mapped[int | None] = mapped_column(Integer)
    expect_text: Mapped[str | None] = mapped_column(String)
    cert_days: Mapped[int] = mapped_column(Integer, default=14, server_default="14")
    severity: Mapped[str] = mapped_column(String, default="critical", server_default="critical")
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # new, ok, failing or cert_soon
    state: Mapped[str] = mapped_column(String, default="new", server_default="new")
    state_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fails: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[int | None] = mapped_column(Integer)
    last_ms: Mapped[int | None] = mapped_column(Integer)
    last_error: Mapped[str | None] = mapped_column(String)
    cert_ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[str | None] = mapped_column(String)
    # M23: a "job" calls in instead of being called; only the digest of its address is kept
    kind: Mapped[str] = mapped_column(String, default="web", server_default="web")
    secret_digest: Mapped[str | None] = mapped_column(String)
    grace_minutes: Mapped[int | None] = mapped_column(Integer)
    listened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    instructions_url: Mapped[str | None] = mapped_column(String)  # M24
    through_id: Mapped[str | None] = mapped_column(
        String
    )  # M28: the check this one is reached through
    # X231: the certificate's end date kept in Calendar. `owner_id` is who owns it there; `sent`
    # is the day Calendar holds, `next` the day to send (a new one seen twice in a row)
    cert_owner_id: Mapped[str | None] = mapped_column(String)
    cert_date_sent: Mapped[str | None] = mapped_column(String)
    cert_date_next: Mapped[str | None] = mapped_column(String)
    cert_date_tried_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CheckChangeRow(Base):
    """A change of a check's state (only changes are kept, the newest 200 per check)."""

    __tablename__ = "monitoring_check_changes"
    __table_args__ = (Index("ix_monitoring_check_changes_check_id", "check_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    check_id: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String)
    text: Mapped[str] = mapped_column(Text)


class CheckDayRow(Base):
    """Seconds a website check was up, down or down in a quiet window on one UTC day (M29)."""

    __tablename__ = "monitoring_check_days"

    check_id: Mapped[str] = mapped_column(String, primary_key=True)
    day: Mapped[str] = mapped_column(String, primary_key=True)  # 2027-01-31
    up: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    down: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    planned: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ms_sum: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    ms_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class CheckReportRow(Base):
    """The one row (id 1) of the monthly uptime mail; none yet means off."""

    __tablename__ = "monitoring_check_report"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    on: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    contact_point_id: Mapped[str | None] = mapped_column(String)
    last_sent: Mapped[str | None] = mapped_column(String)  # the month reported, 2027-01
    last_error: Mapped[str | None] = mapped_column(String)


class ServerRow(Base):
    """A plain server that runs the small program (M26). Only the digest of its key is kept."""

    __tablename__ = "monitoring_servers"
    __table_args__ = (Index("ix_monitoring_servers_secret_digest", "secret_digest", unique=True),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    secret_digest: Mapped[str] = mapped_column(String)
    facts: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")  # JSON
    latest: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")  # JSON
    last_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # waiting (no report yet), ok or silent
    state: Mapped[str] = mapped_column(String, default="waiting", server_default="waiting")
    state_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    limits: Mapped[str] = mapped_column(Text)  # JSON
    paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    created_by: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ServerSampleRow(Base):
    """One report (step 60) or a 10 minute average (step 600). Percent or bytes per second,
    null when unknown."""

    __tablename__ = "monitoring_server_samples"
    __table_args__ = (
        Index("ix_monitoring_server_samples_server_step_at", "server_id", "step", "at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    server_id: Mapped[str] = mapped_column(String)
    step: Mapped[int] = mapped_column(Integer)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cpu: Mapped[float | None] = mapped_column(Float)
    memory: Mapped[float | None] = mapped_column(Float)
    swap: Mapped[float | None] = mapped_column(Float)
    disk: Mapped[float | None] = mapped_column(Float)
    load1: Mapped[float | None] = mapped_column(Float)
    rx: Mapped[float | None] = mapped_column(Float)
    tx: Mapped[float | None] = mapped_column(Float)
    read: Mapped[float | None] = mapped_column(Float)
    written: Mapped[float | None] = mapped_column(Float)
    temperature: Mapped[float | None] = mapped_column(Float)
