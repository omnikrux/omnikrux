"""A finding put aside until a date (L58).

Revision ID: i0020
Revises: i0019
"""

import sqlalchemy as sa
from alembic import op

revision = "i0020"
down_revision = "i0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("infra_findings", sa.Column("dismissed_until", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("infra_findings", "dismissed_until")
