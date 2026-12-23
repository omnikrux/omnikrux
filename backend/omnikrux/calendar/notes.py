"""Free text on a day or on an event. An empty text deletes the note. The text never goes into
an audit record, only that a note of that kind was saved."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.models import Note, now, utc
from omnikrux.calendar.reminders import in_reach
from omnikrux.calendar.status import add_dropped, iso
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.stamp import check, guard, stamp

router = APIRouter()
Kind = Literal["day", "event"]


class NoteIn(BaseModel):
    kind: Kind
    key: str = Field(min_length=1, max_length=400)
    text: str = Field(max_length=20_000)
    version: str | None = None


def checked(kind: str, key: str) -> None:
    if kind == "day":
        try:
            date.fromisoformat(key)
        except ValueError:
            raise fail(422, "bad_key", "A day note needs a date like 2026-12-02.") from None


async def note_of(session: AsyncSession, kind: str, key: str) -> Note | None:
    return await session.scalar(
        select(Note).where(Note.target_kind == kind, Note.target_key == key)
    )


@router.get("/notes")
async def read_note(kind: Kind, key: str, request: Request, session: Session) -> dict:
    checked(kind, key)
    await in_reach(request, kind, key)
    note = await note_of(session, kind, key)
    return {
        "text": note.text if note else "",
        "updated_at": iso(note.updated_at) if note else None,
        "version": stamp(note.text if note else ""),
    }


@router.put("/notes")
async def save_note(body: NoteIn, request: Request, session: Session) -> dict:
    checked(body.kind, body.key)
    await in_reach(request, body.kind, body.key)
    async with guard(f"note:{body.kind}:{body.key}"):
        note = await note_of(session, body.kind, body.key)
        check(body.version, stamp(note.text if note else ""))
        return await _write(request, session, body, note)


async def _write(request: Request, session: AsyncSession, body: NoteIn, note: Note | None) -> dict:
    async def work() -> dict:
        nonlocal note
        if not body.text.strip():
            if note is not None:
                await session.delete(note)
            return {"text": "", "updated_at": None, "version": stamp("")}
        if note is None:
            note = Note(id=new_id("n"), target_kind=body.kind, target_key=body.key)
            session.add(note)
        note.text, note.updated_at = body.text, now()
        await session.flush()
        return {
            "text": note.text,
            "updated_at": iso(utc(note.updated_at)),
            "version": stamp(note.text),
        }

    name = body.key if body.kind == "day" else "event"
    try:
        return await run_audited(request, session, "calendar_note_save", "note", name, None, work)
    except IntegrityError:
        # a twin request inserted the note first: save over it
        note = await note_of(session, body.kind, body.key)
        return await run_audited(request, session, "calendar_note_save", "note", name, None, work)


async def forget(session: AsyncSession, account_id: str) -> int:
    """Notes on that account's events go with the account; the user is told how many."""
    where = (Note.target_kind == "event", Note.target_key.startswith(f"{account_id}/"))
    count = await session.scalar(select(func.count()).select_from(Note).where(*where)) or 0
    if count:
        await session.execute(delete(Note).where(*where))
        await add_dropped(
            session, f"Removed with the account: {count} {'note' if count == 1 else 'notes'}"
        )
    return count
