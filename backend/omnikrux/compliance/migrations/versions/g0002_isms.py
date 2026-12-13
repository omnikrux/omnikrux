"""ISMS core: records, policies and their versions, acceptances, uploaded evidence.

Revision ID: g0002
Revises: g0001
"""

from alembic import op

revision = "g0002"
down_revision = "g0001"
branch_labels = None
depends_on = None

_TABLES = {
    "compliance_records": """
    id VARCHAR NOT NULL,
    kind VARCHAR NOT NULL,
    fields JSON NOT NULL,
    created_at DATETIME NOT NULL,
    created_by VARCHAR NOT NULL,
    updated_at DATETIME NOT NULL,
    updated_by VARCHAR NOT NULL,
    PRIMARY KEY (id)""",
    "compliance_policies": """
    id VARCHAR NOT NULL,
    draft TEXT NOT NULL,
    owner VARCHAR,
    review_due DATE,
    updated_at DATETIME NOT NULL,
    updated_by VARCHAR NOT NULL,
    PRIMARY KEY (id)""",
    "compliance_policy_versions": """
    policy_id VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    body TEXT NOT NULL,
    published_at DATETIME NOT NULL,
    published_by VARCHAR NOT NULL,
    PRIMARY KEY (policy_id, version)""",
    "compliance_acks": """
    item VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    person_id VARCHAR NOT NULL,
    person VARCHAR NOT NULL,
    at DATETIME NOT NULL,
    PRIMARY KEY (item, version, person_id)""",
    "compliance_evidence": """
    id VARCHAR NOT NULL,
    name VARCHAR NOT NULL,
    size INTEGER NOT NULL,
    sha256 VARCHAR NOT NULL,
    controls JSON NOT NULL,
    note TEXT,
    evidence_date DATE NOT NULL,
    added_at DATETIME NOT NULL,
    added_by VARCHAR NOT NULL,
    data BLOB NOT NULL,
    PRIMARY KEY (id)""",
}


def upgrade() -> None:
    for name, columns in _TABLES.items():
        op.execute(f"CREATE TABLE {name} ({columns}\n)")


def downgrade() -> None:
    for name in _TABLES:
        op.execute(f"DROP TABLE {name}")
