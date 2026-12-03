"""On-call shifts (any start, any length) replace rota weeks; checklists get day and custom cycles.

Each old rota week becomes a 7-day shift from its Monday 09:00 (the old handover) in the zone
Calendar last had, stored in UTC like every other time.

Revision ID: c0002
Revises: c0001
"""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import sqlalchemy as sa
from alembic import op

revision = "c0002"
down_revision = "c0001"
branch_labels = None
depends_on = None


def _zone(conn) -> ZoneInfo:
    name = conn.execute(sa.text("SELECT value FROM calendar_settings WHERE key = 'zone'")).scalar()
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return ZoneInfo("UTC")


def _handover(day: date, zone: ZoneInfo) -> datetime:
    return datetime(day.year, day.month, day.day, 9, 0, tzinfo=zone).astimezone(UTC)


def upgrade() -> None:
    conn = op.get_bind()
    op.execute(
        """CREATE TABLE IF NOT EXISTS calendar_shifts (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    starts_at DATETIME NOT NULL,
    ends_at DATETIME NOT NULL,
    added_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    zone = _zone(conn)
    added = datetime.now(UTC).replace(tzinfo=None)
    # A run that failed half way left some of this done: each step checks first, so a rerun finishes it.
    tables = set(sa.inspect(conn).get_table_names())
    weeks = (
        conn.execute(
            sa.text("SELECT week_start, name FROM calendar_oncall ORDER BY week_start")
        ).all()
        if "calendar_oncall" in tables
        else []
    )
    if weeks:
        conn.execute(sa.text("DELETE FROM calendar_shifts"))
    for week_start, name in weeks:
        monday = date.fromisoformat(str(week_start)[:10])
        conn.execute(
            sa.text(
                "INSERT INTO calendar_shifts (id, name, starts_at, ends_at, added_at)"
                " VALUES (:id, :name, :starts, :ends, :added)"
            ),
            {
                "id": f"o_{uuid4().hex[:12]}",
                "name": name,
                "starts": _handover(monday, zone).replace(tzinfo=None),
                "ends": _handover(monday + timedelta(days=7), zone).replace(tzinfo=None),
                "added": added,
            },
        )
    op.execute("DROP TABLE IF EXISTS calendar_oncall")
    have = {c["name"] for c in sa.inspect(conn).get_columns("calendar_checklists")}
    for name, ddl in (
        ("every_n", "INTEGER NOT NULL DEFAULT 1"),
        ("every_unit", "VARCHAR"),
        ("weekdays", "JSON"),
    ):
        if name not in have:
            op.execute(f"ALTER TABLE calendar_checklists ADD COLUMN {name} {ddl}")


def downgrade() -> None:
    raise NotImplementedError("Calendar's shifts are not reversible")
