"""Drafts keep what became of them (applied, dismissed) and the made object for their 24 hours,
the pack's routes they apply through, and the step the assistant takes next (X167)."""

from alembic import op

revision = "a0004"
down_revision = "a0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE assistant_drafts ADD COLUMN state VARCHAR NOT NULL DEFAULT 'waiting'")
    op.execute("ALTER TABLE assistant_drafts ADD COLUMN made JSON")
    op.execute("ALTER TABLE assistant_drafts ADD COLUMN route JSON")
    op.execute("ALTER TABLE assistant_drafts ADD COLUMN next_step VARCHAR")


def downgrade() -> None:
    with op.batch_alter_table("assistant_drafts") as batch:
        for column in ("next_step", "route", "made", "state"):
            batch.drop_column(column)
