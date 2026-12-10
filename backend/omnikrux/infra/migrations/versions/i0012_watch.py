"""The drift watcher's switch: whether the activity logs are read for changes (on by default).

Revision ID: i0012
Revises: i0011
"""

from alembic import op

revision = "i0012"
down_revision = "i0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE infra_settings ADD COLUMN drift_watch BOOLEAN NOT NULL DEFAULT 1")


def downgrade() -> None:
    op.execute("ALTER TABLE infra_settings DROP COLUMN drift_watch")
