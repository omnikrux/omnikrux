"""A company's own list of requirements, and the controls each item is met by.

Revision ID: g0007
Revises: g0006
"""

from alembic import op

revision = "g0007"
down_revision = "g0006"
branch_labels = None
depends_on = None

_TABLES = {
    "compliance_frameworks": """
    id VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    version VARCHAR,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    PRIMARY KEY (id)""",
    "compliance_framework_items": """
    id VARCHAR NOT NULL,
    framework_id VARCHAR NOT NULL,
    position INTEGER NOT NULL,
    ref VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    text TEXT,
    controls JSON NOT NULL,
    PRIMARY KEY (id)""",
}


def upgrade() -> None:
    for name, columns in _TABLES.items():
        op.execute(f"CREATE TABLE {name} ({columns}\n)")
    op.execute(
        "CREATE INDEX ix_compliance_framework_items_framework_id "
        "ON compliance_framework_items (framework_id)"
    )


def downgrade() -> None:
    for name in reversed(_TABLES):
        op.execute(f"DROP TABLE {name}")
