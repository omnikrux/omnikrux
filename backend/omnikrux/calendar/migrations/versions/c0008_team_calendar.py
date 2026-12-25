"""The built-in Team calendar.

Revision ID: c0008
Revises: c0007
"""

import sqlalchemy as sa
from alembic import op

revision = "c0008"
down_revision = "c0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # safe to run again after an interrupted upgrade
    if not sa.inspect(op.get_bind()).has_table("calendar_team_events"):
        op.create_table(
            "calendar_team_events",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("ics", sa.Text(), nullable=False),
        )


def downgrade() -> None:
    raise NotImplementedError("Calendar migrations are not reversed")
