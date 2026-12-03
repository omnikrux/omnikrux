"""Per contact point told state, and notices still owed.

Revision ID: m0002
Revises: m0001
"""

from alembic import op

revision = "m0002"
down_revision = "m0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE monitoring_alert_instances ADD COLUMN told_to TEXT DEFAULT '{}' NOT NULL"
    )
    op.execute(
        """CREATE TABLE monitoring_alert_owed (
    id INTEGER NOT NULL,
    target_id VARCHAR NOT NULL,
    contact_point_id VARCHAR NOT NULL,
    dedup_key VARCHAR NOT NULL,
    notice TEXT NOT NULL,
    created_at DATETIME NOT NULL,
    next_at DATETIME NOT NULL,
    attempts INTEGER DEFAULT 0 NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_monitoring_alert_owed UNIQUE (target_id, contact_point_id, dedup_key)
)"""
    )


def downgrade() -> None:
    op.drop_table("monitoring_alert_owed")
    op.drop_column("monitoring_alert_instances", "told_to")
