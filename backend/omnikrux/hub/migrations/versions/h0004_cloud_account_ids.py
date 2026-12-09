"""The ids of removed cloud accounts, so the same account added again keeps its id.

Revision ID: h0004
Revises: h0003
"""

import sqlalchemy as sa
from alembic import op

revision = "h0004"
down_revision = "h0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "cloud_account_ids",
        sa.Column("provider", sa.String(), primary_key=True),
        sa.Column("scope", sa.String(), primary_key=True),
        sa.Column("account_id", sa.String(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("cloud_account_ids")
