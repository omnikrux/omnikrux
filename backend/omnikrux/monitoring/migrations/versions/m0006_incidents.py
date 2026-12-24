"""Incidents: one per firing target (or opened by hand), their timeline, and their settings.

Revision ID: m0006
Revises: m0005
"""

from alembic import op

revision = "m0006"
down_revision = "m0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # No foreign key to rules or targets: an incident outlives them (it copies the names).
    op.execute(
        "CREATE TABLE monitoring_incidents ("
        "id VARCHAR NOT NULL, title VARCHAR NOT NULL, severity VARCHAR NOT NULL, "
        "opened_at DATETIME NOT NULL, taken_by VARCHAR, taken_at DATETIME, "
        "closed_at DATETIME, closed_by VARCHAR, what TEXT, rule_id VARCHAR, target_id VARCHAR, "
        "project_name VARCHAR, by_hand BOOLEAN NOT NULL, holds VARCHAR, seen VARCHAR, "
        "seen_since DATETIME, step INTEGER DEFAULT '0' NOT NULL, next_at DATETIME, "
        "sending INTEGER, tries INTEGER DEFAULT '0' NOT NULL, first_id VARCHAR, "
        "first_name VARCHAR, first_at DATETIME, "
        "PRIMARY KEY (id), CONSTRAINT uq_monitoring_incidents_holds UNIQUE (holds))"
    )
    op.execute("CREATE INDEX ix_monitoring_incidents_closed_at ON monitoring_incidents (closed_at)")
    op.execute(
        "CREATE TABLE monitoring_incident_events ("
        "id INTEGER NOT NULL, incident_id VARCHAR NOT NULL, at DATETIME NOT NULL, "
        "kind VARCHAR NOT NULL, who VARCHAR, text TEXT NOT NULL, PRIMARY KEY (id))"
    )
    op.execute(
        "CREATE INDEX ix_monitoring_incident_events_incident_id "
        "ON monitoring_incident_events (incident_id)"
    )
    op.execute(
        "CREATE TABLE monitoring_incident_settings ("
        "id INTEGER NOT NULL, open_for VARCHAR NOT NULL, channel_id VARCHAR, "
        "wait_minutes INTEGER NOT NULL, everybody BOOLEAN NOT NULL, PRIMARY KEY (id))"
    )


def downgrade() -> None:
    op.drop_table("monitoring_incident_settings")
    op.drop_table("monitoring_incident_events")
    op.drop_table("monitoring_incidents")
