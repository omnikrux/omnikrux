"""Across OmniKrux: the hub asks every app that shares a topic, for one person, and puts the
answers together (the X71 registry contract). Apps never read each other; an app that does not
answer is said so, never shown as having nothing."""

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

import aiohttp
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from omnikrux.hub import APP_SHARES
from omnikrux.hub.apps import AppDirectory, RegisteredApp
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import SATISFIES, Identity, identity_of

log = logging.getLogger(__name__)
router = APIRouter()

ASK_SECONDS = 4
MOST_ITEMS = 50
MOST_SEARCH = 20
LINK = r"^#(/|kind=)\S{1,500}$"
AGENDA_DAYS = 8


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Gap(_Strict):
    name: str = Field(min_length=1, max_length=80)
    why: str | None = Field(default=None, max_length=120)


class WorkOwner(_Strict):
    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=200)


class AttentionItem(_Strict):
    id: str = Field(min_length=1, max_length=200)
    severity: Literal["critical", "warning", "info"]
    label: str = Field(min_length=1, max_length=24)
    title: str = Field(min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=300)
    link: str = Field(pattern=LINK)
    at: AwareDatetime | None = None
    # who has it (X215); sent only when asked with `owners`, so an older hub keeps the rows
    owner: WorkOwner | None = None
    can_own: bool = False


class AgendaItem(_Strict):
    id: str = Field(min_length=1, max_length=200)
    kind: Literal["meeting", "task", "on_call", "window"]
    title: str = Field(min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=300)
    start: AwareDatetime
    end: AwareDatetime | None = None
    link: str | None = Field(default=None, pattern=LINK)
    shared: bool = False


class WorkItem(_Strict):
    """A task a person owns or gave to someone, as Calendar's board and days show it (X158)."""

    id: str = Field(min_length=1, max_length=200)
    app: Literal["compliance", "secops", "calendar"]
    title: str = Field(min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=300)
    due: date | None = None
    state: Literal["open", "done"]
    owner: WorkOwner
    mine: bool
    link: str = Field(pattern=LINK)


class WorkAnswer(_Strict):
    items: list[WorkItem] = Field(max_length=MOST_ITEMS)
    partial: list[Gap] = Field(default=[], max_length=20)


class RelatedItem(_Strict):
    id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=300)
    link: str = Field(pattern=LINK)
    severity: Literal["critical", "warning", "info"] | None = None
    group: str = Field(min_length=1, max_length=40)


class RelatedAnswer(_Strict):
    items: list[RelatedItem] = Field(max_length=MOST_ITEMS)
    partial: list[Gap] = Field(default=[], max_length=20)


class AttentionAnswer(_Strict):
    items: list[AttentionItem] = Field(max_length=MOST_ITEMS)
    partial: list[Gap] = Field(default=[], max_length=20)


class AgendaAnswer(_Strict):
    items: list[AgendaItem] = Field(max_length=MOST_ITEMS)
    partial: list[Gap] = Field(default=[], max_length=20)


class SearchItem(_Strict):
    id: str = Field(min_length=1, max_length=200)
    title: str = Field(min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=300)
    link: str = Field(pattern=LINK)
    group: str = Field(min_length=1, max_length=40)


class SearchAnswer(_Strict):
    items: list[SearchItem] = Field(max_length=MOST_SEARCH)
    partial: list[Gap] = Field(default=[], max_length=20)


ANSWERS: dict[str, type[_Strict]] = {
    "attention": AttentionAnswer,
    "agenda": AgendaAnswer,
    "search": SearchAnswer,
    "related": RelatedAnswer,
    "work": WorkAnswer,
}
# The names each kind of object is asked by (the X71 contract).
RELATED_NAMES = {
    "cluster": ("cluster",),
    "namespace": ("cluster", "namespace"),
    "workload": ("cluster", "namespace", "name", "workload_kind"),
    "cloud_resource": ("account", "resource"),
    "repository": ("url",),
    "person": ("email",),
}


def _uses(identity: Identity | None, app_id: str) -> bool:
    """The person may open this app at all (what the hub's gate asks of its paths)."""
    need = "member" if app_id == "compliance" else "viewer"
    return identity is not None and any(
        g.app == app_id and need in SATISFIES[g.role] for g in identity.grants
    )


def _entry(app: RegisteredApp, state: str, why: str | None = None, **answer: Any) -> dict:
    return {
        "id": app.id,
        "title": app.title,
        "state": state,
        "why": why,
        "partial": answer.get("partial", []),
        "items": answer.get("items", []),
    }


async def _ask_one(
    directory: AppDirectory, app: RegisteredApp, identity: Identity, topic: str, query: dict
) -> dict:
    state = app.state(directory.now())
    if state == "needs_newer_hub":
        return _entry(app, "not_answered", f"{app.title} needs a newer OmniKrux.")
    if state != "running":
        return _entry(app, "not_answered", f"{app.title} is not responding.")
    headers = directory.headers(app.id) | {IDENTITY_HEADER: identity.for_app(app.id).encode()}
    try:
        async with directory.http().get(
            f"{app.base_url}/internal/hub/{topic}",
            params=query,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=ASK_SECONDS),
            allow_redirects=False,
        ) as response:
            if response.status == 404:
                return _entry(
                    app, "not_answered", f"This version of {app.title} does not share this yet."
                )
            if response.status != 200:
                return _entry(app, "failed", f"{app.title} could not answer.")
            body = await response.json(content_type=None)
    except TimeoutError:
        return _entry(app, "not_answered", f"{app.title} took too long to answer.")
    except (aiohttp.ClientError, ValueError):
        return _entry(app, "not_answered", f"{app.title} is not responding.")
    try:
        answer = ANSWERS[topic].model_validate(body)
    except ValidationError:
        log.warning("%s answered %s in a form the hub can't read", app.id, topic)
        return _entry(app, "failed", "It answered in a form OmniKrux cannot read.")
    return _entry(app, "answered", **answer.model_dump(mode="json"))


async def ask(
    request: Request, topic: str, query: dict | None = None, leave_out: str | None = None
) -> dict[str, Any]:
    """Every app that shares `topic` and that the caller may open, asked at the same time.
    `leave_out` is the app the person is already looking at."""
    identity = identity_of(request)
    if identity is None:  # the gate lets no one unsigned in; kept for the type checker
        raise HTTPException(401)
    directory: AppDirectory = request.app.state.directory
    apps = [
        app
        for app in directory.apps()  # every installed app, so a silent one still shows
        if topic in APP_SHARES.get(app.id, ()) and app.id != leave_out and _uses(identity, app.id)
    ]
    answers = await asyncio.gather(
        *(_ask_one(directory, app, identity, topic, query or {}) for app in apps)
    )
    return {
        "read_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "apps": list(answers),
    }


@router.get("/api/hub/across/attention")
async def attention(request: Request) -> dict[str, Any]:
    return await ask(request, "attention", {"owners": "1"})


@router.get("/api/hub/across/agenda")
async def agenda(
    request: Request,
    start: Annotated[AwareDatetime, Query()],
    end: Annotated[AwareDatetime, Query()],
) -> dict[str, Any]:
    if not start < end <= start + timedelta(days=AGENDA_DAYS):
        message = f"Pick an end after the start, at most {AGENDA_DAYS} days on."
        raise HTTPException(400, {"code": "bad_range", "message": message})
    query = {"start": start.isoformat(), "end": end.isoformat()}
    return await ask(request, "agenda", query)


@router.get("/api/hub/across/work")
async def work(request: Request) -> dict[str, Any]:
    """What the person owns and what they gave to others, from every app that hands out work.
    Each app answers only with what this person may open."""
    return await ask(request, "work")


@router.get("/api/hub/across/related")
async def related(request: Request) -> dict[str, Any]:
    """What the other apps know about one object; `from` is the asking app, left out."""
    query = {k: v for k, v in request.query_params.items() if k != "from"}
    kind = query.get("kind", "")
    names = RELATED_NAMES.get(kind)
    # a Node has no namespace: it is the one name a workload may leave out
    needed = [n for n in names or () if not (kind == "workload" and n == "namespace")]
    if names is None or any(not 0 < len(query.get(n, "")) <= 500 for n in needed):
        raise HTTPException(400, {"code": "bad_object", "message": "Say which object this is."})
    query = {k: query[k] for k in ("kind", *names) if k in query}
    return await ask(request, "related", query, request.query_params.get("from"))


@router.get("/api/hub/across/search")
async def search(request: Request, q: Annotated[str, Query(max_length=100)]) -> dict[str, Any]:
    q = q.strip()
    if not q:
        raise HTTPException(400, {"code": "bad_query", "message": "Type something to search for."})
    return await ask(request, "search", {"q": q})
