"""A spending limit for each account, and what a finding would save (L57).

Revision ID: i0019
Revises: i0018
"""

import sqlalchemy as sa
from alembic import op

revision = "i0019"
down_revision = "i0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "infra_spend_limits",
        sa.Column("account_id", sa.String(), primary_key=True),
        sa.Column("amount", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(), nullable=False),
        sa.Column("told_month", sa.String(), nullable=True),
        sa.Column("told_step", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("set_by", sa.String(), nullable=True),
        sa.Column("set_at", sa.DateTime(), nullable=True),
    )
    op.add_column("infra_findings", sa.Column("saves_usd", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("infra_findings", "saves_usd")
    op.drop_table("infra_spend_limits")
