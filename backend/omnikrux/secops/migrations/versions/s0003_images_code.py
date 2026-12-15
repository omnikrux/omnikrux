"""Security S3: registries, images with their vulnerabilities and packages, SBOMs, image
references in code, signing trust.

Revision ID: s0003
Revises: s0002
"""

from alembic import op

revision = "s0003"
down_revision = "s0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE secops_registries (
    id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    base_url VARCHAR,
    username VARCHAR,
    token BLOB NOT NULL,
    mode VARCHAR NOT NULL,
    chosen JSON NOT NULL,
    excluded JSON NOT NULL,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute(
        """CREATE TABLE secops_images (
    id VARCHAR NOT NULL,
    "key" VARCHAR NOT NULL,
    ident VARCHAR NOT NULL,
    host VARCHAR NOT NULL,
    repository VARCHAR NOT NULL,
    tag VARCHAR,
    digest VARCHAR,
    workloads JSON NOT NULL,
    registry_id VARCHAR,
    pushed DATETIME,
    scanned_at DATETIME,
    db_time DATETIME,
    signature JSON,
    signed_checked DATETIME,
    packages_cut BOOLEAN NOT NULL,
    seen_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE ("key", ident)
)"""
    )
    op.execute('CREATE INDEX ix_secops_images_key ON secops_images ("key")')
    op.execute("CREATE INDEX ix_secops_images_registry_id ON secops_images (registry_id)")
    op.execute(
        """CREATE TABLE secops_image_vulns (
    id VARCHAR NOT NULL,
    image_id VARCHAR NOT NULL,
    vuln_id VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    package VARCHAR NOT NULL,
    installed VARCHAR NOT NULL,
    fixed VARCHAR,
    title TEXT NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_image_vulns_image_id ON secops_image_vulns (image_id)")
    op.execute(
        """CREATE TABLE secops_packages (
    id VARCHAR NOT NULL,
    source_kind VARCHAR NOT NULL,
    source_id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    name_lower VARCHAR NOT NULL,
    version VARCHAR NOT NULL,
    purl VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_packages_source_id ON secops_packages (source_id)")
    op.execute("CREATE INDEX ix_secops_packages_name_lower ON secops_packages (name_lower)")
    op.execute(
        """CREATE TABLE secops_sboms (
    id VARCHAR NOT NULL,
    source_kind VARCHAR NOT NULL,
    source_id VARCHAR NOT NULL,
    body BLOB NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (source_kind, source_id)
)"""
    )
    op.execute(
        """CREATE TABLE secops_image_refs (
    id VARCHAR NOT NULL,
    repo_id VARCHAR NOT NULL,
    path VARCHAR NOT NULL,
    "key" VARCHAR NOT NULL,
    tag VARCHAR NOT NULL,
    old TEXT NOT NULL,
    start INTEGER NOT NULL,
    length INTEGER NOT NULL,
    PRIMARY KEY (id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_image_refs_repo_id ON secops_image_refs (repo_id)")
    op.execute('CREATE INDEX ix_secops_image_refs_key ON secops_image_refs ("key")')
    op.execute(
        """CREATE TABLE secops_signing (
    id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    issuer VARCHAR NOT NULL,
    identity VARCHAR NOT NULL,
    pem TEXT NOT NULL,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    PRIMARY KEY (id)
)"""
    )


def downgrade() -> None:
    for table in ("signing", "image_refs", "sboms", "packages", "image_vulns", "images",
                  "registries"):  # fmt: skip
        op.execute(f"DROP TABLE secops_{table}")
