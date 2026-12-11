"""The Customer Secret Key an Oracle Cloud account keeps for OpenTofu state in a bucket.

Revision ID: h0005
Revises: h0004
"""

import sqlalchemy as sa
from alembic import op

revision = "h0005"
down_revision = "h0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cloud_accounts") as batch:
        batch.add_column(sa.Column("state_key_encrypted", sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("cloud_accounts") as batch:
        batch.drop_column("state_key_encrypted")
