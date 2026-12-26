"""The change timeline (X244): what the apps saw change, and when they were watching.

Revision ID: h0016
Revises: h0015
"""

import sqlalchemy as sa
from alembic import op

revision = "h0016"
down_revision = "h0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "hub_seen_changes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("app", sa.String(), nullable=False),
        sa.Column("place_kind", sa.String(), nullable=False),
        sa.Column("place_id", sa.String(), nullable=False),
        sa.Column("key", sa.String(), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("namespace", sa.String(), nullable=True),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("by", sa.String(), nullable=True),
        sa.Column("what", sa.JSON(), nullable=False),
        sa.UniqueConstraint("app", "place_id", "key"),
    )
    op.create_index("ix_hub_seen_changes_at", "hub_seen_changes", ["at"])
    op.create_index("ix_hub_seen_changes_place_id_at", "hub_seen_changes", ["place_id", "at"])
    # A seen change looks for the audit record of its object.
    op.create_index("ix_audit_name_started_at", "audit", ["name", "started_at"])
    op.create_table(
        "hub_watch_spans",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("app", sa.String(), nullable=False),
        sa.Column("place_kind", sa.String(), nullable=False),
        sa.Column("place_id", sa.String(), nullable=False),
        sa.Column("place_name", sa.String(), nullable=False),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False),
        sa.Column("until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("why", sa.String(), nullable=True),
        sa.Column("blind", sa.JSON(), nullable=False),
        sa.Column("known_from", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("app", "place_id", "state", "since"),
    )


def downgrade() -> None:
    op.drop_table("hub_watch_spans")
    op.drop_index("ix_audit_name_started_at", "audit")
    op.drop_table("hub_seen_changes")
