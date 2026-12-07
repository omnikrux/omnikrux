"""Cloud baseline: every infra_* table.

Revision ID: i0001
Revises:
"""

from alembic import op

revision = "i0001"
down_revision = None
branch_labels = None
depends_on = None

_SCHEMA = [
    """CREATE TABLE infra_accounts (
    id VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    scopes INTEGER NOT NULL,
    resources INTEGER NOT NULL,
    updated_at DATETIME,
    tried_at DATETIME,
    error JSON,
    notices JSON NOT NULL,
    problems JSON NOT NULL,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE infra_resources (
    id VARCHAR NOT NULL,
    account_id VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    native_id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    type VARCHAR NOT NULL,
    kind VARCHAR,
    scope VARCHAR NOT NULL,
    region VARCHAR,
    state VARCHAR,
    tags JSON NOT NULL,
    ips JSON NOT NULL,
    facts JSON NOT NULL,
    created_at DATETIME,
    first_seen DATETIME NOT NULL,
    last_seen DATETIME NOT NULL,
    service VARCHAR,
    environment VARCHAR,
    team VARCHAR,
    looks VARCHAR NOT NULL,
    search_text TEXT NOT NULL,
    tags_text TEXT NOT NULL,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_infra_resources_account ON infra_resources (account_id)",
    "CREATE INDEX ix_infra_resources_service ON infra_resources (service, environment)",
    """CREATE TABLE infra_details (
    resource_id VARCHAR NOT NULL,
    fields JSON NOT NULL,
    sections JSON NOT NULL,
    rich BOOLEAN NOT NULL,
    fetched_at DATETIME NOT NULL,
    PRIMARY KEY (resource_id)
)""",
    """CREATE TABLE infra_changes (
    id INTEGER NOT NULL,
    at DATETIME NOT NULL,
    change VARCHAR NOT NULL,
    resource_id VARCHAR,
    account_id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    kind VARCHAR,
    provider VARCHAR NOT NULL,
    before VARCHAR,
    after VARCHAR,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE infra_groups (
    service VARCHAR NOT NULL,
    environment VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    resources INTEGER NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (service, environment)
)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    raise NotImplementedError("Cloud's baseline is not reversible")
