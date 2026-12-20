"""Own agents over MCP: their connections, and which client prepared a draft (phase 7)."""

from alembic import op

revision = "a0003"
down_revision = "a0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE assistant_connections (
            token_id VARCHAR NOT NULL, person VARCHAR NOT NULL, client VARCHAR NOT NULL,
            name VARCHAR NOT NULL, groups JSON NOT NULL, created_at DATETIME NOT NULL,
            last_used_at DATETIME, PRIMARY KEY (token_id, person))"""
    )
    op.execute("ALTER TABLE assistant_drafts ADD COLUMN source VARCHAR")


def downgrade() -> None:
    with op.batch_alter_table("assistant_drafts") as batch:
        batch.drop_column("source")
    op.execute("DROP TABLE IF EXISTS assistant_connections")
