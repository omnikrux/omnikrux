"""Audit records for Email changes: written before the change, never holding mail content."""

from fastapi import HTTPException, Request

from omnikrux.audit.store import Action, AppAuditEntry, AuditUnavailable, actor_of


async def begin(
    request: Request, action: Action, kind: str, name: str | None, details: dict
) -> int:
    """The `started` record's id; 503 (nothing changes) when the hub cannot write it. `details`
    name the account and give counts, never subjects, bodies or attachment names."""
    try:
        return await request.app.state.audit.begin_app(
            AppAuditEntry(
                actor=actor_of(request),
                app="email",
                action=action,
                kind=kind,
                name=name,
                details=details,
            )
        )
    except AuditUnavailable:
        raise HTTPException(
            503,
            {
                "code": "audit_unavailable",
                "message": "Nothing was changed: OmniKrux could not write the audit record.",
            },
        ) from None


async def finish(request: Request, record_id: int, ok: bool, message: str | None = None) -> None:
    await request.app.state.audit.finish(record_id, "succeeded" if ok else "failed", message)
