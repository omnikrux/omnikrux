"""Seconds up and down for each website check and day, and the monthly report's one row (M29).

Revision ID: m0012
Revises: m0011
"""

from alembic import op

revision = "m0012"
down_revision = "m0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE monitoring_check_days ("
        "check_id VARCHAR NOT NULL, day VARCHAR NOT NULL, up INTEGER DEFAULT '0' NOT NULL, "
        "down INTEGER DEFAULT '0' NOT NULL, planned INTEGER DEFAULT '0' NOT NULL, "
        "ms_sum INTEGER DEFAULT '0' NOT NULL, ms_count INTEGER DEFAULT '0' NOT NULL, "
        "PRIMARY KEY (check_id, day))"
    )
    op.execute(
        "CREATE TABLE monitoring_check_report ("
        "id INTEGER NOT NULL, \"on\" BOOLEAN DEFAULT '0' NOT NULL, contact_point_id VARCHAR, "
        "last_sent VARCHAR, last_error VARCHAR, PRIMARY KEY (id))"
    )


def downgrade() -> None:
    op.drop_table("monitoring_check_report")
    op.drop_table("monitoring_check_days")
