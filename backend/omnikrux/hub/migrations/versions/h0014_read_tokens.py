"""A person's own read tokens (X230): a mark the sign-in gate holds to GET, in every app.
Tokens made before this are not read tokens.

Revision ID: h0014
Revises: h0013
"""

import sqlalchemy as sa
from alembic import op

revision = "h0014"
down_revision = "h0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("hub_tokens") as batch:
        batch.add_column(sa.Column("read_only", sa.Boolean(), nullable=False, server_default="0"))


def downgrade() -> None:
    with op.batch_alter_table("hub_tokens") as batch:
        batch.drop_column("read_only")
