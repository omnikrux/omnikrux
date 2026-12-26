"""Every route under /api/calendar. The feature routers' routes are added here."""

from fastapi import APIRouter, Depends

from omnikrux.calendar import (
    assistant_pack,
    assistant_plan,
    busy,
    checklists,
    columns,
    events,
    invites,
    key_dates,
    links,
    notes,
    oncall,
    reminders,
    status,
    tasks,
    time_off,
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
            "/api/calendar/find-time",
            "/api/calendar/reminders/check",
            "/api/calendar/reminders/{reminder_id}/seen",
            # a person's own days off, and the answer to a request: `time_off` checks whose
            "/api/calendar/pto",
            "/api/calendar/pto/plan",
            "/api/calendar/pto/{pto_id}",
            "/api/calendar/pto/{pto_id}/plan",
            "/api/calendar/pto/{pto_id}/decide",
            # a person's own phone link; a board link needs Admin, which `links` checks
            "/api/calendar/links",
            "/api/calendar/links/{link_id}",
        }
    ),
    admin=frozenset(
        {
            "/api/calendar/zone",
            "/api/calendar/invite-calendar",
            "/api/calendar/people/{person_id}/time-off",
        }
    ),
)
router = APIRouter(
    prefix="/api/calendar", dependencies=[Depends(refuse_cross_origin), Depends(ROLES)]
)
router.include_router(assistant_pack.router)
# Added to this router itself, not included: an included router is one opaque entry, and the hub
# can only let the assistant reach a plan step it finds by its full path.
for plan_route in assistant_plan.router.routes:
    router.add_api_route(plan_route.path, plan_route.endpoint, methods=sorted(plan_route.methods))
router.include_router(zones.router)
router.include_router(events.router)
router.include_router(busy.router)
router.include_router(columns.router)
router.include_router(tasks.router)
router.include_router(notes.router)
router.include_router(reminders.router)
router.include_router(checklists.router)
router.include_router(windows.router)
router.include_router(oncall.router)
router.include_router(time_off.router)
router.include_router(status.router)
router.include_router(invites.router)
router.include_router(key_dates.router)
router.include_router(links.router)
