"""Links that open without sign-in: a person's calendar for their phone, a read-only board.

Revision ID: c0012
Revises: c0011
"""

import sqlalchemy as sa
from alembic import op

revision = "c0012"
down_revision = "c0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A rerun after a half finished run checks first.
    if "calendar_links" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "calendar_links",
            sa.Column("id", sa.String, primary_key=True),
            sa.Column("kind", sa.String, nullable=False),
            sa.Column("person_id", sa.String, nullable=True),
            sa.Column("parts", sa.JSON, nullable=False),
            sa.Column("title", sa.String, nullable=False),
            sa.Column("secret_digest", sa.String, nullable=False, unique=True),
            sa.Column("ends_at", sa.DateTime, nullable=True),
            sa.Column("created_by", sa.String, nullable=False),
            sa.Column("created_at", sa.DateTime, nullable=False),
            sa.Column("last_used_at", sa.DateTime, nullable=True),
        )


def downgrade() -> None:
    op.drop_table("calendar_links")
