"""Time off with approval: a person can belong to an OmniKrux account and has their own approver
and allowance; days off have a state. Every row is kept: old days off are approved, and each
person starts with the single allowance the app had until now. Nobody is joined to an account
here: the hub is not readable during a migration, so that happens later (`time_off.my_record`).

Revision ID: c0007
Revises: c0006
"""

import sqlalchemy as sa
from alembic import op

revision = "c0007"
down_revision = "c0006"
branch_labels = None
depends_on = None

COLUMNS = {
    "calendar_people": {
        "account_id": "VARCHAR",
        "approver_id": "VARCHAR",
        "approver": "VARCHAR",
        "pto_days": "INTEGER",
        "national_days": "INTEGER",
    },
    "calendar_pto": {
        "state": "VARCHAR NOT NULL DEFAULT 'approved'",
        "reason": "TEXT NOT NULL DEFAULT ''",
        "decided_by": "VARCHAR",
        "decided_at": "DATETIME",
    },
}


def upgrade() -> None:
    # A run that failed half way left some of this done: each step checks first, so a rerun finishes it.
    for table, columns in COLUMNS.items():
        have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
        for name, ddl in columns.items():
            if name not in have:
                op.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")
    for key in ("pto_days", "national_days"):
        op.execute(
            f"UPDATE calendar_people SET {key} = (SELECT CAST(value AS INTEGER) "
            f"FROM calendar_settings WHERE key = '{key}') WHERE {key} IS NULL"
        )
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_calendar_people_account_id "
        "ON calendar_people (account_id)"
    )


def downgrade() -> None:
    raise NotImplementedError("Without states, requests that wait or were rejected would count.")
