"""A key date can be kept by another app (a certificate's end date from Monitoring).

Revision ID: c0013
Revises: c0012
"""

import sqlalchemy as sa
from alembic import op

revision = "c0013"
down_revision = "c0012"
branch_labels = None
depends_on = None
INDEX = "uq_calendar_key_date_source"


def upgrade() -> None:
    # A rerun after a half finished run checks first.
    inspector = sa.inspect(op.get_bind())
    have = {c["name"] for c in inspector.get_columns("calendar_key_dates")}
    for name in ("source", "source_id"):
        if name not in have:
            op.add_column("calendar_key_dates", sa.Column(name, sa.String(), nullable=True))
    if INDEX not in {i["name"] for i in inspector.get_indexes("calendar_key_dates")}:
        op.create_index(INDEX, "calendar_key_dates", ["source", "source_id"], unique=True)


def downgrade() -> None:
    op.drop_index(INDEX, "calendar_key_dates")
    op.drop_column("calendar_key_dates", "source_id")
    op.drop_column("calendar_key_dates", "source")
