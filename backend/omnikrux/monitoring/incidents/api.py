"""The incident routes (X196): read with Viewer; open, take, note, severity and close with
Operator; settings with Admin (`roles.py`). Every write is audited before it is made."""

import re
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.audit import begin_change, finish_change
from omnikrux.monitoring.incidents.instructions import instructions_for
from omnikrux.monitoring.incidents.store import (
    Event,
    Incident,
    IncidentSettings,
    IncidentStore,
    Severity,
    event_out,
    incident_out,
    line,
)
from omnikrux.monitoring.incidents.watch import first_step
from omnikrux.monitoring.made import who_of
from omnikrux.monitoring.models import IncidentRow, now
from omnikrux.monitoring.status_page import is_set_up

router = APIRouter()

# A fragment of this console only: no host, scheme or path can be written after the "#".
IN_APP = re.compile(r"#(/|kind=)[A-Za-z0-9_.~%&=?/:+-]*")


class IncidentPage(BaseModel):
    items: list[Incident]
    next: str | None
    told: Literal["off", "on"]


class IncidentDetail(Incident):
    events: list[Event]
    instructions_url: str | None = None
    on_status_page: bool = False
    public_text: str | None = None
    status_page: bool = False  # an admin has set the public page up


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OpenIn(_In):
    title: str = Field(min_length=1, max_length=200)
    severity: Severity
    tell: bool = True
    link: str | None = Field(default=None, max_length=500)

    @field_validator("link")
    @classmethod
    def _inside(cls, value: str | None) -> str | None:
        if value and not IN_APP.fullmatch(value):
            raise ValueError("The link must be an address inside this OmniKrux, starting with #.")
        return value or None

    @field_validator("title")
    @classmethod
    def _stripped(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Give the incident a title.")
        return value.strip()


class TakeIn(_In):
    over: str | None = Field(default=None, max_length=200)  # who the caller saw on it


class NoteIn(_In):
    text: str = Field(min_length=1, max_length=2000)


class SeverityIn(_In):
    severity: Severity


class CloseIn(_In):
    what: str | None = Field(default=None, max_length=2000)


class PublicIn(_In):
    show: bool
    text: str = Field(max_length=1000)
    was_show: bool  # what the person saw: a text somebody took back never returns by an old form
    was_text: str | None


def _store(request: Request) -> IncidentStore:
    return request.app.state.monitoring.incidents


def _fail(status: int, code: str, message: str, **more) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, **more})


async def _found(request: Request, id: str) -> IncidentRow:
    row = await _store(request).get(id)
    if row is None:
        raise _fail(404, "not_found", "That incident is not there.")
    return row


async def _detail(request: Request, id: str) -> IncidentDetail:
    row = await _found(request, id)
    events = [event_out(e) for e in await _store(request).events(id)]
    return IncidentDetail(
        **incident_out(row).model_dump(),
        events=events,
        instructions_url=await instructions_for(request.app.state.monitoring, row),
        on_status_page=row.on_status_page,
        public_text=row.public_text,
        status_page=await is_set_up(request.app.state.monitoring),
    )


async def _audited(request: Request, action, row_title: str, details: dict, change) -> bool:
    """Write the audit record, make the change (a call whose awaitable says whether it was
    made), then finish the record. No audit, no change."""
    record = await begin_change(request, action, "incident", row_title, details)
    try:
        done = await change()
    except BaseException:
        await finish_change(request, record, False, "failed")
        raise
    await finish_change(request, record, done, None if done else "it changed in between")
    return done


@router.get("/incidents")
async def list_incidents(
    request: Request, state: Literal["open", "closed"] = "open", before: str | None = None
) -> IncidentPage:
    store = _store(request)
    mark = None
    if before is not None:
        mark = await store.get(before)
        if mark is None or (mark.closed_at is not None) != (state == "closed"):
            raise _fail(404, "not_found", "That page is not there any more. Reload the list.")
    rows, after = await store.page(state == "closed", mark)
    settings = await store.settings()
    return IncidentPage(
        items=[incident_out(r) for r in rows],
        next=after,
        told="off" if settings.channel_id is None else "on",
    )


@router.get("/incidents/channels")
async def channels(request: Request) -> dict:
    """The channels set up in Settings, names only, for the settings page to pick from."""
    hub = request.app.state.monitoring.hub
    if hub is None:
        return {"channels": []}
    try:
        known = await hub.call("GET", "/internal/channels")
    except (HubUnreachable, HubAnswered):
        raise _fail(
            503, "channels_unknown", "OmniKrux couldn't read the channels now. Try again."
        ) from None
    keep = ("id", "kind", "name")
    return {
        "channels": [
            {k: c.get(k) for k in keep}
            for c in (known or {}).get("channels") or []
            if isinstance(c, dict) and isinstance(c.get("id"), str)
        ]
    }


@router.get("/incidents/settings")
async def get_settings(request: Request) -> IncidentSettings:
    return await _store(request).settings()


@router.put("/incidents/settings")
async def put_settings(body: IncidentSettings, request: Request) -> IncidentSettings:
    hub = request.app.state.monitoring.hub
    if body.channel_id is not None and hub is not None:
        try:
            known = await hub.call("GET", "/internal/channels")
        except (HubUnreachable, HubAnswered):
            raise _fail(
                503, "channels_unknown", "OmniKrux couldn't read the channels now. Try again."
            ) from None
        ids = {c.get("id") for c in (known or {}).get("channels") or [] if isinstance(c, dict)}
        if body.channel_id not in ids:
            raise _fail(422, "unknown_channel", "That channel is not in Settings any more.")
    store = _store(request)

    async def put() -> bool:
        await store.put_settings(body)
        return True

    await _audited(request, "incident_settings", "Incident settings", body.model_dump(), put)
    return body


@router.get("/incidents/{id}")
async def get_incident(id: str, request: Request) -> IncidentDetail:
    return await _detail(request, id)


@router.post("/incidents", status_code=201)
async def open_incident(body: OpenIn, request: Request) -> IncidentDetail:
    store = _store(request)
    at, me = now(), who_of(request)
    telling, lines = first_step(await store.settings(), at, body.tell)
    row = IncidentRow(
        id="",
        title=body.title,
        severity=body.severity,
        opened_at=at,
        by_hand=True,
        link=body.link,
        tries=0,
        **telling,
    )
    opened = line("", at, "opened", f"Opened by {me}", me)
    details = {"severity": body.severity, "tell": body.tell}
    await _audited(
        request, "incident_open", body.title, details, lambda: store.open(row, [opened, *lines])
    )
    return await _detail(request, row.id)


@router.post("/incidents/{id}/take")
async def take(id: str, body: TakeIn, request: Request) -> IncidentDetail:
    row = await _found(request, id)
    if row.closed_at is not None:
        raise _fail(409, "closed", "This incident is closed.")
    at, me = now(), who_of(request)
    text = f"{me} is on it" if not body.over else f"{me} took it over from {body.over}"
    change = lambda: _store(request).change(
        id,
        {"taken_by": me, "taken_at": at},
        line(id, at, "took", text, me),
        taken_by=body.over or None,
        closed_at=None,
    )
    if not await _audited(request, "incident_take", row.title, {"over": body.over}, change):
        fresh = await _found(request, id)
        if fresh.closed_at is not None:
            raise _fail(409, "closed", "This incident is closed.")
        who = fresh.taken_by or "nobody"
        raise _fail(409, "taken", f"{who} has it now.", by=fresh.taken_by)
    return await _detail(request, id)


@router.post("/incidents/{id}/notes", status_code=201)
async def add_note(id: str, body: NoteIn, request: Request) -> IncidentDetail:
    row = await _found(request, id)
    at, me = now(), who_of(request)
    note = line(id, at, "note", body.text, me)
    details = {"length": len(body.text)}
    await _audited(request, "incident_note", row.title, details, lambda: _store(request).add(note))
    return await _detail(request, id)


@router.put("/incidents/{id}/severity")
async def set_severity(id: str, body: SeverityIn, request: Request) -> IncidentDetail:
    row = await _found(request, id)
    if row.severity != body.severity:
        at, me = now(), who_of(request)
        text = f"{me} changed how bad it is from {row.severity} to {body.severity}"
        change = lambda: _store(request).change(
            id,
            {"severity": body.severity},
            line(id, at, "severity", text, me),
            severity=row.severity,
        )
        details = {"from": row.severity, "to": body.severity}
        if not await _audited(request, "incident_severity", row.title, details, change):
            raise _fail(409, "changed", "Someone changed it at the same moment. Reload.")
    return await _detail(request, id)


@router.post("/incidents/{id}/close")
async def close(id: str, body: CloseIn, request: Request) -> IncidentDetail:
    row = await _found(request, id)
    if row.closed_at is not None:
        raise _fail(409, "closed", "This incident is closed already.")
    at, me = now(), who_of(request)
    what = (body.what or "").strip() or None
    values: dict = {"closed_at": at, "closed_by": me, "what": what, "next_at": None}
    if row.seen in ("ok", "gone"):
        values["holds"] = None  # else it holds its target until that is OK once
    text = f"Closed by {me}: {what}" if what else f"Closed by {me}"
    written = line(id, at, "closed", text, me)
    change = lambda: _store(request).change(id, values, written, closed_at=None)
    if not await _audited(request, "incident_close", row.title, {"what": bool(what)}, change):
        raise _fail(409, "closed", "This incident is closed already.")
    return await _detail(request, id)


@router.put("/incidents/{id}/status-page")
async def set_public(id: str, body: PublicIn, request: Request) -> IncidentDetail:
    """Off keeps the words and never touches the incident itself."""
    row = await _found(request, id)
    text = body.text.strip() or None
    if body.show and text is None:
        raise _fail(422, "no_text", "Write what the public should read.")
    values = {"on_status_page": body.show, "public_text": text}
    seen = {"on_status_page": body.was_show, "public_text": body.was_text}
    change = lambda: _store(request).change(id, values, **seen)
    details = {"show": body.show, "text": text}
    if not await _audited(request, "incident_status_page", row.title, details, change):
        raise _fail(409, "changed", "Somebody changed this meanwhile. Look again, then save.")
    return await _detail(request, id)
