"""An incident can keep one link to where it happens (X240).

Revision ID: m0014
Revises: m0013
"""

from alembic import op

revision = "m0014"
down_revision = "m0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE monitoring_incidents ADD COLUMN link VARCHAR")


def downgrade() -> None:
    op.execute("ALTER TABLE monitoring_incidents DROP COLUMN link")
