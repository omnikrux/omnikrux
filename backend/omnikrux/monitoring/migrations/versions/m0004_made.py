"""Who made each thing in Monitoring, and when.

Revision ID: m0004
Revises: m0003
"""

from alembic import op

revision = "m0004"
down_revision = "m0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE monitoring_made ("
        "kind VARCHAR NOT NULL, id VARCHAR NOT NULL, made_by VARCHAR NOT NULL, "
        "made_at DATETIME NOT NULL, PRIMARY KEY (kind, id))"
    )


def downgrade() -> None:
    op.drop_table("monitoring_made")
