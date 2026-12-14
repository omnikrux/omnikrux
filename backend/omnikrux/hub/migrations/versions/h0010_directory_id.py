"""A person's id in the sign-in provider's directory (Entra's object id, else the subject), so
the directory read finds people who signed in.

Revision ID: h0010
Revises: h0009
"""

import sqlalchemy as sa
from alembic import op

revision = "h0010"
down_revision = "h0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("hub_users") as batch:
        batch.add_column(sa.Column("directory_id", sa.String(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("hub_users") as batch:
        batch.drop_column("directory_id")
