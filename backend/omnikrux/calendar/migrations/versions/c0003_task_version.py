"""A task gets a version that goes up with every change, so a stale form can be refused.

Revision ID: c0003
Revises: c0002
"""

import sqlalchemy as sa
from alembic import op

revision = "c0003"
down_revision = "c0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("calendar_tasks")}
    if "version" not in have:
        op.execute("ALTER TABLE calendar_tasks ADD COLUMN version INTEGER NOT NULL DEFAULT 1")


def downgrade() -> None:
    raise NotImplementedError("Calendar's task versions are not reversible")
