"""Monitoring baseline: every monitoring_* table.

Revision ID: m0001
Revises:
"""

from alembic import op

revision = "m0001"
down_revision = None
branch_labels = None
depends_on = None

# The tables exactly as the single-image chain left them at 0013 (migrate-from-single copies
# rows between the two, column for column).
_SCHEMA = [
    """CREATE TABLE monitoring_sources (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    type VARCHAR NOT NULL,
    reach VARCHAR NOT NULL,
    url VARCHAR,
    cluster_id VARCHAR,
    namespace VARCHAR,
    service VARCHAR,
    port VARCHAR,
    scheme VARCHAR DEFAULT 'http' NOT NULL,
    path_prefix VARCHAR DEFAULT '' NOT NULL,
    auth_type VARCHAR NOT NULL,
    auth_settings TEXT NOT NULL,
    header_names TEXT NOT NULL,
    ca_pem TEXT,
    secret_encrypted BLOB,
    created_by_project_id VARCHAR,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    checked_at DATETIME,
    check_ok BOOLEAN,
    check_message TEXT,
    version VARCHAR, installed_by_omnikrux BOOLEAN DEFAULT 0 NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_sources_name UNIQUE (name)
)""",
    """CREATE TABLE monitoring_projects (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    cluster_id VARCHAR,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_projects_name UNIQUE (name)
)""",
    """CREATE TABLE monitoring_project_sources (
    project_id VARCHAR NOT NULL,
    source_id VARCHAR NOT NULL,
    filter TEXT NOT NULL,
    filter_origin VARCHAR NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (project_id, source_id)
)""",
    "CREATE INDEX ix_monitoring_project_sources_source_id ON monitoring_project_sources (source_id)",
    """CREATE TABLE monitoring_groups (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_groups_name UNIQUE (name)
)""",
    """CREATE TABLE monitoring_group_members (
    group_id VARCHAR NOT NULL,
    project_id VARCHAR NOT NULL,
    PRIMARY KEY (group_id, project_id)
)""",
    "CREATE INDEX ix_monitoring_group_members_project_id ON monitoring_group_members (project_id)",
    """CREATE TABLE monitoring_dashboards (
    id VARCHAR NOT NULL,
    owner_kind VARCHAR NOT NULL,
    owner_id VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    spec TEXT NOT NULL,
    version INTEGER NOT NULL,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_dashboards_owner_title UNIQUE (owner_kind, owner_id, title)
)""",
    "CREATE INDEX ix_monitoring_dashboards_owner ON monitoring_dashboards (owner_kind, owner_id)",
    """CREATE TABLE monitoring_dashboard_versions (
    dashboard_id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    spec TEXT NOT NULL,
    title VARCHAR NOT NULL,
    panel_count INTEGER NOT NULL,
    origin VARCHAR NOT NULL,
    restored_from INTEGER,
    copied_from VARCHAR,
    saved_at DATETIME NOT NULL,
    PRIMARY KEY (dashboard_id, version)
)""",
    """CREATE TABLE monitoring_alert_rules (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    scope_kind VARCHAR NOT NULL,
    scope_id VARCHAR NOT NULL,
    source_type VARCHAR NOT NULL,
    source_id VARCHAR,
    expr TEXT NOT NULL,
    cond_of VARCHAR NOT NULL,
    cond_op VARCHAR NOT NULL,
    threshold FLOAT NOT NULL,
    for_seconds INTEGER NOT NULL,
    every_seconds INTEGER NOT NULL,
    severity VARCHAR NOT NULL,
    message TEXT NOT NULL,
    contact_point_ids TEXT NOT NULL,
    engine VARCHAR NOT NULL,
    channel TEXT,
    paused BOOLEAN NOT NULL,
    origin VARCHAR NOT NULL,
    dashboard_id VARCHAR,
    panel_id VARCHAR,
    version INTEGER NOT NULL,
    deleted_at DATETIME,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL, added_query TEXT,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_monitoring_alert_rules_scope ON monitoring_alert_rules (scope_kind, scope_id)",
    "CREATE INDEX ix_monitoring_alert_rules_panel ON monitoring_alert_rules (dashboard_id, panel_id)",
    """CREATE TABLE monitoring_alert_targets (
    id VARCHAR NOT NULL,
    rule_id VARCHAR NOT NULL,
    project_id VARCHAR NOT NULL,
    engine VARCHAR NOT NULL,
    engine_note TEXT,
    source_id VARCHAR,
    eval_expr TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    state VARCHAR NOT NULL,
    state_since DATETIME NOT NULL,
    message TEXT,
    last_eval_at DATETIME,
    next_eval_at DATETIME,
    failures INTEGER DEFAULT '0' NOT NULL,
    tool_kind VARCHAR,
    tool_object TEXT,
    tool_state VARCHAR,
    tool_message TEXT,
    applied_version INTEGER,
    leaving BOOLEAN DEFAULT 0 NOT NULL,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_alert_targets_rule_project UNIQUE (rule_id, project_id)
)""",
    "CREATE INDEX ix_monitoring_alert_targets_rule_id ON monitoring_alert_targets (rule_id)",
    "CREATE INDEX ix_monitoring_alert_targets_project_id ON monitoring_alert_targets (project_id)",
    """CREATE TABLE monitoring_alert_instances (
    target_id VARCHAR NOT NULL,
    fingerprint VARCHAR NOT NULL,
    labels TEXT NOT NULL,
    state VARCHAR NOT NULL,
    active_since DATETIME NOT NULL,
    fired_at DATETIME,
    value FLOAT,
    last_notified_at DATETIME,
    silenced BOOLEAN DEFAULT 0 NOT NULL,
    PRIMARY KEY (target_id, fingerprint)
)""",
    """CREATE TABLE monitoring_alert_history (
    id INTEGER NOT NULL,
    target_id VARCHAR NOT NULL,
    rule_id VARCHAR NOT NULL,
    project_id VARCHAR NOT NULL,
    at DATETIME NOT NULL,
    kind VARCHAR NOT NULL,
    labels TEXT,
    value FLOAT,
    message TEXT,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_monitoring_alert_history_rule_at ON monitoring_alert_history (rule_id, at)",
    "CREATE INDEX ix_monitoring_alert_history_at ON monitoring_alert_history (at)",
    "CREATE INDEX ix_monitoring_alert_history_project_id ON monitoring_alert_history (project_id)",
    """CREATE TABLE monitoring_contact_points (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    type VARCHAR NOT NULL,
    settings TEXT NOT NULL,
    secret_encrypted BLOB,
    last_delivery_at DATETIME,
    last_delivery_ok BOOLEAN,
    last_delivery_message TEXT,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_contact_points_name UNIQUE (name)
)""",
    """CREATE TABLE monitoring_silences (
    id VARCHAR NOT NULL,
    matchers TEXT NOT NULL,
    starts_at DATETIME NOT NULL,
    ends_at DATETIME NOT NULL,
    comment TEXT NOT NULL,
    created_by VARCHAR NOT NULL,
    created_at DATETIME NOT NULL,
    expired_at DATETIME,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE monitoring_alert_deliveries (
    id INTEGER NOT NULL,
    at DATETIME NOT NULL,
    contact_point_id VARCHAR NOT NULL,
    target_id VARCHAR,
    kind VARCHAR NOT NULL,
    ok BOOLEAN NOT NULL,
    message TEXT,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_monitoring_alert_deliveries_at ON monitoring_alert_deliveries (at)",
    """CREATE TABLE monitoring_installs (
    id VARCHAR NOT NULL,
    cluster_id VARCHAR NOT NULL,
    namespace VARCHAR NOT NULL,
    components TEXT NOT NULL,
    settings TEXT NOT NULL,
    charts TEXT NOT NULL,
    state VARCHAR NOT NULL,
    message TEXT,
    job_id VARCHAR,
    project_id VARCHAR,
    prometheus_source_id VARCHAR,
    alertmanager_source_id VARCHAR,
    loki_source_id VARCHAR,
    contacts_digest VARCHAR,
    contacts_applied_at DATETIME,
    contacts_message TEXT,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    installed_at DATETIME,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_installs_cluster UNIQUE (cluster_id)
)""",
    """CREATE TABLE monitoring_grafana (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    reach VARCHAR NOT NULL,
    url VARCHAR,
    cluster_id VARCHAR,
    namespace VARCHAR,
    service VARCHAR,
    port VARCHAR,
    scheme VARCHAR DEFAULT 'http' NOT NULL,
    path_prefix VARCHAR DEFAULT '' NOT NULL,
    auth_type VARCHAR NOT NULL,
    username VARCHAR,
    secret_encrypted BLOB,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_grafana_name UNIQUE (name)
)""",
    """CREATE TABLE monitoring_dashboard_origins (
    dashboard_id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    via VARCHAR NOT NULL,
    label VARCHAR NOT NULL,
    grafana_id VARCHAR,
    grafana_uid VARCHAR,
    grafana_version INTEGER,
    export_id VARCHAR,
    source_title VARCHAR NOT NULL,
    mapping TEXT NOT NULL,
    panels TEXT DEFAULT '{}' NOT NULL,
    digest VARCHAR NOT NULL,
    imported_at DATETIME NOT NULL,
    imported_version INTEGER NOT NULL,
    updated_at DATETIME,
    updated_version INTEGER,
    PRIMARY KEY (dashboard_id)
)""",
    "CREATE INDEX ix_monitoring_dashboard_origins_grafana_id ON monitoring_dashboard_origins (grafana_id)",
    """CREATE TABLE monitoring_dashboard_ready_origins (
    dashboard_id VARCHAR NOT NULL,
    project_id VARCHAR NOT NULL,
    "key" VARCHAR NOT NULL,
    digest VARCHAR NOT NULL,
    panels TEXT NOT NULL,
    copied_at DATETIME NOT NULL,
    updated_at DATETIME,
    PRIMARY KEY (dashboard_id)
)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("monitoring_dashboard_ready_origins")
    op.drop_table("monitoring_dashboard_origins")
    op.drop_table("monitoring_grafana")
    op.drop_table("monitoring_installs")
    op.drop_table("monitoring_alert_deliveries")
    op.drop_table("monitoring_silences")
    op.drop_table("monitoring_contact_points")
    op.drop_table("monitoring_alert_history")
    op.drop_table("monitoring_alert_instances")
    op.drop_table("monitoring_alert_targets")
    op.drop_table("monitoring_alert_rules")
    op.drop_table("monitoring_dashboard_versions")
    op.drop_table("monitoring_dashboards")
    op.drop_table("monitoring_group_members")
    op.drop_table("monitoring_groups")
    op.drop_table("monitoring_project_sources")
    op.drop_table("monitoring_projects")
    op.drop_table("monitoring_sources")
