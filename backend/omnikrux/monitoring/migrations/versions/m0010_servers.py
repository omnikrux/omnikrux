"""Plain servers that run the small program, and their samples.

Revision ID: m0010
Revises: m0009
"""

from alembic import op

revision = "m0010"
down_revision = "m0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE monitoring_servers ("
        "id VARCHAR NOT NULL, name VARCHAR NOT NULL, secret_digest VARCHAR NOT NULL, "
        "facts TEXT DEFAULT '{}' NOT NULL, latest TEXT DEFAULT '{}' NOT NULL, "
        "last_at DATETIME, state VARCHAR DEFAULT 'waiting' NOT NULL, state_since DATETIME, "
        "limits TEXT NOT NULL, paused BOOLEAN DEFAULT '0' NOT NULL, created_by VARCHAR, "
        "created_at DATETIME NOT NULL, PRIMARY KEY (id))"
    )
    op.execute(
        "CREATE UNIQUE INDEX ix_monitoring_servers_secret_digest "
        "ON monitoring_servers (secret_digest)"
    )
    op.execute(
        "CREATE TABLE monitoring_server_samples ("
        "id INTEGER NOT NULL, server_id VARCHAR NOT NULL, step INTEGER NOT NULL, "
        "at DATETIME NOT NULL, cpu FLOAT, memory FLOAT, swap FLOAT, disk FLOAT, load1 FLOAT, "
        "rx FLOAT, tx FLOAT, read FLOAT, written FLOAT, temperature FLOAT, PRIMARY KEY (id))"
    )
    op.execute(
        "CREATE INDEX ix_monitoring_server_samples_server_step_at "
        "ON monitoring_server_samples (server_id, step, at)"
    )


def downgrade() -> None:
    op.drop_table("monitoring_server_samples")
    op.drop_table("monitoring_servers")
