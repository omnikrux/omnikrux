"""The audit feed for the Security app (S6): OmniKrux's audit records, oldest first, for Security
to send to a SIEM. Security reads nothing else from the audit log here."""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from sqlalchemy import select

from omnikrux.audit.models import AuditRecord
from omnikrux.audit.store import STARTED, _stamp, _utc
from omnikrux.joinkey import caller

internal = APIRouter(prefix="/internal", include_in_schema=False)

# A record still running this long has lost its finish (the console stopped): send it as it is.
STILL_RUNNING = timedelta(hours=1)


def _item(row: AuditRecord) -> dict[str, Any]:
    return {
        "id": row.id,
        "at": _stamp(row.started_at),
        "app": row.app,
        "actor": row.actor,
        "action": row.action,
        "target": {
            "cluster_id": row.cluster_id,
            "cluster": row.cluster_name,
            "provider": row.provider,
            "namespace": row.namespace,
            "kind": row.kind,
            "name": row.name,
        },
        "outcome": row.outcome,
        "detail": {
            "message": row.message,
            "finished_at": _stamp(row.finished_at),
            "details": json.loads(row.details) if row.details else None,
        },
    }


@internal.get("/secops/audit")
async def audit_feed(
    request: Request,
    after: int = Query(0, ge=0, lt=2**63),
    limit: int = Query(500, ge=1, le=1000),
) -> dict[str, Any]:
    """Records after id `after`, oldest first. A page stops before a record still running (its
    outcome is not known yet), so a cursor never moves past a record that later finishes. Never
    the diff, the chain hashes or the opener."""
    if caller(request) != "secops":
        raise HTTPException(
            403, {"code": "not_your_app", "message": "Only the Security app asks this."}
        )
    async with request.app.state.sessionmaker() as session:
        rows = (
            await session.scalars(
                select(AuditRecord)
                .where(AuditRecord.id > after)
                .order_by(AuditRecord.id)
                .limit(limit)
            )
        ).all()
    since = datetime.now(UTC) - STILL_RUNNING
    items: list[dict[str, Any]] = []
    for row in rows:
        if row.outcome == STARTED and _utc(row.started_at) > since:
            break
        items.append(_item(row))
    return {"items": items, "next_after": items[-1]["id"] if items else after}
