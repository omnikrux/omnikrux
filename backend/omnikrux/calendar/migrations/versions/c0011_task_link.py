"""A task made from a mail keeps a link back to it.

Revision ID: c0011
Revises: c0010
"""

import sqlalchemy as sa
from alembic import op

revision = "c0011"
down_revision = "c0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A rerun after a half finished run checks first.
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("calendar_tasks")}
    if "link" not in have:
        op.add_column("calendar_tasks", sa.Column("link", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("calendar_tasks", "link")
