"""Security S7c: detections, the rule settings and the polling state.

Revision ID: s0009
Revises: s0008
"""

from alembic import op

revision = "s0009"
down_revision = "s0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE secops_detections (
    id VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    source_event_id VARCHAR NOT NULL,
    time DATETIME NOT NULL,
    rule_id VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    actor VARCHAR,
    actor_kind VARCHAR NOT NULL,
    place JSON NOT NULL,
    place_key VARCHAR NOT NULL,
    fields JSON NOT NULL,
    state VARCHAR NOT NULL,
    state_by VARCHAR,
    state_at DATETIME,
    finding_id VARCHAR,
    sent BOOLEAN NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (source, source_event_id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_detections_time ON secops_detections (time)")
    op.execute(
        """CREATE TABLE secops_detection_rules (
    id VARCHAR NOT NULL,
    enabled BOOLEAN NOT NULL,
    settings JSON NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute(
        """CREATE TABLE secops_detection_state (
    "key" VARCHAR NOT NULL,
    data JSON NOT NULL,
    PRIMARY KEY ("key")
)"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE secops_detection_state")
    op.execute("DROP TABLE secops_detection_rules")
    op.execute("DROP TABLE secops_detections")
