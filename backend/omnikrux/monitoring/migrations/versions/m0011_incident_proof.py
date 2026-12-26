"""The proof on an incident, and the check a check is reached through (M28).

Revision ID: m0011
Revises: m0010
"""

from alembic import op

revision = "m0011"
down_revision = "m0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE monitoring_incidents ADD COLUMN proof TEXT")
    op.execute("ALTER TABLE monitoring_checks ADD COLUMN through_id VARCHAR")


def downgrade() -> None:
    op.execute("ALTER TABLE monitoring_checks DROP COLUMN through_id")
    op.execute("ALTER TABLE monitoring_incidents DROP COLUMN proof")
