"""Indexes for the lists: a folder's newest mail, a thread's members, and the unread counts.

Revision ID: e0004
Revises: e0003
"""

from alembic import op

revision = "e0004"
down_revision = "e0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_email_header_folder_sent", "email_header", ["account_id", "folder_id", "sent_at"]
    )
    op.create_index("ix_email_header_thread", "email_header", ["account_id", "thread_id"])
    op.create_index("ix_email_header_unread", "email_header", ["unread", "account_id", "folder_id"])


def downgrade() -> None:
    op.drop_index("ix_email_header_unread", "email_header")
    op.drop_index("ix_email_header_thread", "email_header")
    op.drop_index("ix_email_header_folder_sent", "email_header")
