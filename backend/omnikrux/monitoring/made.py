"""Who made a thing in Monitoring: written when a person creates it, read by its own page."""

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy.dialects.sqlite import insert

from omnikrux.audit.store import actor_of
from omnikrux.monitoring.models import MadeRow, now
from omnikrux.monitoring.services import MonitoringServices
from omnikrux.security.identity import identity_of

log = logging.getLogger(__name__)
router = APIRouter()


def who_of(request: Request) -> str:
    """The signed-in person's name (never their email), else what the audit log calls them."""
    who = identity_of(request)
    # A name can fall back to an email address, and so can an actor: only the part before the @ is kept.
    return ((who.name if who is not None else "") or actor_of(request)).split("@")[0]


# The note of something OmniKrux made by itself, with no person behind it.
AUTOMATIC = "\x00automatic"


async def made(request: Request, kind: str, id: str) -> None:
    """Remember who made it. Never fails the change that was already saved."""
    await note_made(request.app.state.monitoring, kind, id, who_of(request))


async def note_made(services: MonitoringServices, kind: str, id: str, who: str) -> None:
    """The same for work with no request (an install, a sync): `who` is a name or `AUTOMATIC`."""
    who = who if who == AUTOMATIC else who.split("@")[0]
    values = {"kind": kind, "id": id, "made_by": who, "made_at": now()}
    try:
        async with services.sessionmaker.begin() as session:
            await session.execute(insert(MadeRow).values(values).prefix_with("OR REPLACE"))
    except Exception:
        log.exception("could not note who made %s %s", kind, id)


class MadeOut(BaseModel):
    made_by: str | None
    made_at: str | None
    automatic: bool = False


@router.get("/made/{kind}/{id}")
async def made_of(kind: str, id: str, request: Request) -> MadeOut:
    services: MonitoringServices = request.app.state.monitoring
    async with services.sessionmaker() as session:
        row = await session.get(MadeRow, (kind, id))
    if row is None:
        return MadeOut(made_by=None, made_at=None)
    if row.made_by == AUTOMATIC:
        return MadeOut(made_by=None, made_at=row.made_at.isoformat(), automatic=True)
    return MadeOut(made_by=row.made_by, made_at=row.made_at.isoformat())
