"""Alert instances are identified by their series, not by the rule's name or severity.

Revision ID: m0005
Revises: m0004
"""

import hashlib
import json

from alembic import op
from sqlalchemy import text

revision = "m0005"
down_revision = "m0004"
branch_labels = None
depends_on = None

# Copied from alerts/evaluate.py on purpose: a migration must not change when that code does.
RULE_LABELS = ("alertname", "severity", "project", "omnikrux_rule")


def _series_id(labels: dict) -> str:
    pairs = sorted((str(k), str(v)) for k, v in labels.items() if k not in RULE_LABELS)
    body = json.dumps(pairs, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(
        # Only what OmniKrux checks: a tool's rows keep the id the tool reader computes.
        text(
            "SELECT target_id, fingerprint, labels FROM monitoring_alert_instances "
            "WHERE target_id IN (SELECT id FROM monitoring_alert_targets WHERE engine = 'omnikrux')"
        )
    ).fetchall()
    for target_id, old, raw in rows:
        try:
            new = _series_id(json.loads(raw))
        except (ValueError, TypeError, AttributeError):
            continue  # an unreadable row keeps the id it has
        if new != old:
            # OR IGNORE: should two rows of one target meet at the same id, both stay as they are.
            conn.execute(
                text(
                    "UPDATE OR IGNORE monitoring_alert_instances SET fingerprint = :new "
                    "WHERE target_id = :t AND fingerprint = :old"
                ),
                {"new": new, "t": target_id, "old": old},
            )


def downgrade() -> None:
    pass  # the old ids would not match what the old engine computes; the next check rewrites them
