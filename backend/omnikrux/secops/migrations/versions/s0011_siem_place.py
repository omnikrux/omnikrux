"""X159: a Wazuh found on a cluster keeps its namespace and Service names.

Revision ID: s0011
Revises: s0010
"""

from alembic import op

revision = "s0011"
down_revision = "s0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE secops_siem_link ADD COLUMN place JSON")


def downgrade() -> None:
    with op.batch_alter_table("secops_siem_link") as batch:
        batch.drop_column("place")
