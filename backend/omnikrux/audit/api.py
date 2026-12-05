"""GET /api/audit: the audit log, newest first."""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request

from omnikrux.audit.store import AuditLog, AuditPage

log = logging.getLogger(__name__)

router = APIRouter()

MAX_LIMIT = 500


@router.get("/api/audit/size")
async def audit_size(request: Request) -> dict[str, int]:
    """How much the log holds, and how long it keeps finished records (0: for ever)."""
    audit: AuditLog = request.app.state.audit
    try:
        size = await audit.size()
    except Exception as exc:
        log.warning("Could not read the audit log size (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="The audit log size can't be read right now. Try again."
        ) from exc
    return size | {"keep_days": request.app.state.settings.audit_keep_days}


@router.get("/api/audit/clusters")
async def audit_clusters(request: Request) -> list[dict[str, str]]:
    """The audit page's cluster filter: clusters that only appear in records are listed too."""
    audit: AuditLog = request.app.state.audit
    try:
        return await audit.clusters()
    except Exception as exc:
        log.warning("Could not read the audit clusters (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="The audit log can't be read right now. Try again."
        ) from exc


@router.get("/api/audit")
async def audit_records(
    request: Request,
    cluster: str | None = None,
    action: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    outcome: Literal["failed"] | None = None,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> AuditPage:
    audit: AuditLog = request.app.state.audit
    try:
        return await audit.list(
            cluster_id=cluster or None,
            action=action or None,
            text=q,
            outcome=outcome,
            before=before,
            limit=limit,
        )
    except Exception as exc:
        log.warning("Could not read the audit log (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="The audit log can't be read right now. Try again."
        ) from exc
