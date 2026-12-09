"""The drift check and the history of plans, applies and drift checks: each environment's last
check, who confirmed a plan, the check interval and one row per run.

Revision ID: i0008
Revises: i0007
"""

from alembic import op

revision = "i0008"
down_revision = "i0007"
branch_labels = None
depends_on = None

_SCHEMA = [
    "ALTER TABLE infra_environments ADD COLUMN drift JSON",
    "ALTER TABLE infra_plans ADD COLUMN actor VARCHAR",
    """CREATE TABLE infra_settings (
    id INTEGER NOT NULL,
    drift_hours INTEGER NOT NULL,
    drift_checked_at DATETIME,
    PRIMARY KEY (id)
)""",
    "INSERT INTO infra_settings (id, drift_hours) VALUES (1, 6)",
    """CREATE TABLE infra_history (
    id VARCHAR NOT NULL,
    environment_id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    plan_id VARCHAR,
    actor VARCHAR NOT NULL,
    started_at DATETIME NOT NULL,
    finished_at DATETIME NOT NULL,
    result VARCHAR NOT NULL,
    added INTEGER NOT NULL,
    changed INTEGER NOT NULL,
    removed INTEGER NOT NULL,
    message TEXT,
    changes JSON NOT NULL,
    output JSON NOT NULL,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_infra_history_environment ON infra_history (environment_id, finished_at)",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in ("infra_history", "infra_settings"):
        op.execute(f"DROP TABLE {table}")
    for table, column in (("infra_plans", "actor"), ("infra_environments", "drift")):
        op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
