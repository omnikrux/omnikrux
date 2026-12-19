"""Conversations, their messages and the prepared changes (phase 2b)."""

from alembic import op

revision = "a0002"
down_revision = "a0001"
branch_labels = None
depends_on = None

TABLES = ("assistant_drafts", "assistant_messages", "assistant_conversations")


def upgrade() -> None:
    for statement in (
        """CREATE TABLE assistant_conversations (
            id VARCHAR NOT NULL PRIMARY KEY, person VARCHAR NOT NULL, title VARCHAR NOT NULL,
            created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL)""",
        "CREATE INDEX ix_assistant_conversations_person ON assistant_conversations (person)",
        "CREATE INDEX ix_assistant_conversations_updated_at ON assistant_conversations (updated_at)",
        """CREATE TABLE assistant_messages (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT, conversation_id VARCHAR NOT NULL,
            role VARCHAR NOT NULL, text VARCHAR NOT NULL, meta JSON NOT NULL,
            created_at DATETIME NOT NULL)""",
        "CREATE INDEX ix_assistant_messages_conversation_id ON assistant_messages (conversation_id)",
        """CREATE TABLE assistant_drafts (
            id VARCHAR NOT NULL PRIMARY KEY, person VARCHAR NOT NULL, conversation_id VARCHAR,
            app VARCHAR NOT NULL, kind VARCHAR NOT NULL, title VARCHAR NOT NULL, ref JSON NOT NULL,
            args JSON NOT NULL, plan JSON NOT NULL, destructive BOOLEAN NOT NULL,
            production BOOLEAN NOT NULL, confirm VARCHAR, prepared_after JSON NOT NULL,
            created_at DATETIME NOT NULL, expires_at DATETIME NOT NULL)""",
        "CREATE INDEX ix_assistant_drafts_person ON assistant_drafts (person)",
        "CREATE INDEX ix_assistant_drafts_expires_at ON assistant_drafts (expires_at)",
    ):
        op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
