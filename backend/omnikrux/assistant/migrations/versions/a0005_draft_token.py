"""A draft made over MCP keeps its agent's hub token, so only that agent's drafts may apply
without the click (X172)."""

from alembic import op

revision = "a0005"
down_revision = "a0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE assistant_drafts ADD COLUMN token_id VARCHAR")


def downgrade() -> None:
    with op.batch_alter_table("assistant_drafts") as batch:
        batch.drop_column("token_id")
