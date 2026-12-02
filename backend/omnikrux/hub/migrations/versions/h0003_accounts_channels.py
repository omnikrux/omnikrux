"""Mail and calendar accounts, notification channels, notices and the hub's own settings.

Revision ID: h0003
Revises: h0002
"""

import sqlalchemy as sa
from alembic import op

revision = "h0003"
down_revision = "h0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hub_settings",
        sa.Column("key", sa.String(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
    )
    op.create_table(
        "hub_oauth_clients",
        sa.Column("provider", sa.String(), primary_key=True),
        sa.Column("client_id", sa.String(), nullable=False),
        sa.Column("client_secret_enc", sa.LargeBinary(), nullable=True),
    )
    op.create_table(
        "hub_accounts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("needs", sa.JSON(), nullable=False),
        sa.Column("used_by", sa.JSON(), nullable=False),
        sa.Column("secret_enc", sa.LargeBinary(), nullable=False),
        sa.Column("server", sa.JSON(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ux_hub_accounts_provider_address",
        "hub_accounts",
        ["provider", sa.text("lower(address)")],
        unique=True,
    )
    channels = op.create_table(
        "hub_channels",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("settings", sa.JSON(), nullable=False),
        sa.Column("secret_enc", sa.LargeBinary(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("last_ok", sa.Boolean(), nullable=True),
        sa.Column("last_message", sa.Text(), nullable=True),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.bulk_insert(
        channels,
        [
            {
                "id": "ch_omnikrux",
                "kind": "omnikrux",
                "name": "OmniKrux",
                "settings": {},
                "is_default": True,
            }
        ],
    )
    op.create_table(
        "hub_notices",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("app", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("when", sa.String(), nullable=True),
        sa.Column("link", sa.String(), nullable=True),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
    )
    with op.batch_alter_table("hub_apps") as batch:
        batch.add_column(sa.Column("needs", sa.Text(), nullable=False, server_default="[]"))


def downgrade() -> None:
    with op.batch_alter_table("hub_apps") as batch:
        batch.drop_column("needs")
    for table in ("hub_notices", "hub_channels", "hub_accounts", "hub_oauth_clients"):
        op.drop_table(table)
    op.drop_table("hub_settings")
