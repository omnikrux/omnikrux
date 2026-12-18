"""The Assistant's first tables."""

from alembic import op

revision = "a0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = (
    "assistant_settings", "assistant_usage", "assistant_models", "assistant_providers",
)  # fmt: skip


def upgrade() -> None:
    for statement in (
        """CREATE TABLE assistant_providers (
            id VARCHAR NOT NULL PRIMARY KEY, kind VARCHAR NOT NULL, name VARCHAR NOT NULL,
            base_url VARCHAR NOT NULL, scope VARCHAR NOT NULL, owner VARCHAR, roles JSON,
            key_enc BLOB, key_last4 VARCHAR, local BOOLEAN NOT NULL, on_network BOOLEAN NOT NULL,
            data_allow JSON NOT NULL, mail_consent_by VARCHAR, mail_consent_at DATETIME,
            cap_tokens INTEGER, cap_per VARCHAR NOT NULL, enabled BOOLEAN NOT NULL,
            checked_at DATETIME, check_error VARCHAR, created_at DATETIME NOT NULL,
            created_by VARCHAR NOT NULL)""",
        "CREATE INDEX ix_assistant_providers_owner ON assistant_providers (owner)",
        """CREATE TABLE assistant_models (
            provider_id VARCHAR NOT NULL, model_id VARCHAR NOT NULL, tools VARCHAR NOT NULL,
            context INTEGER, override_tools VARCHAR, override_context INTEGER,
            PRIMARY KEY (provider_id, model_id))""",
        """CREATE TABLE assistant_usage (
            provider_id VARCHAR NOT NULL, person VARCHAR NOT NULL, month VARCHAR NOT NULL,
            tokens INTEGER NOT NULL, estimated INTEGER NOT NULL,
            PRIMARY KEY (provider_id, person, month))""",
        """CREATE TABLE assistant_settings (
            key VARCHAR NOT NULL PRIMARY KEY, value JSON NOT NULL)""",
    ):
        op.execute(statement)


def downgrade() -> None:
    for table in TABLES:
        op.execute(f"DROP TABLE IF EXISTS {table}")
