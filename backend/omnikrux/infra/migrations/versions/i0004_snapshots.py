"""Cloud final snapshots: what each delete leaves, recorded and removed after 7 days.

Revision ID: i0004
Revises: i0003
"""

from alembic import op

revision = "i0004"
down_revision = "i0003"
branch_labels = None
depends_on = None

_SCHEMA = [
    """CREATE TABLE infra_snapshots (
    id VARCHAR NOT NULL,
    environment_id VARCHAR NOT NULL,
    account_id VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    region VARCHAR,
    type VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    name VARCHAR,
    native_id VARCHAR,
    ref JSON NOT NULL,
    tagged BOOLEAN NOT NULL,
    delete_sent BOOLEAN NOT NULL,
    status VARCHAR NOT NULL,
    reason TEXT,
    taken_at DATETIME NOT NULL,
    remove_after DATETIME NOT NULL,
    removed_at DATETIME,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_infra_snapshots_environment ON infra_snapshots (environment_id, taken_at)",
    # plans made before this have no finals: nothing is recorded for them
    "ALTER TABLE infra_plans ADD COLUMN finals JSON NOT NULL DEFAULT '[]'",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE infra_snapshots")
    op.execute("ALTER TABLE infra_plans DROP COLUMN finals")
