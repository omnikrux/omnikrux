"""Cost in money (X230): a price per model, typed by a person, and each month's cost beside its
tokens. Tokens counted before this had no price: they stay counted as such, never as free.

Revision ID: a0007
Revises: a0006
"""

import sqlalchemy as sa
from alembic import op

revision = "a0007"
down_revision = "a0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("assistant_models") as batch:
        batch.add_column(sa.Column("price_in", sa.Float(), nullable=True))
        batch.add_column(sa.Column("price_out", sa.Float(), nullable=True))
    with op.batch_alter_table("assistant_usage") as batch:
        batch.add_column(sa.Column("cost_micros", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(
            sa.Column("unpriced_tokens", sa.Integer(), nullable=False, server_default="0")
        )
    op.execute("UPDATE assistant_usage SET unpriced_tokens = tokens")


def downgrade() -> None:
    with op.batch_alter_table("assistant_usage") as batch:
        batch.drop_column("unpriced_tokens")
        batch.drop_column("cost_micros")
    with op.batch_alter_table("assistant_models") as batch:
        batch.drop_column("price_out")
        batch.drop_column("price_in")
