"""Compliance baseline: scans, tasks and the risk register.

Revision ID: g0001
Revises:
"""

from alembic import op

revision = "g0001"
down_revision = None
branch_labels = None
depends_on = None

_SCHEMA = [
    """CREATE TABLE compliance_scans (
    id VARCHAR NOT NULL,
    started_at DATETIME NOT NULL,
    finished_at DATETIME NOT NULL,
    started_by VARCHAR NOT NULL,
    facts JSON NOT NULL,
    results JSON NOT NULL,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE compliance_tasks (
    id VARCHAR NOT NULL,
    check_id VARCHAR NOT NULL,
    target VARCHAR,
    title VARCHAR NOT NULL,
    owner VARCHAR,
    due DATE,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    done_at DATETIME,
    done_by VARCHAR,
    note TEXT,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE compliance_risks (
    id VARCHAR NOT NULL,
    check_id VARCHAR NOT NULL,
    target VARCHAR,
    title VARCHAR NOT NULL,
    reason TEXT NOT NULL,
    owner VARCHAR NOT NULL,
    expires DATE NOT NULL,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    ended_at DATETIME,
    ended_by VARCHAR,
    PRIMARY KEY (id)
)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in ("compliance_risks", "compliance_tasks", "compliance_scans"):
        op.execute(f"DROP TABLE {table}")
