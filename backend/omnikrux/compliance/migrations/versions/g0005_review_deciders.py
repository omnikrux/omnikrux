"""Access reviews: who decides an item about the reviewer's own access.

Revision ID: g0005
Revises: g0004
"""

from alembic import op

revision = "g0005"
down_revision = "g0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE compliance_review_items ADD COLUMN decider VARCHAR")
    op.execute("ALTER TABLE compliance_review_items ADD COLUMN not_by JSON")


def downgrade() -> None:
    with op.batch_alter_table("compliance_review_items") as t:
        t.drop_column("not_by")
        t.drop_column("decider")
