"""The board's columns become data (seeded with the four old ones, keys kept so no task changes
lane); the old freeze kind becomes "code_freeze" and a "maintenance_freeze" kind is added.

Revision ID: c0004
Revises: c0003
"""

import sqlalchemy as sa
from alembic import op

revision = "c0004"
down_revision = "c0003"
branch_labels = None
depends_on = None

SEED = [("todo", "To do"), ("doing", "Doing"), ("waiting", "Waiting"), ("done", "Done")]


def upgrade() -> None:
    conn = op.get_bind()
    op.execute(
        "CREATE TABLE IF NOT EXISTS calendar_columns (key VARCHAR NOT NULL, name VARCHAR NOT NULL, "
        "position INTEGER NOT NULL, PRIMARY KEY (key))"
    )
    if not conn.execute(sa.text("SELECT COUNT(*) FROM calendar_columns")).scalar():
        for i, (key, name) in enumerate(SEED):
            conn.execute(
                sa.text("INSERT INTO calendar_columns (key, name, position) VALUES (:k, :n, :p)"),
                {"k": key, "n": name, "p": i},
            )
    op.execute("UPDATE calendar_windows SET kind = 'code_freeze' WHERE kind = 'freeze'")


def downgrade() -> None:
    raise NotImplementedError("Calendar's board columns are not reversible")
