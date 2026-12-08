"""The split into states: the proposal, its states and which resource sits where.

Revision ID: i0006
Revises: i0005
"""

from alembic import op

revision = "i0006"
down_revision = "i0005"
branch_labels = None
depends_on = None

_SCHEMA = [
    """CREATE TABLE infra_split (
    id INTEGER NOT NULL,
    status VARCHAR NOT NULL,
    made_at DATETIME,
    scan_read_at DATETIME,
    fingerprint VARCHAR,
    error JSON,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE infra_states (
    id VARCHAR NOT NULL,
    account_id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    service VARCHAR,
    environment VARCHAR,
    reasons JSON NOT NULL,
    environment_id VARCHAR,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE infra_state_members (
    resource_id VARCHAR NOT NULL,
    account_id VARCHAR NOT NULL,
    state_id VARCHAR NOT NULL,
    type VARCHAR NOT NULL,
    why TEXT NOT NULL,
    sure BOOLEAN NOT NULL,
    status VARCHAR NOT NULL,
    PRIMARY KEY (resource_id)
)""",
    "CREATE INDEX ix_infra_state_members_state ON infra_state_members (state_id)",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in ("infra_state_members", "infra_states", "infra_split"):
        op.execute(f"DROP TABLE {table}")
