"""On-call people, days off (PTO), and shifts with a person, a role and an optional override-of.

Every existing shift is kept: one person per distinct name (no contact details yet), linked to
their shifts, each shift a Primary. Nobody is marked Me; the user does that.

Revision ID: c0005
Revises: c0004
"""

from datetime import UTC, datetime
from uuid import uuid4

import sqlalchemy as sa
from alembic import op

revision = "c0005"
down_revision = "c0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    op.execute(
        """CREATE TABLE IF NOT EXISTS calendar_people (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    email VARCHAR NOT NULL DEFAULT '',
    phone VARCHAR NOT NULL DEFAULT '',
    pager VARCHAR NOT NULL DEFAULT '',
    role VARCHAR NOT NULL DEFAULT '',
    is_me BOOLEAN NOT NULL DEFAULT 0,
    added_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute(
        """CREATE TABLE IF NOT EXISTS calendar_pto (
    id VARCHAR NOT NULL,
    person_id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    added_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    # A run that failed half way left some of this done: each step checks first, so a rerun finishes it.
    have = {c["name"] for c in sa.inspect(conn).get_columns("calendar_shifts")}
    for name, ddl in (
        ("person_id", "VARCHAR"),
        ("role", "VARCHAR NOT NULL DEFAULT 'primary'"),
        ("override_of", "VARCHAR"),
    ):
        if name not in have:
            op.execute(f"ALTER TABLE calendar_shifts ADD COLUMN {name} {ddl}")
    added = datetime.now(UTC).replace(tzinfo=None)
    people = {n: i for i, n in conn.execute(sa.text("SELECT id, name FROM calendar_people")).all()}
    names = conn.execute(
        sa.text("SELECT DISTINCT name FROM calendar_shifts WHERE person_id IS NULL")
    ).scalars()
    for name in list(names):
        if name not in people:
            people[name] = f"p_{uuid4().hex[:12]}"
            conn.execute(
                sa.text(
                    "INSERT INTO calendar_people (id, name, added_at) VALUES (:id, :name, :added)"
                ),
                {"id": people[name], "name": name, "added": added},
            )
        conn.execute(
            sa.text(
                "UPDATE calendar_shifts SET person_id = :id WHERE name = :name AND person_id IS NULL"
            ),
            {"id": people[name], "name": name},
        )


def downgrade() -> None:
    raise NotImplementedError("Calendar's on-call people are not reversible")
