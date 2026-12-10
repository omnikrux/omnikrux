"""Where code and state live: a write login per account, a Git repo per account, a state place
per environment and the state moves between places.

Revision ID: i0011
Revises: i0010
"""

from alembic import op

revision = "i0011"
down_revision = "i0010"
branch_labels = None
depends_on = None

_SCHEMA = [
    "ALTER TABLE infra_accounts ADD COLUMN write_login_id VARCHAR",
    "ALTER TABLE infra_environments ADD COLUMN place JSON",
    "ALTER TABLE infra_environments ADD COLUMN state_key BLOB",
    "ALTER TABLE infra_environments ADD COLUMN incoming JSON NOT NULL DEFAULT '[]'",
    """CREATE TABLE infra_repos (
    account_id VARCHAR NOT NULL,
    url VARCHAR NOT NULL,
    branch VARCHAR NOT NULL,
    folder VARCHAR NOT NULL,
    token BLOB,
    connected_at DATETIME NOT NULL,
    last_pull_at DATETIME,
    seen VARCHAR,
    last_commit JSON,
    error JSON,
    PRIMARY KEY (account_id)
)""",
    """CREATE TABLE infra_place_moves (
    id VARCHAR NOT NULL,
    environment_id VARCHAR NOT NULL,
    source JSON NOT NULL,
    target JSON NOT NULL,
    checks JSON NOT NULL,
    status VARCHAR NOT NULL,
    error JSON,
    actor VARCHAR NOT NULL,
    created_at DATETIME NOT NULL,
    finished_at DATETIME,
    PRIMARY KEY (id)
)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    if (
        op.get_bind()
        .exec_driver_sql("SELECT 1 FROM infra_environments WHERE place IS NOT NULL")
        .first()
    ):  # its key goes with the column: that state could never be read again
        raise RuntimeError("Move every state back into OmniKrux first.")
    for table in ("infra_place_moves", "infra_repos"):
        op.execute(f"DROP TABLE {table}")
    for column in ("incoming", "state_key", "place"):
        op.execute(f"ALTER TABLE infra_environments DROP COLUMN {column}")
    op.execute("ALTER TABLE infra_accounts DROP COLUMN write_login_id")
