"""List prices read from the clouds' public price lists, kept for a day (cost estimates).

Revision ID: i0013
Revises: i0012
"""

import sqlalchemy as sa
from alembic import op

revision = "i0013"
down_revision = "i0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "infra_prices",
        sa.Column("provider", sa.String(), primary_key=True),
        sa.Column("region", sa.String(), primary_key=True),
        sa.Column("sku", sa.String(), primary_key=True),
        sa.Column("price", sa.Float(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("infra_prices")
