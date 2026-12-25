"""An instructions link on alert rules and checks.

Revision ID: m0009
Revises: m0008
"""

from alembic import op

revision = "m0009"
down_revision = "m0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE monitoring_alert_rules ADD COLUMN instructions_url VARCHAR")
    op.execute("ALTER TABLE monitoring_checks ADD COLUMN instructions_url VARCHAR")


def downgrade() -> None:
    op.execute("ALTER TABLE monitoring_checks DROP COLUMN instructions_url")
    op.execute("ALTER TABLE monitoring_alert_rules DROP COLUMN instructions_url")
