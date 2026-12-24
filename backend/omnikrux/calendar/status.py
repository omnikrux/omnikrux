"""What Calendar tells the user it did on its own: things dropped with an account, and
reminders that failed."""

from datetime import datetime

from fastapi import APIRouter, Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.calendar.models import Dropped, Reminder, Task, Window, utc
from omnikrux.calendar.providers import ProviderError
from omnikrux.calendar.web import Session, new_id
from omnikrux.calendar.zones import get_zone
from omnikrux.security.identity import identity_of

router = APIRouter()


async def add_dropped(session: AsyncSession, text: str) -> None:
    session.add(Dropped(id=new_id("d"), text=text))


async def title_of(session: AsyncSession, kind: str, key: str) -> str:
    """A reminder's target in words: its task or window title, or "Event reminder"."""
    row = await session.get(Task if kind == "task" else Window, key) if kind != "event" else None
    return row.title if row is not None else "Event reminder"


def iso(moment: datetime | None) -> str | None:
    moment = utc(moment)
    return moment.isoformat().replace("+00:00", "Z") if moment else None


@router.get("/status")
async def status(request: Request, session: Session) -> dict:
    dropped = (await session.scalars(select(Dropped).order_by(Dropped.created_at))).all()
    failed = (
        await session.scalars(
            select(Reminder).where(Reminder.state == "failed", Reminder.seen.is_(False))
        )
    ).all()
    if any(r.target_kind == "event" for r in failed):
        # only events of accounts this person may use; an unreadable list shows none of them
        try:
            accounts = await request.app.state.events.accounts.list(identity_of(request))
        except ProviderError:
            accounts = []
        mine = {a["id"] for a in accounts}
        failed = [
            r for r in failed if r.target_kind != "event" or r.target_key.partition("/")[0] in mine
        ]
    return {
        "zone": (await get_zone(session)).key,
        "dropped": [{"id": d.id, "text": d.text, "created_at": iso(d.created_at)} for d in dropped],
        "reminder_problems": [
            {
                "id": r.id,
                "target_kind": r.target_kind,
                "target_key": r.target_key,
                "title": await title_of(session, r.target_kind, r.target_key),
                "fire_at": iso(r.fire_at),
                "message": r.message,
            }
            for r in failed
        ],
    }


@router.delete("/status/dropped/{dropped_id}", status_code=204)
async def dismiss(dropped_id: str, session: Session) -> None:
    await session.execute(delete(Dropped).where(Dropped.id == dropped_id))
    await session.commit()
