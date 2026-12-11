"""The audit trail's hash chain: each record's two events (begin, end) and the chain's head.

Existing records keep their rows as they are (no column is filled in): they read as "before
the chain". Columns are added in place, so no row is copied or lost.

Revision ID: h0006
Revises: h0005
"""

import sqlalchemy as sa
from alembic import op

revision = "h0006"
down_revision = "h0005"
branch_labels = None
depends_on = None

COLUMNS = ("seq", "prev", "hash", "end_seq", "end_prev", "end_hash")


def upgrade() -> None:
    for name in COLUMNS:
        kind = sa.Integer() if name.endswith("seq") else sa.String()
        op.add_column("audit", sa.Column(name, kind, nullable=True))
    op.create_index("ix_audit_seq", "audit", ["seq"], unique=True)
    op.create_index("ix_audit_end_seq", "audit", ["end_seq"], unique=True)
    op.create_table(
        "audit_chain_head",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("hash", sa.String(), nullable=False),
        sa.Column("start_id", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("audit_chain_head")
    op.drop_index("ix_audit_end_seq", "audit")
    op.drop_index("ix_audit_seq", "audit")
    with op.batch_alter_table("audit") as batch:
        for name in COLUMNS:
            batch.drop_column(name)
