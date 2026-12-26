"""Links that open without sign-in (C21): one feed per person for their phone, and read-only
board links made by a Calendar Admin. Only the digest of an address is kept; the address is shown
once. The hub serves both addresses, checks its switch and the person, and asks here by digest
(`/internal/hub/open-link`), so nothing here is reached without the hub."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select

from omnikrux.calendar import feed
from omnikrux.calendar.audit import run_audited
from omnikrux.calendar.columns import all_columns, done_key
from omnikrux.calendar.models import Link, Task, utc
from omnikrux.calendar.web import Session, fail, new_id
from omnikrux.security.identity import can, require

router = APIRouter()
internal = APIRouter(prefix="/internal/hub")

MOST_BOARDS = 10
DONE_SHOWN = timedelta(days=14)
WORKED_EVERY = 60  # seconds: a phone asking every minute, or 500 tasks, costs one answer a minute
USED_EVERY = timedelta(hours=1)  # how often `last_used_at` is written


def _iso(moment: datetime | None) -> str | None:
    return utc(moment).isoformat() if moment else None


def _out(row: Link) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "parts": row.parts if row.kind == "feed" else [],
        "title": row.title,
        "ends_at": _iso(row.ends_at),
        "created_at": _iso(row.created_at),
        "last_used_at": _iso(row.last_used_at),
    }


def _live(now: datetime):
    return (Link.ends_at.is_(None)) | (Link.ends_at > now.replace(tzinfo=None))


@router.get("/links")
async def list_links(request: Request, session: Session) -> dict:
    who = require(request, "calendar", "viewer")
    now = request.app.state.clock()
    mine = await session.scalar(
        select(Link).where(Link.kind == "feed", Link.person_id == who.person)
    )
    boards, admin = [], can(who, "calendar", "admin")
    if admin:
        boards = list(
            await session.scalars(
                select(Link).where(Link.kind == "board", _live(now)).order_by(Link.ends_at)
            )
        )
    # `boards` is null for a person who may not make board links, so the screen hides them
    return {"feed": mine and _out(mine), "boards": [_out(b) for b in boards] if admin else None}


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["feed", "board"]
    parts: list[Literal["tasks", "oncall", "daysoff", "team"]] = Field(default=[], max_length=4)
    title: str = Field(default="", max_length=80)
    days: int = Field(default=30, ge=1, le=365)

    @field_validator("title")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()


def _people_only(who) -> None:
    # a token must not make an address that outlives it
    if who.kind != "user":
        raise fail(403, "people_only", "Only a signed-in person can make or remove a link.")


@router.post("/links")
async def make_link(body: LinkIn, request: Request, session: Session) -> dict:
    who = require(request, "calendar", "viewer")  # a feed is anyone's own; a board is below
    _people_only(who)
    now = request.app.state.clock()
    secret = secrets.token_urlsafe(32)  # the hub's own `new_secret`: 43 URL-safe characters
    row = Link(
        id=new_id("link"),
        kind=body.kind,
        secret_digest=hashlib.sha256(secret.encode()).hexdigest(),
        created_by=who.person,
        created_at=now,
        parts=[],
        title="",
    )
    if body.kind == "feed":
        if not body.parts:
            raise fail(422, "no_parts", "Choose at least one thing to show.")
        row.person_id, row.parts = who.person, sorted(set(body.parts), key=feed.PARTS.index)
        name = "Calendar on your phone"
    else:
        require(request, "calendar", "admin")
        if not body.title:
            raise fail(422, "no_title", "Give the link a title.")
        row.title, row.ends_at = body.title, now + timedelta(days=body.days)
        name = body.title

    async def work() -> None:
        if body.kind == "feed":  # one per person: a new one replaces the old at once
            await session.execute(
                delete(Link).where(Link.kind == "feed", Link.person_id == who.person)
            )
        else:  # ended board links are only clutter
            await session.execute(delete(Link).where(Link.kind == "board", ~_live(now)))
            live = await session.scalar(  # counted in the write itself: two admins at once
                select(func.count()).select_from(Link).where(Link.kind == "board", _live(now))
            )
            if live >= MOST_BOARDS:
                raise fail(
                    422, "too_many", f"There are {MOST_BOARDS} board links. Remove one first."
                )
        session.add(row)

    details = {"link": body.kind} | ({"parts": row.parts} if body.kind == "feed" else {})
    await run_audited(request, session, "calendar_link_add", "link", name, details, work)
    return _out(row) | {"secret": secret}


@router.delete("/links/{link_id}", status_code=204)
async def remove_link(link_id: str, request: Request, session: Session) -> None:
    who = require(request, "calendar", "viewer")
    _people_only(who)
    row = await session.get(Link, link_id)
    own = row is not None and row.kind == "feed" and row.person_id == who.person
    if row is None or not (own or (row.kind == "board" and can(who, "calendar", "admin"))):
        raise fail(404, "not_found", "That link no longer exists.")
    name = row.title or "Calendar on your phone"

    async def work() -> None:
        await session.delete(row)

    await run_audited(
        request, session, "calendar_link_remove", "link", name, {"link": row.kind}, work
    )


# ---- what the hub asks for an address it was given


class OpenLink(BaseModel):
    model_config = ConfigDict(extra="forbid")
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    kind: Literal["feed", "board"]


async def _board(state, title: str) -> dict:
    now = state.clock()
    async with state.sessionmaker() as session:
        columns = await all_columns(session)
        done = await done_key(session)
        tasks = list(await session.scalars(select(Task).order_by(Task.position, Task.id)))
    since = (now - DONE_SHOWN).replace(tzinfo=None)
    return {
        "title": title,
        "read_at": now.astimezone(UTC).isoformat(),
        "columns": [
            {
                "name": c.name,
                "tasks": [
                    {
                        "title": t.title,
                        "label": t.label,
                        "due": t.due_date and t.due_date.isoformat(),
                    }
                    for t in tasks
                    if t.lane == c.key and (c.key != done or t.updated_at >= since)
                ],
            }
            for c in columns
        ],
    }


@internal.post("/open-link")
async def open_link(body: OpenLink, request: Request) -> dict:
    """`{"known": false}`, or the person whose access the hub must check and the answer."""
    state = request.app.state
    now = state.clock()
    async with state.sessionmaker() as session:
        row = await session.scalar(
            select(Link).where(
                Link.secret_digest == body.digest, Link.kind == body.kind, _live(now)
            )
        )
        if row is None:
            return {"known": False}
        if row.last_used_at is None or now - utc(row.last_used_at) >= USED_EVERY:
            row.last_used_at = now
            await session.commit()
        link_id, kind, person = row.id, row.kind, row.person_id or row.created_by
        parts, title = list(row.parts), row.title
    # No lock: two opens of one link at once may both build it, which is cheaper than
    # making every other link wait behind a slow one.
    at = monotonic()
    # answers older than a minute are dropped, so a removed link's answer is not kept
    state.link_answers = {
        k: v for k, v in getattr(state, "link_answers", {}).items() if at - v[0] < WORKED_EVERY
    }
    if link_id in state.link_answers:
        answer = state.link_answers[link_id][1]
    else:
        answer = (
            await feed.build(state, person, parts) if kind == "feed" else await _board(state, title)
        )
        state.link_answers[link_id] = (at, answer)
    return {"known": True, "person": person, "answer": answer}
