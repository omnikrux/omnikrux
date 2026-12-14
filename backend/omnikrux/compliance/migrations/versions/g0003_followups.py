"""Company policies, task reminders.

Revision ID: g0003
Revises: g0002
"""

from alembic import op

revision = "g0003"
down_revision = "g0002"
branch_labels = None
depends_on = None

# A company's own policy is a policy row with a title and controls; a library one has neither.
_COLUMNS = {
    "compliance_policies": ("title VARCHAR", "controls JSON"),
    "compliance_tasks": ("reminded_at DATETIME",),
}


def upgrade() -> None:
    for table, columns in _COLUMNS.items():
        for column in columns:
            op.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
    op.execute(
        "CREATE TABLE compliance_reminders (\n    key VARCHAR NOT NULL,\n"
        "    sent_at DATETIME NOT NULL,\n    PRIMARY KEY (key)\n)"
    )


def downgrade() -> None:
    op.execute("DROP TABLE compliance_reminders")
    for table, columns in _COLUMNS.items():
        for column in columns:
            op.execute(f"ALTER TABLE {table} DROP COLUMN {column.split()[0]}")
