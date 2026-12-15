"""Security S2: run summaries, parts not checked, the run read-until mark, a place for findings.

Revision ID: s0002
Revises: s0001
"""

from alembic import op

revision = "s0002"
down_revision = "s0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE secops_repos ADD COLUMN runs_until DATETIME")
    op.execute("ALTER TABLE secops_findings ADD COLUMN place VARCHAR NOT NULL DEFAULT ''")
    op.execute(
        """CREATE TABLE secops_runs (
    id VARCHAR NOT NULL,
    repo_id VARCHAR NOT NULL,
    run_id VARCHAR NOT NULL,
    pipeline VARCHAR NOT NULL,
    "commit" VARCHAR NOT NULL,
    branch VARCHAR NOT NULL,
    event VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    created DATETIME NOT NULL,
    finished DATETIME,
    jobs JSON NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (repo_id, run_id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_runs_repo_id ON secops_runs (repo_id)")
    op.execute(
        """CREATE TABLE secops_gaps (
    id VARCHAR NOT NULL,
    connection_id VARCHAR NOT NULL,
    repo_id VARCHAR,
    org VARCHAR,
    field VARCHAR NOT NULL,
    need VARCHAR NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_gaps_connection_id ON secops_gaps (connection_id)")
    op.execute("CREATE INDEX ix_secops_gaps_repo_id ON secops_gaps (repo_id)")


def downgrade() -> None:
    op.execute("DROP TABLE secops_gaps")
    op.execute("DROP TABLE secops_runs")
    op.execute("ALTER TABLE secops_findings DROP COLUMN place")
    op.execute("ALTER TABLE secops_repos DROP COLUMN runs_until")
