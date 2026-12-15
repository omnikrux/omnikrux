"""Security S6d: where findings and the audit log are sent, and the queue per destination.

Revision ID: s0008
Revises: s0007
"""

from alembic import op

revision = "s0008"
down_revision = "s0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE secops_siem_destinations (
    id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    enabled BOOLEAN NOT NULL,
    send_findings BOOLEAN NOT NULL,
    send_audit BOOLEAN NOT NULL,
    config JSON NOT NULL,
    secret BLOB,
    last_sent_at DATETIME,
    last_error VARCHAR,
    dropped INTEGER NOT NULL,
    fails INTEGER NOT NULL,
    retry_at DATETIME,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute(
        """CREATE TABLE secops_siem_queue (
    id INTEGER NOT NULL,
    destination_id VARCHAR NOT NULL,
    at DATETIME NOT NULL,
    event JSON NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute(
        "CREATE INDEX ix_secops_siem_queue_destination_id ON secops_siem_queue (destination_id)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE secops_siem_queue")
    op.execute("DROP TABLE secops_siem_destinations")
