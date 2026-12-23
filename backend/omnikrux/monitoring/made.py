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
    # An actor can be an email address: only the part before the @ is ever kept.
    return (who.name if who is not None and who.name else "") or actor_of(request).split("@")[0]


async def made(request: Request, kind: str, id: str) -> None:
    """Remember who made it. Never fails the change that was already saved."""
    services: MonitoringServices = request.app.state.monitoring
    values = {"kind": kind, "id": id, "made_by": who_of(request), "made_at": now()}
    try:
        async with services.sessionmaker.begin() as session:
            await session.execute(insert(MadeRow).values(values).prefix_with("OR REPLACE"))
    except Exception:
        log.exception("could not note who made %s %s", kind, id)


class MadeOut(BaseModel):
    made_by: str | None
    made_at: str | None


@router.get("/made/{kind}/{id}")
async def made_of(kind: str, id: str, request: Request) -> MadeOut:
    services: MonitoringServices = request.app.state.monitoring
    async with services.sessionmaker() as session:
        row = await session.get(MadeRow, (kind, id))
    if row is None:
        return MadeOut(made_by=None, made_at=None)
    return MadeOut(made_by=row.made_by, made_at=row.made_at.isoformat())
