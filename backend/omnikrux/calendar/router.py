"""Every route under /api/calendar. The feature routers' routes are added here."""

from fastapi import APIRouter, Depends

from omnikrux.calendar import (
    assistant_pack,
    checklists,
    columns,
    events,
    invites,
    notes,
    oncall,
    reminders,
    status,
    tasks,
    windows,
    zones,
)
from omnikrux.calendar.web import refuse_cross_origin
from omnikrux.security.identity import role_check

# Viewer sees, Operator changes events and tasks, Admin changes the app's settings page
ROLES = role_check(
    "calendar",
    reads=frozenset(
        {
            "/api/calendar/guests/suggest",
            "/api/calendar/reminders/check",
            "/api/calendar/reminders/{reminder_id}/seen",
        }
    ),
    admin=frozenset({"/api/calendar/zone", "/api/calendar/invite-calendar"}),
)
router = APIRouter(
    prefix="/api/calendar", dependencies=[Depends(refuse_cross_origin), Depends(ROLES)]
)
router.include_router(assistant_pack.router)
router.include_router(zones.router)
router.include_router(events.router)
router.include_router(columns.router)
router.include_router(tasks.router)
router.include_router(notes.router)
router.include_router(reminders.router)
router.include_router(checklists.router)
router.include_router(windows.router)
router.include_router(oncall.router)
router.include_router(status.router)
router.include_router(invites.router)
