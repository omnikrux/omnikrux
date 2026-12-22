"""National days get their own yearly allowance (setting `national_days`, empty until the person sets it). Every
existing setting and every PTO row is kept; existing PTO keeps its type.

Revision ID: c0006
Revises: c0005
"""

from alembic import op

revision = "c0006"
down_revision = "c0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    op.execute("UPDATE calendar_pto SET kind = 'other' WHERE kind = 'national'")
    op.execute("DELETE FROM calendar_settings WHERE key = 'national_days'")
