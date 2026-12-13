"""Compliance mode's change request on a plan (X50).

Revision ID: i0016
Revises: i0015
"""

import sqlalchemy as sa
from alembic import op

revision = "i0016"
down_revision = "i0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("infra_plans") as batch:
        batch.add_column(sa.Column("approval", sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("infra_plans") as batch:
        batch.drop_column("approval")
