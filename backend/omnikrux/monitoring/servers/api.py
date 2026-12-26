"""The plain server routes (M26): read with Viewer, write with Operator (`roles.py`). The key a
server sends is shown once, in the answers to "add" and "new key", and kept only as its digest."""

import ipaddress
import json
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.audit import begin_change, finish_change
from omnikrux.monitoring.checks.api import _new_secret
from omnikrux.monitoring.made import who_of
from omnikrux.monitoring.models import ServerRow, now, utc
from omnikrux.monitoring.servers.prometheus import from_sources
from omnikrux.monitoring.servers.store import (
    DEFAULT_LIMITS,
    KEY,
    KINDS,
    MOST,
    ServerStore,
    silent,
)

router = APIRouter()


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid")

    silent_minutes: int | None = Field(default=DEFAULT_LIMITS["silent_minutes"], ge=3, le=1440)
    disk: int | None = Field(default=DEFAULT_LIMITS["disk"], ge=50, le=99)
    memory: int | None = Field(default=DEFAULT_LIMITS["memory"], ge=50, le=100)
    cpu: int | None = Field(default=None, ge=50, le=100)
    temperature: int | None = Field(default=None, ge=40, le=110)


class ServerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    limits: Limits = Limits()
    paused: bool = False

    @field_validator("name")
    @classmethod
    def _stripped(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("This can't be empty.")
        return value.strip()


class ServerOut(BaseModel):
    id: str
    name: str
    state: Literal["waiting", "ok", "silent"]
    state_since: datetime | None
    last_at: datetime | None
    paused: bool
    limits: Limits
    facts: dict
    latest: dict
    created_by: str | None
    created_at: datetime


class ServerCreated(ServerOut):
    key: str
    commands: list[str]


class ServerDetail(ServerOut):
    incidents: dict[str, str]  # kind ("silent", "disk", ...) to the open incident's id


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _store(request: Request) -> ServerStore:
    return request.app.state.monitoring.servers


def _out(row: ServerRow, judged: bool = True) -> ServerOut:
    # with the alert engine off nobody judges the silence, so the list reads it from the time
    quiet = (
        not judged and row.state == "ok" and silent(row, now(), datetime.min.replace(tzinfo=UTC))
    )
    return ServerOut(
        id=row.id,
        name=row.name,
        state="silent" if quiet else row.state,  # type: ignore[arg-type]
        state_since=utc(row.last_at if quiet else row.state_since),
        last_at=utc(row.last_at),
        paused=row.paused,
        limits=Limits(**json.loads(row.limits)),
        facts=json.loads(row.facts),
        latest=json.loads(row.latest),
        created_by=row.created_by,
        created_at=utc(row.created_at),  # type: ignore[arg-type]
    )


async def _found(request: Request, id: str) -> ServerRow:
    row = await _store(request).get(id)
    if row is None:
        raise _fail(404, "not_found", "That server is not there.")
    return row


def _refused(done: object) -> None:
    if done == "too_many":
        raise _fail(422, "too_many", f"There can be {MOST} servers. Delete one first.")
    if done == "name_taken":
        raise _fail(409, "name_taken", "Another server has this name.")
    if done is None or done is False:
        raise _fail(404, "not_found", "That server is not there.")


async def _audited(request, action, name, details, change):
    record = await begin_change(request, action, "server", name, details)
    try:
        done = await change()
    except BaseException:
        await finish_change(request, record, False, "failed")
        raise
    if isinstance(done, str) or done is None or done is False:
        await finish_change(request, record, False, done if isinstance(done, str) else "not found")
        return done
    await finish_change(request, record, True)
    return done


def usable(address: str) -> bool:
    """The program's own rule (hub/server_report.py has the same): https, or http when local."""
    parts = urlsplit(address)
    if parts.scheme == "https":
        return True
    host = parts.hostname or ""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host == "localhost" or host.endswith(".localhost")
    return ip.is_private or ip.is_loopback


async def _commands(request: Request) -> list[str]:
    """The two commands that install the program. 409 in plain words when the hub cannot take
    reports or has no public address."""
    hub = request.app.state.monitoring.hub
    old = _fail(409, "hub_old", "Update the hub first")
    if hub is None:
        raise old
    try:
        answer = await hub.call("GET", "/internal/public-address")
    except (HubUnreachable, HubAnswered):
        raise _fail(
            503, "hub_unreachable", "OmniKrux could not reach the hub. Try again."
        ) from None
    if not answer.get("servers"):
        raise old
    if not answer.get("saved"):
        raise _fail(409, "no_public_address", "Set the public address first, in Settings")
    base = answer["address"].rstrip("/")
    if not usable(base):
        raise _fail(
            409, "https_needed", "Servers need an https public address, or a local one, in Settings"
        )
    return [
        f"curl -fsSL {base}/server/install.sh -o omnikrux-server.sh",
        "sudo sh omnikrux-server.sh",
    ]


def _details(body: ServerIn) -> dict:
    return {"limits": body.limits.model_dump(), "paused": body.paused}


@router.get("/servers")
async def list_servers(request: Request) -> list[ServerOut]:
    judged = request.app.state.monitoring.incident_watch.enabled
    return [_out(r, judged) for r in await _store(request).list()]


@router.get("/servers/from-sources")
async def servers_from_sources(request: Request, find: str = Query("", max_length=100)) -> dict:
    """The servers each connected Prometheus knows (M27); a source that fails says so, alone."""
    return {"sources": await from_sources(request.app.state.monitoring, find)}


@router.post("/servers", status_code=201)
async def add_server(body: ServerIn, request: Request) -> ServerCreated:
    commands = await _commands(request)
    key, digest = _new_secret()
    values = {**body.model_dump(), "created_by": who_of(request)}
    row = await _audited(
        request,
        "server_add",
        body.name,
        _details(body),
        lambda: _store(request).add(values, digest, now()),
    )
    _refused(row)
    return ServerCreated(**_out(row).model_dump(), key=key, commands=commands)


@router.get("/servers/{id}")
async def get_server(id: str, request: Request) -> ServerDetail:
    row = await _found(request, id)
    incidents = request.app.state.monitoring.incidents
    held = {k: await incidents.holding(f"{KEY}{id}:{k}") for k in KINDS}
    judged = request.app.state.monitoring.incident_watch.enabled
    return ServerDetail(
        **_out(row, judged).model_dump(),
        incidents={k: i.id for k, i in held.items() if i is not None},
    )


@router.put("/servers/{id}")
async def change_server(id: str, body: ServerIn, request: Request) -> ServerOut:
    await _found(request, id)
    values = body.model_dump()
    done = await _audited(
        request,
        "server_change",
        body.name,
        _details(body),
        lambda: _store(request).change(id, values),
    )
    _refused(done)
    return _out(done)


@router.delete("/servers/{id}", status_code=204)
async def delete_server(id: str, request: Request) -> None:
    row = await _found(request, id)
    _refused(
        await _audited(request, "server_remove", row.name, {}, lambda: _store(request).remove(id))
    )


@router.post("/servers/{id}/key")
async def new_key(id: str, request: Request) -> ServerCreated:
    """A new key: the old one stops at once."""
    row = await _found(request, id)
    commands = await _commands(request)
    key, digest = _new_secret()
    _refused(
        await _audited(
            request, "server_key", row.name, {}, lambda: _store(request).new_key(id, digest)
        )
    )
    return ServerCreated(**_out(await _found(request, id)).model_dump(), key=key, commands=commands)


@router.get("/servers/{id}/history")
async def history(id: str, request: Request, hours: int = Query(24)) -> dict:
    if hours not in (1, 24, 168, 720):
        raise _fail(422, "bad_span", "Pick 1, 24, 168 or 720 hours.")
    await _found(request, id)
    return await _store(request).history(id, hours, now())
