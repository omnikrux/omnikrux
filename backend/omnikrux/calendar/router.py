"""Every route under /api/calendar. The feature routers' routes are added here."""

from fastapi import APIRouter, Depends

from omnikrux.calendar import (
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

router = APIRouter(prefix="/api/calendar", dependencies=[Depends(refuse_cross_origin)])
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
