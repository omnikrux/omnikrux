"""The website check routes (M22): read with Viewer, "check now" with Operator, make, change and
delete with Admin (`roles.py`), because they make the server call an address. Below Admin an
address shows only its scheme and host: it may hold a key."""

from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from omnikrux.monitoring.addresses import BLOCKED, resolves_blocked
from omnikrux.monitoring.audit import begin_change, finish_change
from omnikrux.monitoring.checks.store import CheckStore, overdue
from omnikrux.monitoring.made import who_of
from omnikrux.monitoring.models import CheckChangeRow, CheckRow, now, utc
from omnikrux.security.identity import can, identity_of

router = APIRouter()
MOST = 200
RUN_EVERY = timedelta(seconds=10)


class CheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    url: str = Field(min_length=1, max_length=2000)
    every_minutes: Literal[1, 5, 15, 60] = 5
    expect_status: int | None = Field(default=None, ge=100, le=599)
    expect_text: str | None = Field(default=None, max_length=200)
    cert_days: int = Field(default=14, ge=0, le=90)
    severity: Literal["critical", "warning"] = "critical"
    paused: bool = False

    @field_validator("name", "url")
    @classmethod
    def _stripped(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("This can't be empty.")
        return value.strip()

    @field_validator("url")
    @classmethod
    def _web(cls, value: str) -> str:
        try:
            parts = urlsplit(value)
            ok = parts.scheme in ("http", "https") and parts.hostname
            if ok:
                parts.port  # noqa: B018  (a port above 65535 raises ValueError)
                parts.hostname.encode("idna")  # a host label over 63 characters raises
        except ValueError:  # UnicodeError is one
            ok = False
        if not ok:
            raise ValueError("Give a web address that starts with http:// or https://.")
        return value

    @field_validator("expect_text")
    @classmethod
    def _text(cls, value: str | None) -> str | None:
        return value or None


class CheckOut(BaseModel):
    id: str
    name: str
    url: str  # only scheme and host below Admin
    url_hidden: bool
    every_minutes: int
    expect_status: int | None
    expect_text: str | None
    cert_days: int
    severity: str
    paused: bool
    state: Literal["new", "ok", "failing", "cert_soon"]
    state_since: datetime | None
    overdue: bool  # OmniKrux has not looked for longer than two intervals
    last_at: datetime | None
    last_ok_at: datetime | None
    last_status: int | None
    last_ms: int | None
    last_error: str | None
    cert_ends_at: datetime | None
    created_by: str | None


class CheckChange(BaseModel):
    id: int
    at: datetime
    state: str
    text: str


class CheckDetail(CheckOut):
    changes: list[CheckChange]
    incident_id: str | None


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _store(request: Request) -> CheckStore:
    return request.app.state.monitoring.checks


def _admin(request: Request) -> bool:
    if identity_of(request) is None and not request.app.state.settings.join_key:
        return True  # the all-in-one process has no one to check
    return can(identity_of(request), "monitoring", "admin")


def _out(row: CheckRow, admin: bool, at: datetime) -> CheckOut:
    parts = urlsplit(row.url)
    return CheckOut(
        id=row.id,
        name=row.name,
        url=row.url if admin else f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}",
        url_hidden=not admin,
        every_minutes=row.every_minutes,
        expect_status=row.expect_status,
        expect_text=row.expect_text,
        cert_days=row.cert_days,
        severity=row.severity,
        paused=row.paused,
        state=row.state,  # type: ignore[arg-type]
        state_since=utc(row.state_since),
        overdue=overdue(row, at),
        last_at=utc(row.last_at),
        last_ok_at=utc(row.last_ok_at),
        last_status=row.last_status,
        last_ms=row.last_ms,
        last_error=row.last_error,
        cert_ends_at=utc(row.cert_ends_at),
        created_by=row.created_by,
    )


def _change(row: CheckChangeRow) -> CheckChange:
    return CheckChange(id=row.id, at=utc(row.at), state=row.state, text=row.text)  # type: ignore[arg-type]


async def _found(request: Request, id: str) -> CheckRow:
    row = await _store(request).get(id)
    if row is None:
        raise _fail(404, "not_found", "That check is not there.")
    return row


async def _allowed(url: str) -> None:
    if await resolves_blocked(url):
        raise _fail(422, "blocked_address", BLOCKED)


def _details(body: CheckIn) -> dict:
    # names and settings, never the path or key of the address
    return {"host": urlsplit(body.url).hostname, "every_minutes": body.every_minutes}


async def _audited(request, action, name, details, change):
    record = await begin_change(request, action, "check", name, details)
    try:
        done = await change()
    except BaseException:
        await finish_change(request, record, False, "failed")
        raise
    if done is None or done is False:  # gone while the change was made: it did not happen
        await finish_change(request, record, False, "not found")
        return done
    await finish_change(request, record, True)
    return done


@router.get("/checks")
async def list_checks(request: Request) -> list[CheckOut]:
    admin, at = _admin(request), now()
    return [_out(r, admin, at) for r in await _store(request).list()]


@router.post("/checks", status_code=201)
async def add_check(body: CheckIn, request: Request) -> CheckOut:
    store = _store(request)
    if len(await store.list()) >= MOST:
        raise _fail(422, "too_many", f"There can be {MOST} checks. Delete one first.")
    await _allowed(body.url)
    at = now()
    values = {**body.model_dump(), "created_by": who_of(request)}
    row = await _audited(
        request, "check_add", body.name, _details(body), lambda: store.add(values, at)
    )
    return _out(row, True, at)


@router.get("/checks/{id}")
async def get_check(id: str, request: Request) -> CheckDetail:
    row = await _found(request, id)
    store = request.app.state.monitoring.incidents
    held = await store.holding(f"check:{id}") or await store.holding(f"check:{id}:cert")
    changes = [_change(c) for c in await _store(request).changes(id)]
    return CheckDetail(
        **_out(row, _admin(request), now()).model_dump(),
        changes=changes,
        incident_id=held.id if held is not None else None,
    )


@router.put("/checks/{id}")
async def change_check(id: str, body: CheckIn, request: Request) -> CheckOut:
    row = await _found(request, id)
    if body.url != row.url:
        await _allowed(body.url)
    at = now()
    values = body.model_dump()
    done = await _audited(
        request,
        "check_change",
        body.name,
        _details(body),
        lambda: _store(request).change(id, values, at),
    )
    if done is None:
        raise _fail(404, "not_found", "That check is not there.")
    return _out(done, True, at)


@router.delete("/checks/{id}", status_code=204)
async def delete_check(id: str, request: Request) -> None:
    row = await _found(request, id)
    await _audited(
        request,
        "check_remove",
        row.name,
        {"host": urlsplit(row.url).hostname},
        lambda: _store(request).remove(id),
    )


@router.post("/checks/{id}/run")
async def run_now(id: str, request: Request) -> CheckOut:
    row = await _found(request, id)
    at = now()
    last = utc(row.last_at)
    if last is not None and at - last < RUN_EVERY:
        raise _fail(429, "too_soon", "It was checked a moment ago. Wait a few seconds.")
    if row.paused:
        raise _fail(409, "paused", "The check is paused.")
    await request.app.state.monitoring.check_runner.run_now(id)
    return _out(await _found(request, id), _admin(request), now())
