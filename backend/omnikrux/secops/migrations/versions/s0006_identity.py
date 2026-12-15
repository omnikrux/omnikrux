"""Security S5d: the places identity is read from.

Revision ID: s0006
Revises: s0004 (s0005 after S5c)
"""

from alembic import op

revision = "s0006"
down_revision = "s0004"  # becomes s0005 once S5c is merged
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE secops_identity_places (
    id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    read BOOLEAN NOT NULL,
    reason TEXT,
    read_at DATETIME,
    not_checked JSON NOT NULL,
    PRIMARY KEY (id)
)"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE secops_identity_places")
