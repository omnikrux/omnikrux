"""The changes the assistant prepared and the person has not reviewed yet (D23), and the
conversations kept for them (D29). Each person sees only their own. Today's `attention` entry
(X71) counts the drafts waiting."""

import asyncio

import yaml
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from omnikrux.assistant.loop import draft_out, iso, purge
from omnikrux.assistant.models import Conversation, Draft, Message
from omnikrux.assistant.router import fail, refuse_cross_origin, signed_in
from omnikrux.assistant.wrapper import mask
from omnikrux.security.identity import can, identity_of

router = APIRouter(
    prefix="/api/assistant", dependencies=[Depends(refuse_cross_origin), Depends(signed_in)]
)
internal = APIRouter(prefix="/internal/hub")
NEWEST = 3  # titles named in the Today entry


async def waiting(request: Request, session) -> list[Draft]:
    await purge(session, request.app.state)
    await session.commit()
    rows = await session.execute(
        select(Draft).where(Draft.person == identity_of(request).person)
        .order_by(Draft.created_at.desc(), Draft.id)
    )  # fmt: skip
    return list(rows.scalars())


@router.get("/proposals")
async def proposals(request: Request) -> list[dict]:
    async with request.app.state.sessionmaker() as session:
        return [draft_out(d) for d in await waiting(request, session)]


@router.delete("/proposals/{draft_id}", status_code=204)
async def drop_proposal(draft_id: str, request: Request) -> Response:
    """Dismissed, or applied in the window: either way no longer waiting."""
    async with request.app.state.sessionmaker() as session:
        d = await session.get(Draft, draft_id)
        if d is None or d.person != identity_of(request).person:
            raise fail(404, "not_found", "No such proposal.")
        await session.delete(d)
        await session.commit()
    return Response(status_code=204)


class Replanned(BaseModel):
    """The plan made again when the person opens the review: a Kubernetes `diff` or Monitoring `changes`."""

    diff: dict[str, str] | None = None
    changes: list[dict] | None = None


def _parsed(text: str):
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return text


def _fields(a, b, at: str = "") -> list[str]:
    """The dotted paths where two parsed objects differ (a list counts as one field)."""
    if isinstance(a, dict) and isinstance(b, dict):
        keys = sorted(a.keys() | b.keys(), key=str)
        return [f for k in keys for f in _fields(a.get(k), b.get(k), f"{at}.{k}" if at else str(k))]
    return [] if a == b else [at or "the whole object"]


@router.post("/proposals/{draft_id}/changed")
async def changed(draft_id: str, body: Replanned, request: Request) -> dict:
    """What differs between the plan prepared and the one made now, both masked alike: the
    prepared plan was stored masked, so comparing it with a raw new plan always differed (X101 ai-R24)."""
    async with request.app.state.sessionmaker() as session:
        d = await session.get(Draft, draft_id)
    if d is None or d.person != identity_of(request).person:
        raise fail(404, "not_found", "No such proposal.")
    # a thread: masking and parsing a big plan would stall every answer streaming meanwhile
    return {"changed": await asyncio.to_thread(_compare, body.model_dump(), d.plan, d.args)}


def _compare(body: dict, was: dict, args: dict) -> list[str]:
    now = mask(body)
    if body["diff"] is not None:
        old = was["diff"] if isinstance(was.get("diff"), dict) else {}
        found = {f for side in ("before", "after")
                 for f in _fields(_parsed(str(old.get(side) or "")), _parsed(now["diff"].get(side) or ""))}  # fmt: skip
    else:
        # starts_at defaults to the moment of planning when the person gave none
        skip = set() if "starts_at" in args else {"starts_at"}

        def pairs(cs) -> dict:
            return {str(c.get("path")): c for c in cs or []
                    if isinstance(c, dict) and str(c.get("path")) not in skip}  # fmt: skip

        old, new = pairs(was.get("changes")), pairs(now["changes"])
        found = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
    return sorted(found)


@internal.get("/attention")
async def attention(request: Request) -> dict:
    me = identity_of(request)
    if not can(me, "assistant", "viewer"):
        return {"items": [], "partial": []}
    async with request.app.state.sessionmaker() as session:
        drafts = await waiting(request, session)
    if not drafts:
        return {"items": [], "partial": []}
    n = len(drafts)
    said = "1 change" if n == 1 else f"{n} changes"
    item = {
        "id": "drafts",
        "severity": "info",
        "label": "Review",
        "title": f"{said} prepared by the OmniKrux assistant, waiting for your review",
        "detail": ", ".join(d.title for d in drafts[:NEWEST])[:300] or None,
        "link": "#/assistant",
        "at": iso(drafts[0].created_at),
    }
    return {"items": [item], "partial": []}


class Rename(BaseModel):
    title: str = Field(min_length=1, max_length=80)


def conversation_out(c: Conversation) -> dict:
    return {"id": c.id, "title": c.title, "created_at": iso(c.created_at),
            "updated_at": iso(c.updated_at)}  # fmt: skip


async def own(request: Request, session, conversation_id: str) -> Conversation:
    c = await session.get(Conversation, conversation_id)
    if c is None or c.person != identity_of(request).person:
        raise fail(404, "not_found", "No such conversation.")
    return c


@router.get("/conversations")
async def conversations(request: Request) -> list[dict]:
    async with request.app.state.sessionmaker() as session:
        await purge(session, request.app.state)
        await session.commit()
        # a turn cut before its first word, or one that failed, stores no answer (X101 ai-R26)
        answered = (
            select(Message.id)
            .where(
                Message.conversation_id == Conversation.id,
                Message.role == "assistant",
                Message.text != "",
            )
            .exists()
        )
        rows = await session.execute(
            select(Conversation, answered).where(Conversation.person == identity_of(request).person)
            .order_by(Conversation.updated_at.desc())
        )  # fmt: skip
        return [{**conversation_out(c), "answered": a} for c, a in rows]


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        c = await own(request, session, conversation_id)
        rows = await session.execute(
            select(Message).where(Message.conversation_id == c.id).order_by(Message.id)
        )
        said = [{"role": m.role, "text": m.text, "meta": m.meta, "at": iso(m.created_at)}
                for m in rows.scalars()]  # fmt: skip
        return {**conversation_out(c), "messages": said}


@router.patch("/conversations/{conversation_id}")
async def rename(conversation_id: str, body: Rename, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        c = await own(request, session, conversation_id)
        c.title = body.title.strip() or c.title
        await session.commit()
        return conversation_out(c)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def forget(conversation_id: str, request: Request) -> Response:
    async with request.app.state.sessionmaker() as session:
        c = await own(request, session, conversation_id)
        await session.execute(delete(Message).where(Message.conversation_id == c.id))
        await session.delete(c)
        await session.commit()
    return Response(status_code=204)
