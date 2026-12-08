"""Cloud discovery: who owns each resource, its typed cells, its redacted properties, and what
each service and region read gave (coverage).

Revision ID: i0005
Revises: i0004
"""

from alembic import op

revision = "i0005"
down_revision = "i0004"
branch_labels = None
depends_on = None

_SCHEMA = [
    "ALTER TABLE infra_resources ADD COLUMN ownership VARCHAR NOT NULL DEFAULT 'codable'",
    "ALTER TABLE infra_resources ADD COLUMN ownership_reason TEXT",
    "ALTER TABLE infra_resources ADD COLUMN parent_id VARCHAR",
    "ALTER TABLE infra_resources ADD COLUMN environment_id VARCHAR",
    "ALTER TABLE infra_resources ADD COLUMN cells JSON NOT NULL DEFAULT '{}'",
    "CREATE INDEX ix_infra_resources_type ON infra_resources (type)",
    "ALTER TABLE infra_accounts ADD COLUMN regions JSON NOT NULL DEFAULT '[]'",
    """CREATE TABLE infra_properties (
    resource_id VARCHAR NOT NULL,
    account_id VARCHAR NOT NULL,
    doc JSON NOT NULL,
    read_at DATETIME NOT NULL,
    PRIMARY KEY (resource_id)
)""",
    "CREATE INDEX ix_infra_properties_account ON infra_properties (account_id)",
    """CREATE TABLE infra_coverage (
    id INTEGER NOT NULL,
    account_id VARCHAR NOT NULL,
    service VARCHAR NOT NULL,
    region VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    count INTEGER NOT NULL,
    action TEXT,
    message TEXT,
    read_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_infra_coverage_account ON infra_coverage (account_id)",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE infra_coverage")
    op.execute("DROP TABLE infra_properties")
    op.execute("DROP INDEX ix_infra_resources_type")
    for column in ("cells", "environment_id", "parent_id", "ownership_reason", "ownership"):
        op.execute(f"ALTER TABLE infra_resources DROP COLUMN {column}")
    op.execute("ALTER TABLE infra_accounts DROP COLUMN regions")
