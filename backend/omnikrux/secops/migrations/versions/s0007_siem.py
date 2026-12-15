"""Security S6c: the linked Wazuh and what the last read saw.

Revision ID: s0007
Revises: s0006
"""

from alembic import op

revision = "s0007"
down_revision = "s0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE secops_siem_link (
    id VARCHAR NOT NULL,
    mode VARCHAR NOT NULL,
    cluster_id VARCHAR,
    manager_url VARCHAR,
    manager_user VARCHAR,
    manager_password BLOB,
    indexer_url VARCHAR,
    indexer_user VARCHAR,
    indexer_password BLOB,
    ca_pem TEXT,
    agent_address VARCHAR,
    enrollment_password BLOB,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute(
        """CREATE TABLE secops_siem_state (
    "key" VARCHAR NOT NULL,
    data JSON NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY ("key")
)"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE secops_siem_state")
    op.execute("DROP TABLE secops_siem_link")
