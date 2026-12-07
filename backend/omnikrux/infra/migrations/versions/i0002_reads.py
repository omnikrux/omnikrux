"""Cloud debug reads: the last answer of each live read (changes, health, access, path, canvas).

Revision ID: i0002
Revises: i0001
"""

from alembic import op

revision = "i0002"
down_revision = "i0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE infra_reads (
    "key" VARCHAR NOT NULL,
    body JSON NOT NULL,
    fetched_at DATETIME NOT NULL,
    PRIMARY KEY ("key")
)"""
    )


def downgrade() -> None:
    op.execute("DROP TABLE infra_reads")
