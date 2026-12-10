"""Drift as decisions: one row per changed field a drift check found, and the kinds of change
checks expect, with a short built-in list of changes autoscalers make.

Revision ID: i0009
Revises: i0008
"""

from alembic import op

revision = "i0009"
down_revision = "i0008"
branch_labels = None
depends_on = None

# what autoscalers change on their own; a plan check reports these on every scale
BUILTIN = [
    ("aws", "aws_autoscaling_group", "desired_capacity"),
    ("aws", "aws_ecs_service", "desired_count"),
    ("azure", "azurerm_kubernetes_cluster", "default_node_pool[0].node_count"),
    ("azure", "azurerm_kubernetes_cluster_node_pool", "node_count"),
]

_SCHEMA = [
    """CREATE TABLE infra_drift (
    id VARCHAR NOT NULL,
    environment_id VARCHAR NOT NULL,
    "key" VARCHAR NOT NULL,
    resource_type VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    field VARCHAR,
    missing BOOLEAN NOT NULL,
    extra BOOLEAN NOT NULL,
    sensitive BOOLEAN NOT NULL,
    code JSON,
    cloud JSON,
    found_at DATETIME NOT NULL,
    seen_at DATETIME NOT NULL,
    suggestion VARCHAR,
    outcome VARCHAR NOT NULL,
    rule_id VARCHAR,
    plan_id VARCHAR,
    source JSON,
    decided_by VARCHAR,
    decided_at DATETIME,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_infra_drift_environment ON infra_drift (environment_id, outcome)",
    """CREATE TABLE infra_expected_rules (
    id VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    resource_type VARCHAR NOT NULL,
    field VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    created_by VARCHAR,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_infra_expected_rules UNIQUE (provider, resource_type, field)
)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)
    for number, (provider, type_, field) in enumerate(BUILTIN, 1):
        op.execute(
            "INSERT INTO infra_expected_rules (id, provider, resource_type, field, source, "
            f"created_at) VALUES ('builtin{number}', '{provider}', '{type_}', '{field}', "
            "'builtin', '2026-12-10 00:00:00.000000')"
        )


def downgrade() -> None:
    for table in ("infra_expected_rules", "infra_drift"):
        op.execute(f"DROP TABLE {table}")
