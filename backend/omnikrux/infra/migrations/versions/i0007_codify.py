"""Write the code: runs, guided questions, each environment's written code and each member's
exception reason and block address.

Revision ID: i0007
Revises: i0006
"""

from alembic import op

revision = "i0007"
down_revision = "i0006"
branch_labels = None
depends_on = None

_SCHEMA = [
    "ALTER TABLE infra_state_members ADD COLUMN exception_reason TEXT",
    "ALTER TABLE infra_state_members ADD COLUMN address VARCHAR",
    "ALTER TABLE infra_environments ADD COLUMN code JSON",
    """CREATE TABLE infra_codify_runs (
    id VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    actor VARCHAR NOT NULL,
    cancel BOOLEAN NOT NULL,
    states JSON NOT NULL,
    planned_at DATETIME,
    created_at DATETIME NOT NULL,
    finished_at DATETIME,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE infra_questions (
    id VARCHAR NOT NULL,
    state_id VARCHAR NOT NULL,
    resource_id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    path VARCHAR,
    label VARCHAR NOT NULL,
    message TEXT NOT NULL,
    choices JSON NOT NULL,
    suggested VARCHAR NOT NULL,
    answer JSON,
    created_at DATETIME NOT NULL,
    answered_at DATETIME,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_infra_questions_resource ON infra_questions (resource_id)",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in ("infra_questions", "infra_codify_runs"):
        op.execute(f"DROP TABLE {table}")
    for table, column in (("infra_environments", "code"), ("infra_state_members", "address"),
                          ("infra_state_members", "exception_reason")):  # fmt: skip
        op.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
