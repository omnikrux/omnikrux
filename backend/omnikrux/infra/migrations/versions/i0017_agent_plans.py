"""Wazuh agent installs through the clouds' run command (S6b).

Revision ID: i0017
Revises: i0016
"""

import sqlalchemy as sa
from alembic import op

revision = "i0017"
down_revision = "i0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "infra_agent_plans",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("actor", sa.String(), nullable=False),
        sa.Column("manager_address", sa.String(), nullable=False),
        sa.Column("agent_group", sa.String(), nullable=False),
        sa.Column("secret", sa.LargeBinary(), nullable=True),
        sa.Column("machines", sa.JSON(), nullable=False),
        sa.Column("skipped", sa.JSON(), nullable=False),
        sa.Column("approval", sa.JSON(), nullable=True),
        sa.Column("audit_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("infra_agent_plans")
