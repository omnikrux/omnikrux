"""Saved templates (L36b).

Revision ID: i0015
Revises: i0014
"""

import sqlalchemy as sa
from alembic import op

revision = "i0015"
down_revision = "i0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "infra_templates",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), nullable=False, unique=True),
        sa.Column("description", sa.String(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("definitions", sa.JSON(), nullable=False),
        sa.Column("params", sa.JSON(), nullable=False),
        sa.Column("prefix", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("infra_templates")
