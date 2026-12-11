"""Real spend read from each cloud's billing data (L35b).

Revision ID: i0014
Revises: i0013
"""

import sqlalchemy as sa
from alembic import op

revision = "i0014"
down_revision = "i0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "infra_spend",
        sa.Column("account_id", sa.String(), primary_key=True),
        sa.Column("day", sa.String(), primary_key=True),
        sa.Column("kind", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), primary_key=True),
        sa.Column("amount", sa.Float(), nullable=False),
    )
    op.create_table(
        "infra_spend_sources",
        sa.Column("account_id", sa.String(), primary_key=True),
        sa.Column("bucket", sa.String(), nullable=True),
        sa.Column("prefix", sa.String(), nullable=True),
        sa.Column("region", sa.String(), nullable=True),
        sa.Column("currency", sa.String(), nullable=True),
        sa.Column("tried_at", sa.DateTime(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(), nullable=True),
        sa.Column("error", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("infra_spend_sources")
    op.drop_table("infra_spend")
