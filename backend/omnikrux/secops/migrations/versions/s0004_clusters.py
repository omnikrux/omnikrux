"""Security S4: cluster summaries, Kyverno dry runs and Turn on pull requests, the objects a
repo's files declare.

Revision ID: s0004
Revises: s0003
"""

from alembic import op

revision = "s0004"
down_revision = "s0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE secops_clusters (
    cluster_id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    environment VARCHAR NOT NULL,
    read_at DATETIME NOT NULL,
    installed JSON NOT NULL,
    cis JSON NOT NULL,
    policies JSON NOT NULL,
    notes JSON NOT NULL,
    error TEXT,
    PRIMARY KEY (cluster_id)
)"""
    )
    op.execute(
        """CREATE TABLE secops_kyverno_results (
    id VARCHAR NOT NULL,
    policy VARCHAR NOT NULL,
    place VARCHAR NOT NULL,
    would_fail INTEGER NOT NULL,
    resources JSON NOT NULL,
    checked_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (policy, place)
)"""
    )
    op.execute("CREATE INDEX ix_secops_kyverno_results_place ON secops_kyverno_results (place)")
    op.execute(
        """CREATE TABLE secops_kyverno_prs (
    id VARCHAR NOT NULL,
    policy VARCHAR NOT NULL,
    repo_id VARCHAR NOT NULL,
    path VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    mode VARCHAR NOT NULL,
    number VARCHAR NOT NULL,
    url VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_kyverno_prs_policy ON secops_kyverno_prs (policy)")
    op.execute("CREATE INDEX ix_secops_kyverno_prs_repo_id ON secops_kyverno_prs (repo_id)")
    op.execute(
        """CREATE TABLE secops_repo_objects (
    id VARCHAR NOT NULL,
    repo_id VARCHAR NOT NULL,
    path VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    namespace VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    mode VARCHAR NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_repo_objects_repo_id ON secops_repo_objects (repo_id)")


def downgrade() -> None:
    for table in ("repo_objects", "kyverno_prs", "kyverno_results"):
        op.execute(f"DROP TABLE secops_{table}")
    op.execute("DROP TABLE secops_clusters")
