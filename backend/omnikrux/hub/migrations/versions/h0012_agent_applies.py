"""A personal agent's switches, "Ask me before applying changes" and "Ask me before deleting",
and the drafts it applied without the click (X172). Every token keeps asking, as before.

Revision ID: h0012
Revises: h0011
"""

import sqlalchemy as sa
from alembic import op

revision = "h0012"
down_revision = "h0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("hub_tokens") as t:
        t.add_column(sa.Column("applies_since", sa.DateTime(timezone=True), nullable=True))
        t.add_column(
            sa.Column("asks_delete", sa.Boolean(), nullable=False, server_default=sa.true())
        )
    op.create_table(
        "hub_agent_applies",
        sa.Column("draft_id", sa.String(), primary_key=True),
        sa.Column("token_id", sa.String(), nullable=False, index=True),
        sa.Column("app", sa.String(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("outcome", sa.String(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("hub_agent_applies")
    with op.batch_alter_table("hub_tokens") as t:
        t.drop_column("asks_delete")
        t.drop_column("applies_since")
