"""Security S5c: exploit data (KEV, EPSS), what entry points are made of, public on purpose.

Revision ID: s0005
Revises: s0004
"""

from alembic import op

revision = "s0005"
down_revision = "s0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """CREATE TABLE secops_exploit_meta (
    id INTEGER NOT NULL,
    loaded_at DATETIME,
    kev_date VARCHAR,
    epss_date VARCHAR,
    error TEXT,
    PRIMARY KEY (id)
)"""
    )
    op.execute("CREATE TABLE secops_kev (cve VARCHAR NOT NULL, PRIMARY KEY (cve))")
    op.execute(
        "CREATE TABLE secops_epss (cve VARCHAR NOT NULL, score FLOAT NOT NULL, PRIMARY KEY (cve))"
    )
    op.execute(
        """CREATE TABLE secops_exposure_objs (
    id VARCHAR NOT NULL,
    place VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    namespace VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    path VARCHAR NOT NULL,
    line INTEGER,
    data JSON NOT NULL,
    managed JSON,
    PRIMARY KEY (id)
)"""
    )
    op.execute("CREATE INDEX ix_secops_exposure_objs_place ON secops_exposure_objs (place)")
    op.execute(
        """CREATE TABLE secops_exposure_sources (
    place VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    read BOOLEAN NOT NULL,
    reason TEXT,
    read_at DATETIME,
    PRIMARY KEY (place)
)"""
    )
    op.execute(
        """CREATE TABLE secops_exposure_public (
    entry_id VARCHAR NOT NULL,
    reason TEXT NOT NULL,
    by VARCHAR NOT NULL,
    at DATETIME NOT NULL,
    PRIMARY KEY (entry_id)
)"""
    )


def downgrade() -> None:
    for table in ("public", "sources", "objs"):
        op.execute(f"DROP TABLE secops_exposure_{table}")
    for table in ("epss", "kev", "exploit_meta"):
        op.execute(f"DROP TABLE secops_{table}")
