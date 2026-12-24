"""Forget the kept "what changed" pages: they were stored before passwords were hidden in them.
They are a copy, read again from the cloud.

Revision ID: i0018
Revises: i0017
"""

from alembic import op

revision = "i0018"
down_revision = "i0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM infra_reads WHERE key LIKE 'changes:%'")


def downgrade() -> None:
    pass  # nothing to bring back
