"""Security baseline: connections, repos, findings, checks turned off, scans and fix PRs.

Revision ID: s0001
Revises:
"""

from alembic import op

revision = "s0001"
down_revision = None
branch_labels = None
depends_on = None

_SCHEMA = [
    """CREATE TABLE secops_checks_off (
    id VARCHAR NOT NULL,
    check_id VARCHAR NOT NULL,
    repo_id VARCHAR,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (check_id, repo_id)
)""",
    """CREATE TABLE secops_connections (
    id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    base_url VARCHAR,
    token BLOB NOT NULL,
    mode VARCHAR NOT NULL,
    chosen JSON NOT NULL,
    excluded JSON NOT NULL,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    PRIMARY KEY (id)
)""",
    """CREATE TABLE secops_findings (
    id VARCHAR NOT NULL,
    repo_id VARCHAR NOT NULL,
    check_id VARCHAR NOT NULL,
    area VARCHAR NOT NULL,
    system VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    target_kind VARCHAR NOT NULL,
    target JSON NOT NULL,
    path VARCHAR NOT NULL,
    line INTEGER,
    why TEXT NOT NULL,
    evidence TEXT NOT NULL,
    edits JSON NOT NULL,
    steps TEXT NOT NULL,
    status VARCHAR NOT NULL,
    first_seen DATETIME NOT NULL,
    last_seen DATETIME NOT NULL,
    closed_at DATETIME,
    owner VARCHAR,
    due DATE,
    accept_reason TEXT,
    accept_until DATE,
    accepted_by VARCHAR,
    note TEXT,
    PRIMARY KEY (id),
    UNIQUE (repo_id, check_id, path, evidence)
)""",
    """CREATE INDEX ix_secops_findings_repo_id ON secops_findings (repo_id)""",
    """CREATE TABLE secops_fixes (
    id VARCHAR NOT NULL,
    finding_id VARCHAR NOT NULL,
    repo_id VARCHAR NOT NULL,
    head VARCHAR NOT NULL,
    branch VARCHAR NOT NULL,
    title VARCHAR NOT NULL,
    body TEXT NOT NULL,
    files JSON NOT NULL,
    diff TEXT NOT NULL,
    can_write BOOLEAN NOT NULL,
    status VARCHAR NOT NULL,
    number VARCHAR,
    url VARCHAR,
    error TEXT,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    opened_at DATETIME,
    opened_by VARCHAR,
    PRIMARY KEY (id)
)""",
    """CREATE INDEX ix_secops_fixes_finding_id ON secops_fixes (finding_id)""",
    """CREATE TABLE secops_repos (
    id VARCHAR NOT NULL,
    connection_id VARCHAR NOT NULL,
    platform_id VARCHAR NOT NULL,
    full_name VARCHAR NOT NULL,
    default_branch VARCHAR NOT NULL,
    head VARCHAR NOT NULL,
    public BOOLEAN NOT NULL,
    archived BOOLEAN NOT NULL,
    url VARCHAR NOT NULL,
    listed BOOLEAN NOT NULL,
    state VARCHAR NOT NULL,
    note TEXT,
    files_read INTEGER NOT NULL,
    checked_at DATETIME,
    PRIMARY KEY (id),
    UNIQUE (connection_id, platform_id)
)""",
    """CREATE INDEX ix_secops_repos_connection_id ON secops_repos (connection_id)""",
    """CREATE TABLE secops_scans (
    id VARCHAR NOT NULL,
    connection_id VARCHAR NOT NULL,
    repo_id VARCHAR,
    started_at DATETIME NOT NULL,
    started_by VARCHAR NOT NULL,
    finished_at DATETIME,
    state VARCHAR NOT NULL,
    resume_at DATETIME,
    repos_total INTEGER NOT NULL,
    repos_done INTEGER NOT NULL,
    new_findings INTEGER NOT NULL,
    error TEXT,
    PRIMARY KEY (id)
)""",
    """CREATE INDEX ix_secops_scans_connection_id ON secops_scans (connection_id)""",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    for table in (
        "secops_scans",
        "secops_repos",
        "secops_fixes",
        "secops_findings",
        "secops_connections",
        "secops_checks_off",
    ):
        op.execute(f"DROP TABLE {table}")
