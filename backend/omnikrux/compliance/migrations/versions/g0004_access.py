"""Access area: the latest read and cluster prefixes, links, access reviews and their items.

Revision ID: g0004
Revises: g0003
"""

from alembic import op

revision = "g0004"
down_revision = "g0003"
branch_labels = None
depends_on = None

_TABLES = {
    "compliance_access_state": """
    key VARCHAR NOT NULL,
    value JSON NOT NULL,
    at DATETIME NOT NULL,
    by VARCHAR NOT NULL,
    PRIMARY KEY (key)""",
    "compliance_access_links": """
    area VARCHAR NOT NULL,
    subject VARCHAR NOT NULL,
    person VARCHAR,
    service BOOLEAN NOT NULL,
    owner VARCHAR,
    reason TEXT NOT NULL,
    at DATETIME NOT NULL,
    by VARCHAR NOT NULL,
    PRIMARY KEY (area, subject)""",
    "compliance_reviews": """
    id VARCHAR NOT NULL,
    area VARCHAR NOT NULL,
    area_name VARCHAR NOT NULL,
    reviewer VARCHAR NOT NULL,
    started_at DATETIME NOT NULL,
    started_by VARCHAR NOT NULL,
    closed_at DATETIME,
    cancelled BOOLEAN NOT NULL,
    PRIMARY KEY (id)""",
    "compliance_review_items": """
    review_id VARCHAR NOT NULL,
    key VARCHAR NOT NULL,
    row JSON NOT NULL,
    decision VARCHAR,
    reason TEXT,
    decided_at DATETIME,
    decided_by VARCHAR,
    gone_at DATETIME,
    PRIMARY KEY (review_id, key)""",
}


def upgrade() -> None:
    for name, columns in _TABLES.items():
        op.execute(f"CREATE TABLE {name} ({columns}\n)")


def downgrade() -> None:
    for name in _TABLES:
        op.execute(f"DROP TABLE {name}")
