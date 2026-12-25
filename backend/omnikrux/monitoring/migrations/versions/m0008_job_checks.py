"""Job checks: a job calls an address, and a check can be that job.

Revision ID: m0008
Revises: m0007
"""

from alembic import op

revision = "m0008"
down_revision = "m0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE monitoring_checks ADD COLUMN kind VARCHAR DEFAULT 'web' NOT NULL")
    op.execute("ALTER TABLE monitoring_checks ADD COLUMN secret_digest VARCHAR")
    op.execute("ALTER TABLE monitoring_checks ADD COLUMN grace_minutes INTEGER")
    op.execute("ALTER TABLE monitoring_checks ADD COLUMN listened_at DATETIME")
    op.execute(
        "CREATE UNIQUE INDEX ix_monitoring_checks_secret_digest "
        "ON monitoring_checks (secret_digest)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_monitoring_checks_secret_digest")
    for column in ("listened_at", "grace_minutes", "secret_digest", "kind"):
        op.execute(f"ALTER TABLE monitoring_checks DROP COLUMN {column}")
