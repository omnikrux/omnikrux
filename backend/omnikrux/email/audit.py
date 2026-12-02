"""Audit records for Email changes: written before the change, never holding mail content."""

from fastapi import HTTPException, Request

from omnikrux.audit.store import Action, AppAuditEntry, AuditUnavailable, actor_of

__all__ = ["AuditUnavailable", "begin", "finish", "finish_state", "record"]


async def record(
    state, actor: str, action: Action, kind: str, name: str | None, details: dict | None
) -> int:
    """The `started` record's id. Raises `AuditUnavailable` when the hub cannot write it, and
    then the change must not happen. `details` name the account and give counts, never
    subjects, bodies or attachment names."""
    return await state.audit.begin_app(
        AppAuditEntry(
            actor=actor, app="email", action=action, kind=kind, name=name, details=details
        )
    )


async def finish_state(state, record_id: int, ok: bool, message: str | None = None) -> None:
    await state.audit.finish(record_id, "succeeded" if ok else "failed", message)


async def begin(
    request: Request, action: Action, kind: str, name: str | None, details: dict | None
) -> int:
    try:
        return await record(request.app.state, actor_of(request), action, kind, name, details)
    except AuditUnavailable:
        raise HTTPException(
            503,
            {
                "code": "audit_unavailable",
                "message": "Nothing was changed: OmniKrux could not write the audit record.",
            },
        ) from None


async def finish(request: Request, record_id: int, ok: bool, message: str | None = None) -> None:
    await finish_state(request.app.state, record_id, ok, message)
