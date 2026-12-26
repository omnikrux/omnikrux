"""A website check can keep its certificate's end date in Calendar (X231).

Revision ID: m0013
Revises: m0012
"""

from alembic import op

revision = "m0013"
down_revision = "m0012"
branch_labels = None
depends_on = None

COLUMNS = ("cert_owner_id VARCHAR", "cert_date_sent VARCHAR", "cert_date_next VARCHAR")


def upgrade() -> None:
    for column in COLUMNS:
        op.execute(f"ALTER TABLE monitoring_checks ADD COLUMN {column}")
    op.execute("ALTER TABLE monitoring_checks ADD COLUMN cert_date_tried_at DATETIME")


def downgrade() -> None:
    op.execute("ALTER TABLE monitoring_checks DROP COLUMN cert_date_tried_at")
    for column in reversed(COLUMNS):
        op.execute(f"ALTER TABLE monitoring_checks DROP COLUMN {column.split()[0]}")
