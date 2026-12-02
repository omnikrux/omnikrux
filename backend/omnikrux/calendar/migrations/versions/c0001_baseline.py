"""Calendar baseline: every calendar_* table.

Revision ID: c0001
Revises:
"""

from alembic import op

revision = "c0001"
down_revision = None
branch_labels = None
depends_on = None

_SCHEMA = [
    "CREATE TABLE calendar_settings (key VARCHAR NOT NULL, value VARCHAR NOT NULL, PRIMARY KEY (key))",
    """CREATE TABLE calendar_tasks (
    id VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    lane VARCHAR NOT NULL,
    position INTEGER NOT NULL,
    due_date DATE,
    label VARCHAR,
    notes TEXT NOT NULL,
    steps JSON NOT NULL,
    checklist_id VARCHAR,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE calendar_notes (
    id VARCHAR NOT NULL,
    target_kind VARCHAR NOT NULL,
    target_key VARCHAR NOT NULL,
    text TEXT NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_calendar_notes UNIQUE (target_kind, target_key)
)""",
    """CREATE TABLE calendar_reminders (
    id VARCHAR NOT NULL,
    target_kind VARCHAR NOT NULL,
    target_key VARCHAR NOT NULL,
    when_kind VARCHAR NOT NULL,
    time_of_day VARCHAR,
    at DATETIME,
    channels JSON,
    fire_at DATETIME NOT NULL,
    state VARCHAR NOT NULL,
    late BOOLEAN NOT NULL,
    message TEXT,
    sent_at DATETIME,
    seen BOOLEAN NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_calendar_reminders UNIQUE (target_kind, target_key)
)""",
    """CREATE TABLE calendar_checklists (
    id VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    label VARCHAR,
    steps JSON NOT NULL,
    every VARCHAR NOT NULL,
    day INTEGER NOT NULL,
    due_after_days INTEGER NOT NULL,
    during_freeze BOOLEAN NOT NULL,
    start_on DATE NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE calendar_checklist_runs (
    checklist_id VARCHAR NOT NULL,
    occurrence DATE NOT NULL,
    state VARCHAR NOT NULL,
    task_id VARCHAR,
    PRIMARY KEY (checklist_id, occurrence)
)""",
    """CREATE TABLE calendar_windows (
    id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    starts_at DATETIME,
    ends_at DATETIME,
    start_date DATE,
    end_date DATE,
    change_ref VARCHAR,
    systems JSON NOT NULL,
    applies_to VARCHAR,
    exceptions VARCHAR,
    linked_task_id VARCHAR,
    notes TEXT NOT NULL,
    PRIMARY KEY (id)
)""",
    "CREATE TABLE calendar_oncall (week_start DATE NOT NULL, name VARCHAR NOT NULL, PRIMARY KEY (week_start))",
    """CREATE TABLE calendar_dropped (
    id VARCHAR NOT NULL,
    text TEXT NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    raise NotImplementedError("Calendar's baseline is not reversible")
