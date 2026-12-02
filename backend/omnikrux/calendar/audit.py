"""Audit records for changes to Calendar's own data and to events at the providers: written
before the change is made ("no audit, no change") and finished once it is known how it ended.
`details` never hold notes, descriptions or steps."""

from typing import Literal

from fastapi import Request

from omnikrux.audit.store import (
    Action,
    AppAuditEntry,
    AuditUnavailable,
    actor_of,
    no_audit_message,
)
from omnikrux.calendar.web import fail

CalendarKind = Literal[
    "event", "task", "note", "reminder", "checklist", "window", "freeze", "oncall", "zone"
]


async def begin_as(
    audit,
    actor: str,
    action: Action,
    kind: CalendarKind,
    name: str,
    details: dict | None = None,
) -> int:
    """Raises `AuditUnavailable` when the hub can't write the record."""
    return await audit.begin_app(
        AppAuditEntry(
            actor=actor, app="calendar", action=action, kind=kind, name=name, details=details
        )
    )


async def begin_change(
    request: Request,
    action: Action,
    kind: CalendarKind,
    name: str,
    details: dict | None = None,
) -> int:
    """The `started` record's id; 503 (nothing changes) when it can't be written."""
    try:
        return await begin_as(
            request.app.state.audit, actor_of(request), action, kind, name, details
        )
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None


async def finish_change(
    request: Request, record_id: int, ok: bool, message: str | None = None
) -> None:
    """Record how the change ended. Never raises (the audit client logs its own failures)."""
    await request.app.state.audit.finish(record_id, "succeeded" if ok else "failed", message)
