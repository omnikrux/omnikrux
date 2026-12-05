"""An invite answer remembers which time it answered, so a moved time or one occurrence is separate.

Revision ID: e0005
Revises: e0004
"""

import sqlalchemy as sa
from alembic import op

revision = "e0005"
down_revision = "e0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "email_invite_answer", sa.Column("start", sa.String(), nullable=False, server_default="")
    )


def downgrade() -> None:
    op.drop_column("email_invite_answer", "start")
