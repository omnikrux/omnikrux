"""Owners are people: the id of the person next to the name shown (X158).

Revision ID: g0006
Revises: g0005
"""

from alembic import op

revision = "g0006"
down_revision = "g0005"
branch_labels = None
depends_on = None

TABLES = ("compliance_tasks", "compliance_risks", "compliance_policies")


def upgrade() -> None:
    for table in TABLES:  # an old typed owner keeps its text; the app matches it to a person once
        op.execute(f"ALTER TABLE {table} ADD COLUMN owner_id VARCHAR")


def downgrade() -> None:
    for table in TABLES:
        with op.batch_alter_table(table) as t:
            t.drop_column("owner_id")
