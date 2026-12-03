"""Remember the answer given to each invitation mail.

Revision ID: e0002
Revises: e0001
"""

import sqlalchemy as sa
from alembic import op

revision = "e0002"
down_revision = "e0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_invite_answer",
        sa.Column("account_id", sa.String(), nullable=False),
        sa.Column("message_id", sa.String(), nullable=False),
        sa.Column("uid", sa.String(), nullable=False),
        sa.Column("answer", sa.String(), nullable=False),
        sa.Column("in_calendar", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("account_id", "message_id"),
    )
    op.create_index("ix_email_invite_answer_uid", "email_invite_answer", ["uid"])


def downgrade() -> None:
    op.drop_table("email_invite_answer")
