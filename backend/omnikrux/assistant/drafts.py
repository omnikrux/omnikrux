"""The changes the assistant prepared and the person has not reviewed yet (D23), and the
conversations kept for them (D29). Each person sees only their own. Today's `attention` entry
(X71) counts the drafts waiting."""

import asyncio
from typing import Annotated

import yaml
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, literal_column, or_, select

from omnikrux.assistant import files, history
from omnikrux.assistant.loop import draft_out, iso, purge, reverse_of, utcnow
from omnikrux.assistant.models import Conversation, Draft, File, Message, ProviderModel
from omnikrux.assistant.router import fail, refuse_cross_origin, signed_in
from omnikrux.assistant.wrapper import mask, mask_text
from omnikrux.security.identity import can, identity_of

router = APIRouter(
    prefix="/api/assistant", dependencies=[Depends(refuse_cross_origin), Depends(signed_in)]
)
internal = APIRouter(prefix="/internal/hub")
NEWEST = 3  # titles named in the Today entry
FOLDER = 60


async def waiting(request: Request, session) -> list[Draft]:
    """The person's drafts still waiting, oldest first: in the order they were made."""
    await purge(session, request.app.state)
    await session.commit()
    rows = await session.execute(
        select(Draft).where(Draft.person == identity_of(request).person,
                            Draft.state == "waiting", Draft.expires_at > utcnow(request.app.state))
        .order_by(Draft.created_at, literal_column("rowid"))
    )  # fmt: skip
    return list(rows.scalars())


@router.get("/proposals")
async def proposals(request: Request) -> list[dict]:
    async with request.app.state.sessionmaker() as session:
        return [draft_out(d) for d in await waiting(request, session)]


class Made(BaseModel):
    """What applying made, from the write's answer: its id and name only."""

    id: str | None = Field(default=None, max_length=200)
    name: str | None = Field(default=None, max_length=200)


async def _settle(request: Request, draft_id: str, state: str, made: dict | None) -> None:
    """A waiting draft becomes applied or dismissed, kept for its 24 hours so the person's own
    agent can ask what became of it (`change_status`)."""
    async with request.app.state.writing, request.app.state.sessionmaker() as session:
        d = await session.get(Draft, draft_id)
        if d is None or d.person != identity_of(request).person:
            raise fail(404, "not_found", "No such proposal.")
        if d.state == "waiting":
            d.state, d.made = state, made
            # where it happened in the conversation, so a reopened one still shows it there
            c = d.conversation_id and await session.get(Conversation, d.conversation_id)
            if state == "applied" and c:
                # draft and values: for Undo, once the draft is gone
                meta = {"app": d.app, "kind": d.kind, "made": made, "draft": d.id}
                meta["values"] = reverse_of(d.title, d.plan)
                session.add(Message(conversation_id=c.id, role="applied", text=d.title, meta=meta))
            await session.commit()


@router.delete("/proposals/{draft_id}", status_code=204)
async def drop_proposal(draft_id: str, request: Request) -> Response:
    """Dismissed: no longer waiting."""
    await _settle(request, draft_id, "dismissed", None)
    return Response(status_code=204)


@router.post("/proposals/{draft_id}/applied", status_code=204)
async def applied(draft_id: str, body: Made, request: Request) -> Response:
    """Applied in the window, by the person, through the app's own write."""
    made = {k: mask_text(" ".join(v.split())) for k, v in body.model_dump().items() if v}
    await _settle(request, draft_id, "applied", made or None)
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


@internal.get("/drafts/{draft_id}")
async def draft_for_hub(draft_id: str, request: Request) -> dict:
    """One draft as stored, for the hub to apply for the person's own agent (X172): the hub checks
    whose it is, its state and times, and takes the route from the app's pack again."""
    async with request.app.state.sessionmaker() as session:
        d = await session.get(Draft, draft_id)
    if d is None:
        raise fail(404, "not_found", "No such proposal.")
    keep = ("id", "person", "token_id", "app", "kind", "title", "args", "route", "destructive",
            "state")  # fmt: skip
    times = {"created_at": d.created_at.isoformat() + "Z", "expires_at": iso(d.expires_at)}
    return {k: getattr(d, k) for k in keep} | times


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
        "detail": ", ".join(d.title for d in drafts[::-1][:NEWEST])[:300] or None,
        "link": "#/assistant",
        "at": iso(drafts[-1].created_at),
    }
    return {"items": [item], "partial": []}


class Change(BaseModel):
    """What the page changes on a chat: any of these, `folder` null or empty takes it out."""

    title: str | None = Field(default=None, min_length=1, max_length=80)
    favourite: bool | None = None
    folder: str | None = Field(default=None, max_length=FOLDER)
    archived: bool | None = None
    uses_apps: bool | None = None


def conversation_out(c: Conversation) -> dict:
    return {"id": c.id, "title": c.title, "created_at": iso(c.created_at),
            "updated_at": iso(c.updated_at), "favourite": c.favourite, "folder": c.folder,
            "archived": c.archived, "uses_apps": c.uses_apps}  # fmt: skip


async def own(request: Request, session, conversation_id: str) -> Conversation:
    c = await session.get(Conversation, conversation_id)
    if c is None or c.person != identity_of(request).person:
        raise fail(404, "not_found", "No such conversation.")
    return c


def plain(q: str) -> str:
    """`q` for a LIKE where % and _ mean themselves."""
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


@router.get("/conversations")
async def conversations(
    request: Request, q: Annotated[str, Query(max_length=100)] = ""
) -> list[dict]:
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
        query = select(Conversation, answered).where(
            Conversation.person == identity_of(request).person
        )
        if q.strip():
            like = plain(q.strip())
            said = select(Message.id).where(
                Message.conversation_id == Conversation.id, Message.role != "applied",
                Message.text.like(like, escape="\\")).exists()  # fmt: skip
            query = query.where(or_(Conversation.title.like(like, escape="\\"), said))
        rows = await session.execute(query.order_by(Conversation.updated_at.desc()))
        return [{**conversation_out(c), "answered": a} for c, a in rows]


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        c = await own(request, session, conversation_id)
        rows = await session.execute(
            select(Message).where(Message.conversation_id == c.id).order_by(Message.id)
        )
        msgs = list(rows.scalars())
        by: dict[int, list[dict]] = {}
        for f in (await session.execute(select(File.id, File.message_id, File.name, File.type, File.size)
                                        .where(File.conversation_id == c.id).order_by(File.created_at))):  # fmt: skip
            by.setdefault(f.message_id, []).append(
                {"id": f.id, "name": f.name, "type": f.type, "size": f.size}
            )
        said = [{"id": m.id, "role": m.role, "text": m.text, "meta": m.meta, "at": iso(m.created_at),
                 **({"files": by.get(m.id, [])} if m.role == "user" else {})} for m in msgs]  # fmt: skip
        context = None
        for m in reversed(msgs):  # the model of the last answer sets the meter's size
            if m.role == "assistant" and (m.meta or {}).get("model_id"):
                pid, _, name = m.meta["model_id"].partition("/")
                model = await session.get(ProviderModel, (pid, name))
                context = model and (model.override_context or model.context)
                break
        after = c.summary_upto if c.summary else 0
        items = [history.Item(m.role, m.text, [], [files.Att(f["name"], f["type"], f["size"])
                                                    for f in by.get(m.id, [])])
                 for m in msgs if m.role != "applied" and m.id > (after or 0)]  # fmt: skip
        return {
            **conversation_out(c),
            "messages": said,
            "summary_upto": c.summary_upto,
            "room": history.room_of(items, c.summary, context),
        }


@router.patch("/conversations/{conversation_id}")
async def change(conversation_id: str, body: Change, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        c = await own(request, session, conversation_id)
        got = body.model_fields_set  # `updated_at` stays: a favourite is not a new message
        if body.title is not None and body.title.strip():
            c.title = body.title.strip()
        for name in ("favourite", "archived", "uses_apps"):
            if getattr(body, name) is not None:
                setattr(c, name, getattr(body, name))
        if "folder" in got:
            c.folder = (body.folder or "").strip() or None
        await session.commit()
        return conversation_out(c)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def forget(conversation_id: str, request: Request) -> Response:
    async with request.app.state.sessionmaker() as session:
        c = await own(request, session, conversation_id)
        await session.execute(delete(File).where(File.conversation_id == c.id))
        await session.execute(delete(Message).where(Message.conversation_id == c.id))
        await session.delete(c)
        await session.commit()
    return Response(status_code=204)
