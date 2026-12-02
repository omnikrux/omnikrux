"""Hub baseline: clusters, cloud accounts, discovery and the audit log.

Revision ID: h0001
Revises:
"""

from alembic import op

revision = "h0001"
down_revision = None
branch_labels = None
depends_on = None

# The tables exactly as the single-image chain left them at 0013 (migrate-from-single copies
# rows between the two, column for column).
_SCHEMA = [
    """CREATE TABLE "clusters" (
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    context_name VARCHAR NOT NULL,
    server VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    region VARCHAR,
    environment VARCHAR NOT NULL,
    kubeconfig_encrypted BLOB NOT NULL,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    original_server VARCHAR, cloud_account_id VARCHAR, cloud_resource_id VARCHAR, cloud_details TEXT, kubernetes_version VARCHAR, node_pools TEXT, node_count INTEGER, cloud_missing_since DATETIME,
    PRIMARY KEY (id),
    CONSTRAINT uq_clusters_source_context_name UNIQUE (source, context_name)
)""",
    """CREATE TABLE audit (
    id INTEGER NOT NULL,
    started_at DATETIME NOT NULL,
    finished_at DATETIME,
    actor VARCHAR NOT NULL,
    action VARCHAR NOT NULL,
    cluster_id VARCHAR NOT NULL,
    cluster_name VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    namespace VARCHAR,
    kind VARCHAR NOT NULL,
    name VARCHAR,
    outcome VARCHAR NOT NULL,
    message TEXT,
    diff TEXT,
    details TEXT, app VARCHAR DEFAULT 'kubernetes' NOT NULL,
    PRIMARY KEY (id)
)""",
    "CREATE INDEX ix_audit_started_at ON audit (started_at)",
    "CREATE INDEX ix_audit_cluster_id ON audit (cluster_id)",
    """CREATE TABLE cloud_accounts (
    id VARCHAR NOT NULL,
    provider VARCHAR NOT NULL,
    source VARCHAR NOT NULL,
    scope VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    principal VARCHAR NOT NULL,
    settings TEXT NOT NULL,
    secret_encrypted BLOB,
    created_at DATETIME NOT NULL,
    updated_at DATETIME NOT NULL,
    checked_at DATETIME,
    check_ok BOOLEAN,
    check_message TEXT,
    problems TEXT,
    PRIMARY KEY (id),
    CONSTRAINT uq_cloud_accounts_provider_scope UNIQUE (provider, scope)
)""",
    """CREATE TABLE cloud_discovered (
    id VARCHAR NOT NULL,
    account_id VARCHAR NOT NULL,
    resource_id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    region VARCHAR NOT NULL,
    kubernetes_version VARCHAR,
    node_pools TEXT NOT NULL,
    node_count INTEGER,
    tags TEXT NOT NULL,
    environment VARCHAR NOT NULL,
    private BOOLEAN NOT NULL,
    why_not TEXT,
    details TEXT NOT NULL,
    state VARCHAR NOT NULL,
    cluster_id VARCHAR,
    first_seen DATETIME NOT NULL,
    last_seen DATETIME NOT NULL,
    missing_since DATETIME,
    PRIMARY KEY (id),
    CONSTRAINT uq_cloud_discovered_account_resource UNIQUE (account_id, resource_id)
)""",
    "CREATE INDEX ix_cloud_discovered_account_id ON cloud_discovered (account_id)",
]


def upgrade() -> None:
    for statement in _SCHEMA:
        op.execute(statement)


def downgrade() -> None:
    op.drop_table("cloud_discovered")
    op.drop_table("cloud_accounts")
    op.drop_table("audit")
    op.drop_table("clusters")
