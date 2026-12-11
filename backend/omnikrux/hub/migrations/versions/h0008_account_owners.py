"""Personal mail and calendar accounts: an owner, who it is shared with, and notices that only
the people who may use an account see.

Revision ID: h0008
Revises: h0007
"""

import sqlalchemy as sa
from alembic import op

revision = "h0008"
down_revision = "h0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No owner is the break-glass administrator's: every account an install already holds.
    with op.batch_alter_table("hub_accounts") as batch:
        batch.add_column(sa.Column("owner_id", sa.String(), nullable=True))
        batch.add_column(sa.Column("shared_with", sa.JSON(), nullable=False, server_default="[]"))
    with op.batch_alter_table("hub_notices") as batch:
        batch.add_column(sa.Column("account_id", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("hub_notices") as batch:
        batch.drop_column("account_id")
    with op.batch_alter_table("hub_accounts") as batch:
        batch.drop_column("shared_with")
        batch.drop_column("owner_id")
