"""Notices carry where they happened, read state is per person, and a channel remembers who made
it (an email channel sends only while that person may use its account).

Revision ID: h0009
Revises: h0008
"""

import sqlalchemy as sa
from alembic import op

revision = "h0009"
down_revision = "h0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The old shared read state goes: every old notice shows as unread for everyone, once.
    with op.batch_alter_table("hub_notices") as batch:
        batch.drop_column("read_at")
        batch.add_column(sa.Column("cluster", sa.String(), nullable=True))
        batch.add_column(sa.Column("namespace", sa.String(), nullable=True))
        batch.add_column(sa.Column("environment", sa.String(), nullable=True))
    op.create_table(
        "hub_notice_states",
        sa.Column("notice_id", sa.Integer(), primary_key=True),
        sa.Column("person_id", sa.String(), primary_key=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dismissed", sa.Boolean(), nullable=False, server_default="0"),
    )
    with op.batch_alter_table("hub_channels") as batch:
        batch.add_column(sa.Column("created_by", sa.String(), nullable=True))
    # An email channel was made by someone who could use its account: its owner (no owner is
    # the break-glass administrator's).
    op.execute(
        "UPDATE hub_channels SET created_by = COALESCE("
        "(SELECT owner_id FROM hub_accounts WHERE "
        "hub_accounts.id = json_extract(hub_channels.settings, '$.account_id')), "
        "(SELECT id FROM hub_users WHERE kind = 'break_glass' LIMIT 1)) "
        "WHERE kind = 'email'"
    )


def downgrade() -> None:
    with op.batch_alter_table("hub_channels") as batch:
        batch.drop_column("created_by")
    op.drop_table("hub_notice_states")
    with op.batch_alter_table("hub_notices") as batch:
        batch.drop_column("environment")
        batch.drop_column("namespace")
        batch.drop_column("cluster")
        batch.add_column(sa.Column("read_at", sa.DateTime(timezone=True), nullable=True))
