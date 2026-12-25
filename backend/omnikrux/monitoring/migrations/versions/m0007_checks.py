"""Website checks and the changes of their state.

Revision ID: m0007
Revises: m0006
"""

from alembic import op

revision = "m0007"
down_revision = "m0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE monitoring_checks ("
        "id VARCHAR NOT NULL, name VARCHAR NOT NULL, url VARCHAR NOT NULL, "
        "every_minutes INTEGER NOT NULL, expect_status INTEGER, expect_text VARCHAR, "
        "cert_days INTEGER DEFAULT '14' NOT NULL, severity VARCHAR DEFAULT 'critical' NOT NULL, "
        "paused BOOLEAN DEFAULT '0' NOT NULL, state VARCHAR DEFAULT 'new' NOT NULL, "
        "state_since DATETIME, fails INTEGER DEFAULT '0' NOT NULL, next_at DATETIME, "
        "last_at DATETIME, last_ok_at DATETIME, last_status INTEGER, last_ms INTEGER, "
        "last_error VARCHAR, cert_ends_at DATETIME, created_by VARCHAR, PRIMARY KEY (id))"
    )
    op.execute(
        "CREATE TABLE monitoring_check_changes ("
        "id INTEGER NOT NULL, check_id VARCHAR NOT NULL, at DATETIME NOT NULL, "
        "state VARCHAR NOT NULL, text TEXT NOT NULL, PRIMARY KEY (id))"
    )
    op.execute(
        "CREATE INDEX ix_monitoring_check_changes_check_id ON monitoring_check_changes (check_id)"
    )


def downgrade() -> None:
    op.drop_table("monitoring_check_changes")
    op.drop_table("monitoring_checks")
