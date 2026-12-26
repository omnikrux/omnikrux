"""A maintenance window can keep named Monitoring projects and checks quiet. Old windows stay not quiet.

Revision ID: c0010
Revises: c0009
"""

import sqlalchemy as sa
from alembic import op

revision = "c0010"
down_revision = "c0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A rerun after a half finished run checks first.
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("calendar_windows")}
    if "quiet" not in have:
        op.execute("ALTER TABLE calendar_windows ADD COLUMN quiet BOOLEAN NOT NULL DEFAULT 0")


def downgrade() -> None:
    raise NotImplementedError("Quiet windows would be lost.")
