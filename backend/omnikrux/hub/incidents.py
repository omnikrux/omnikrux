"""Incidents for everybody (X196): any signed-in person reads, from Monitoring, the open
incidents and those closed in the last 7 days, in a few plain fields and nothing more. An admin
turns the page off in Monitoring."""

import logging
from typing import Literal

import aiohttp
from fastapi import APIRouter, Request
from pydantic import AwareDatetime, BaseModel, Field, ValidationError

from omnikrux.hub.apps import AppDirectory

log = logging.getLogger(__name__)
router = APIRouter()
ASK_SECONDS = 4


class EverybodyItem(BaseModel):
    """Only these fields reach the page: anything else Monitoring sends is dropped."""

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=200)
    severity: Literal["critical", "warning", "info"]
    state: Literal["nobody", "taken", "fixed"]
    since: AwareDatetime
    until: AwareDatetime | None = None
    who: str | None = Field(default=None, max_length=200)
    what: str | None = Field(default=None, max_length=500)
    recovered: bool = False


class EverybodyAnswer(BaseModel):
    everybody: bool
    items: list[EverybodyItem] = Field(default_factory=list, max_length=50)


@router.get("/api/hub/incidents")
async def incidents(request: Request) -> dict:
    directory: AppDirectory = request.app.state.directory
    read_at = directory.now().isoformat()

    def out(state: str, items: list | None = None) -> dict:
        return {"read_at": read_at, "state": state, "items": items or []}

    app = directory.get("monitoring")
    if app is None:
        return out("not_installed")
    if app.state(directory.now()) != "running":
        return out("not_answered")
    try:
        async with directory.http().get(
            f"{app.base_url}/internal/hub/incidents",
            headers=directory.headers(app.id),
            timeout=aiohttp.ClientTimeout(total=ASK_SECONDS),
            allow_redirects=False,
        ) as response:
            if response.status != 200:  # 404: a Monitoring older than incidents
                return out("not_answered")
            answer = EverybodyAnswer.model_validate(await response.json(content_type=None))
    except (aiohttp.ClientError, TimeoutError, ValueError, ValidationError):
        log.warning("Monitoring's incidents could not be read for the page for everybody")
        return out("not_answered")
    if not answer.everybody:
        return out("off")
    return out("answered", [i.model_dump(mode="json") for i in answer.items])
