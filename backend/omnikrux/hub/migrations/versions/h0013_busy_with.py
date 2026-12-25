"""Accounts shared for busy times only: a second list beside `shared_with`. Accounts shared
before this stay shared in full: their list is untouched.

Revision ID: h0013
Revises: h0012
"""

import sqlalchemy as sa
from alembic import op

revision = "h0013"
down_revision = "h0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("hub_accounts") as batch:
        batch.add_column(sa.Column("busy_with", sa.JSON(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("hub_accounts") as batch:
        batch.drop_column("busy_with")
