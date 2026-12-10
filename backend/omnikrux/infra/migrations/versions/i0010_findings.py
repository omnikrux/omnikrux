"""The grade: one row per rule that fired on a resource, and each account's last grade run.

Revision ID: i0010
Revises: i0009
"""

from alembic import op

revision = "i0010"
down_revision = "i0009"
branch_labels = None
depends_on = None

_SCHEMA = [
    """CREATE TABLE infra_findings (
    id VARCHAR NOT NULL,
    account_id VARCHAR NOT NULL,
    resource_id VARCHAR NOT NULL,
    rule VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    found_at DATETIME NOT NULL,
    seen_at DATETIME NOT NULL,
    resolved_at DATETIME,
    dismissed_by VARCHAR,
    dismissed_at DATETIME,
    reason TEXT,
    PRIMARY KEY (id),
    CONSTRAINT uq_infra_findings_rule UNIQUE (resource_id, rule)
)""",
    "CREATE INDEX ix_infra_findings_account ON infra_findings (account_id, status)",
    """CREATE TABLE infra_grades (
    account_id VARCHAR NOT NULL,
    graded_at DATETIME NOT NULL,
    checks JSON NOT NULL,
    skipped JSON NOT NULL,
    gaps JSON NOT NULL,
    PRIMARY KEY (account_id)
)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in ("infra_grades", "infra_findings"):
        op.execute(f"DROP TABLE {table}")
