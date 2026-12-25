"""Renewals and key dates, and an optional owner on a task. Old tasks stay without an owner.

Revision ID: c0009
Revises: c0007
"""

import sqlalchemy as sa
from alembic import op

revision = "c0009"
down_revision = "c0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A run that failed half way left some of this done: each step checks first, so a rerun finishes it.
    inspector = sa.inspect(op.get_bind())
    have = {c["name"] for c in inspector.get_columns("calendar_tasks")}
    for name in ("owner_id", "owner"):
        if name not in have:
            op.execute(f"ALTER TABLE calendar_tasks ADD COLUMN {name} VARCHAR")
    tables = inspector.get_table_names()
    if "calendar_key_dates" not in tables:
        op.create_table(
            "calendar_key_dates",
            sa.Column("id", sa.String, primary_key=True),
            sa.Column("name", sa.String, nullable=False),
            sa.Column("date", sa.Date, nullable=False),
            sa.Column("day", sa.Integer, nullable=False),
            sa.Column("repeats", sa.String, nullable=False),
            sa.Column("notice_days", sa.Integer, nullable=False),
            sa.Column("owner_id", sa.String, nullable=False),
            sa.Column("owner", sa.String, nullable=False),
            sa.Column("amount", sa.String, nullable=False),
            sa.Column("link", sa.String, nullable=False),
            sa.Column("note", sa.Text, nullable=False),
            sa.Column("state", sa.String, nullable=False),
            sa.Column("updated_at", sa.DateTime, nullable=False),
            sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        )
    if "calendar_key_date_runs" not in tables:
        op.create_table(
            "calendar_key_date_runs",
            sa.Column("key_date_id", sa.String, primary_key=True),
            sa.Column("occurrence", sa.Date, primary_key=True),
            sa.Column("task_id", sa.String, nullable=False),
            sa.Column("settled", sa.Boolean, nullable=False),
        )


def downgrade() -> None:
    raise NotImplementedError("Key dates would be lost.")
