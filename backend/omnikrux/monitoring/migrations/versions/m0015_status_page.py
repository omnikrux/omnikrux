"""The public status page: its setup, and what an incident says on it (M25).

Revision ID: m0015
Revises: m0014
"""

from alembic import op

revision = "m0015"
down_revision = "m0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE monitoring_status_page "
        "(id INTEGER NOT NULL PRIMARY KEY, title VARCHAR NOT NULL, checks TEXT NOT NULL)"
    )
    op.execute(
        "ALTER TABLE monitoring_incidents ADD COLUMN on_status_page BOOLEAN NOT NULL DEFAULT 0"
    )
    op.execute("ALTER TABLE monitoring_incidents ADD COLUMN public_text TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE monitoring_incidents DROP COLUMN public_text")
    op.execute("ALTER TABLE monitoring_incidents DROP COLUMN on_status_page")
    op.execute("DROP TABLE monitoring_status_page")
