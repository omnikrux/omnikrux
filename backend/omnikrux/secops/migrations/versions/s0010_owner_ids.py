"""X158: a finding's owner is a person (id), and who gave it.

Revision ID: s0010
Revises: s0009
"""

from alembic import op

revision = "s0010"
down_revision = "s0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE secops_findings ADD COLUMN owner_id VARCHAR")
    op.execute("ALTER TABLE secops_findings ADD COLUMN owner_by VARCHAR")


def downgrade() -> None:
    with op.batch_alter_table("secops_findings") as batch:
        batch.drop_column("owner_by")
        batch.drop_column("owner_id")
