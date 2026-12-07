"""Cloud build: environments with their encrypted state, plans and generated secrets.

Revision ID: i0003
Revises: i0002
"""

from alembic import op

revision = "i0003"
down_revision = "i0002"
branch_labels = None
depends_on = None

_SCHEMA = [
    """CREATE TABLE infra_environments (
    id VARCHAR NOT NULL,
    service VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    region VARCHAR,
    protected BOOLEAN NOT NULL,
    account_ids JSON NOT NULL,
    definitions JSON NOT NULL,
    applied JSON,
    state BLOB,
    lock_file TEXT,
    adopted_from JSON,
    last_apply_at DATETIME,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_infra_environments_name UNIQUE (service, name)
)""",
    """CREATE TABLE infra_plans (
    id VARCHAR NOT NULL,
    environment_id VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    definitions JSON NOT NULL,
    code JSON NOT NULL,
    changes JSON NOT NULL,
    destructive BOOLEAN NOT NULL,
    adopt BOOLEAN NOT NULL,
    live JSON NOT NULL,
    planfile BLOB,
    output JSON NOT NULL,
    error JSON,
    audit_id INTEGER,
    apply_at DATETIME,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_infra_plans_environment ON infra_plans (environment_id, created_at)",
    """CREATE TABLE infra_secrets (
    id VARCHAR NOT NULL,
    environment_id VARCHAR NOT NULL,
    variable VARCHAR NOT NULL,
    value BLOB NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_infra_secrets_variable UNIQUE (environment_id, variable)
)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in ("infra_secrets", "infra_plans", "infra_environments"):
        op.execute(f"DROP TABLE {table}")
