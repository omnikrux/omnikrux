"""What an import left out, kept with the dashboard's origin.

Revision ID: m0003
Revises: m0002
"""

from alembic import op

revision = "m0003"
down_revision = "m0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE monitoring_dashboard_origins ADD COLUMN skipped TEXT DEFAULT '[]' NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("monitoring_dashboard_origins", "skipped")
