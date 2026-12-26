"""Facts about invitations (for Today) and the extra sender addresses typed by hand.

Revision ID: e0006
Revises: e0005
"""

import sqlalchemy as sa
from alembic import op

revision = "e0006"
down_revision = "e0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_invite_fact",
        sa.Column("account_id", sa.String(), nullable=False),
        sa.Column("message_id", sa.String(), nullable=False),
        sa.Column("uid", sa.String(), nullable=False),  # empty: the mail could not be read
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("start", sa.DateTime(), nullable=False),
        sa.Column("end", sa.DateTime(), nullable=False),
        sa.Column("all_day", sa.Boolean(), nullable=False),
        sa.Column("cancelled", sa.Boolean(), nullable=False),
        sa.Column("answered", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("account_id", "message_id"),
    )
    op.create_index("ix_email_invite_fact_uid", "email_invite_fact", ["account_id", "uid"])
    op.create_table(
        "email_sender",
        sa.Column("account_id", sa.String(), nullable=False),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("account_id", "address"),
    )


def downgrade() -> None:
    op.drop_table("email_sender")
    op.drop_table("email_invite_fact")
