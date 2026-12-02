"""Monitoring: the query attaching a rule added to its panel, taken off again with the rule.

Revision ID: 0013
Revises: 0012
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("monitoring_alert_rules") as batch:
        batch.add_column(sa.Column("added_query", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("monitoring_alert_rules") as batch:
        batch.drop_column("added_query")
