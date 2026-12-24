"""The chat page: favourites, folders, archive, the apps switch, a summary of the early messages,
whether a model sees pictures, and the files on messages (X201)."""

import sqlalchemy as sa
from alembic import op

revision = "a0006"
down_revision = "a0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("assistant_conversations") as batch:
        batch.add_column(
            sa.Column("favourite", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(
            sa.Column("archived", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(
            sa.Column("uses_apps", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch.add_column(sa.Column("folder", sa.String(60), nullable=True))
        batch.add_column(sa.Column("summary", sa.Text(), nullable=True))
        batch.add_column(sa.Column("summary_upto", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("summary_apps", sa.JSON(), nullable=True))
    op.add_column("assistant_models", sa.Column("pictures", sa.Boolean(), nullable=True))
    op.execute(  # Anthropic models all see pictures
        "UPDATE assistant_models SET pictures = 1 WHERE provider_id IN "
        "(SELECT id FROM assistant_providers WHERE kind = 'anthropic')"
    )
    op.create_table(
        "assistant_files",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("person", sa.String(), nullable=False),
        sa.Column("conversation_id", sa.String(), nullable=False),
        sa.Column("message_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_assistant_files_conversation_id", "assistant_files", ["conversation_id"])
    op.create_index("ix_assistant_files_message_id", "assistant_files", ["message_id"])


def downgrade() -> None:
    op.drop_table("assistant_files")
    with op.batch_alter_table("assistant_models") as batch:
        batch.drop_column("pictures")
    with op.batch_alter_table("assistant_conversations") as batch:
        for name in (
            "summary_apps",
            "summary_upto",
            "summary",
            "folder",
            "uses_apps",
            "archived",
            "favourite",
        ):
            batch.drop_column(name)
