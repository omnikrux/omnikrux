"""The first recipient of each cached mail, so Drafts and Sent can show who it goes to.

Revision ID: e0003
Revises: e0002
"""

import sqlalchemy as sa
from alembic import op

revision = "e0003"
down_revision = "e0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("email_header") as batch:
        batch.add_column(sa.Column("to_name", sa.String(), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("email_header") as batch:
        batch.drop_column("to_name")
