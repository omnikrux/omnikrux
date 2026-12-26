"""The website check routes (M22): read with Viewer, "check now" with Operator, make, change and
delete with Admin (`roles.py`), because they make the server call an address. Below Admin an
address shows only its scheme and host: it may hold a key."""

import asyncio
import hashlib
import re
import secrets
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from omnikrux import team
from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.addresses import BLOCKED, instructions_link, resolves_blocked
from omnikrux.monitoring.alerts.contact_points.types import UnknownContactPoint
from omnikrux.monitoring.audit import begin_change, finish_change
from omnikrux.monitoring.checks import certdates
from omnikrux.monitoring.checks.report import previous_month
from omnikrux.monitoring.checks.store import CHAIN, CheckStore, overdue
from omnikrux.monitoring.made import who_of
from omnikrux.monitoring.models import CheckChangeRow, CheckRow, now, utc
from omnikrux.security.identity import can, identity_of

router = APIRouter()
MOST = 200
RUN_EVERY = timedelta(seconds=10)


class CheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["web", "job"] = "web"
    name: str = Field(min_length=1, max_length=100)
    url: str = Field(default="", max_length=2000)
    every_minutes: int = Field(default=5, ge=1, le=50400)  # a job: up to 35 days
    grace_minutes: int | None = Field(default=None, ge=1, le=1440)
    expect_status: int | None = Field(default=None, ge=100, le=599)
    expect_text: str | None = Field(default=None, max_length=200)
    cert_days: int = Field(default=14, ge=0, le=90)
    severity: Literal["critical", "warning"] = "critical"
    paused: bool = False
    instructions_url: str | None = None
    through_id: str | None = Field(default=None, max_length=40)
    cert_owner_id: str | None = Field(default=None, max_length=64)  # X231: the date in Calendar

    @field_validator("instructions_url")
    @classmethod
    def _instructions(cls, value: str | None) -> str | None:
        return instructions_link(value)

    @field_validator("name", "url")
    @classmethod
    def _stripped(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("This can't be empty.")
        return value.strip()

    @model_validator(mode="after")
    def _kind(self) -> "CheckIn":
        if self.kind == "web":
            if not self.url:
                raise ValueError("This can't be empty.")
            if self.every_minutes not in (1, 5, 15, 60):
                raise ValueError("Pick 1, 5, 15 or 60 minutes.")
            if self.grace_minutes is not None:
                raise ValueError("Only a job waits before telling.")
            if self.cert_owner_id and not self.url.startswith("https://"):
                raise ValueError("Only an https address has a certificate.")
        else:
            if self.every_minutes < 5 or self.grace_minutes is None:
                raise ValueError("A job needs how often it runs (5 minutes or more) and a wait.")
            if self.model_fields_set & {
                "url",
                "expect_status",
                "expect_text",
                "cert_days",
                "cert_owner_id",
            }:
                raise ValueError("A job has no address to call, status, text or certificate.")
        return self

    @field_validator("url")
    @classmethod
    def _web(cls, value: str) -> str:
        if not value:
            return value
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
    kind: Literal["web", "job"]
    grace_minutes: int | None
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
    instructions_url: str | None = None
    through_id: str | None = None
    through_name: str | None = None
    cert_owner_id: str | None = None
    cert_calendar: Literal["in", "waiting"] | None = None  # the date in Calendar, when asked for
    behind: str | None = None  # the name of the check it is down behind, when one incident holds it


class CheckCreated(CheckOut):
    """The only answers that hold a job's address: right after it is made, and a new address."""

    ping_url: str | None = None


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


def _out(row: CheckRow, admin: bool, at: datetime, names=None, behind=None) -> CheckOut:
    parts = urlsplit(row.url)
    return CheckOut(
        through_name=(names or {}).get(row.through_id),
        behind=behind,
        id=row.id,
        kind=row.kind,  # type: ignore[arg-type]
        grace_minutes=row.grace_minutes,
        name=row.name,
        url=row.url
        if admin or row.kind == "job"
        else f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}",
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
        instructions_url=row.instructions_url,
        through_id=row.through_id,
        cert_owner_id=row.cert_owner_id,
        cert_calendar=_in_calendar(row),
    )


def _in_calendar(row: CheckRow) -> str | None:
    if row.cert_owner_id is None:
        return None
    held = bool(row.cert_date_sent)
    return "in" if held and row.cert_date_next in (None, row.cert_date_sent) else "waiting"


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
    host = urlsplit(body.url).hostname if body.kind == "web" else "job"
    return {
        "host": host,
        "every_minutes": body.every_minutes,
        "through": body.through_id is not None,
    }


async def _owner(request: Request, body: CheckIn, row: CheckRow | None = None) -> None:
    """A new owner of the date is a person in OmniKrux, and the one saving may put a date in
    Calendar (Calendar says so; if it cannot answer the save goes on and the date waits)."""
    owner = body.cert_owner_id
    if owner is None or (row is not None and row.cert_owner_id == owner):
        return
    hub = request.app.state.monitoring.hub
    if hub is None:
        raise _fail(409, "no_calendar", "Calendar cannot be reached from here.")
    await team.resolve(hub, owner)
    try:
        await hub.call("POST", certdates.PATH, {"items": []}, person=identity_of(request))
    except HubAnswered as exc:
        if exc.status == 403:
            detail = exc.detail if isinstance(exc.detail, dict) else {}
            raise _fail(403, "operator_needed", detail.get("message") or "Calendar said no.")
    except HubUnreachable:
        pass


async def _through(store: CheckStore, id: str | None, through_id: str | None) -> None:
    """The check named must be a website check, and the chain from it must not come back to
    this check (also when it was made in two steps) nor be longer than CHAIN."""
    if through_id is None:
        return
    by = {r.id: r for r in await store.list()}
    ahead, seen = by.get(through_id), []
    if ahead is None or ahead.kind != "web":
        raise _fail(422, "bad_through", "Pick a website check to reach this one through.")
    while ahead is not None:
        if ahead.id == id:
            raise _fail(422, "circle", "That would make a circle: it is reached through this one.")
        seen.append(ahead.id)
        ahead = by.get(ahead.through_id) if ahead.through_id else None
        if len(seen) > CHAIN or (ahead is not None and ahead.id in seen):
            raise _fail(422, "too_long", f"A check can be reached through at most {CHAIN} others.")


async def _behind(request: Request, rows: list[CheckRow], row: CheckRow, at: datetime):
    """The name of the check in whose incident this one's failure is written, if any."""
    if row.through_id is None or row.state != "failing" or row.paused:
        return None
    by, incidents = {r.id: r for r in rows}, request.app.state.monitoring.incidents
    if await incidents.holding(f"check:{row.id}") is not None:
        return None  # it has its own incident: it is not written on another
    cur = row.through_id
    for _ in range(CHAIN):
        above = by.get(cur)
        if above is None or above.paused or above.state != "failing" or overdue(above, at):
            return None
        if await request.app.state.monitoring.quiet.for_check(at, above.name) is not None:
            return None  # the same rule as the watch: a quiet window links nothing
        held = await incidents.holding(f"check:{above.id}")
        if held is not None:
            return above.name
        cur = above.through_id
    return None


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


async def _ping_base(request: Request) -> str:
    """The hub's public address, for the address of a job. 409 in plain words when the hub
    cannot take calls or has no address saved."""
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
    if not answer.get("ping"):
        raise old
    if not answer.get("saved"):
        raise _fail(409, "no_public_address", "Set the public address first, in Settings")
    return answer["address"].rstrip("/") + "/ping/"


def _new_secret() -> tuple[str, str]:
    secret = secrets.token_urlsafe(32)  # the hub's own `new_secret`: 43 URL-safe characters
    return secret, hashlib.sha256(secret.encode()).hexdigest()


@router.get("/checks")
async def list_checks(request: Request) -> list[CheckOut]:
    admin, at = _admin(request), now()
    rows = await _store(request).list()
    names = {r.id: r.name for r in rows}
    return [_out(r, admin, at, names, await _behind(request, rows, r, at)) for r in rows]


@router.post("/checks", status_code=201)
async def add_check(body: CheckIn, request: Request) -> CheckCreated:
    store = _store(request)
    if len(await store.list()) >= MOST:
        raise _fail(422, "too_many", f"There can be {MOST} checks. Delete one first.")
    values = {**body.model_dump(), "created_by": who_of(request)}
    base = None
    if body.kind == "job":
        base = await _ping_base(request)
        secret, values["secret_digest"] = _new_secret()
    else:
        await _allowed(body.url)
    await _through(store, None, body.through_id)
    await _owner(request, body)
    at = now()
    row = await _audited(
        request, "check_add", body.name, _details(body), lambda: store.add(values, at)
    )
    return CheckCreated(
        **_out(row, True, at).model_dump(), ping_url=base + secret if base else None
    )


class UptimeOut(BaseModel):
    id: str
    name: str
    percent: float | None  # cut to two decimals; null when nothing was measured
    down_seconds: int
    planned_seconds: int
    measured_percent: float | None  # null: nothing to say yet
    since: str | None  # the first day counted, when that is inside this month
    incidents: int
    longest_seconds: int


@router.get("/checks/uptime")
async def uptime(request: Request, month: str | None = None) -> list[UptimeOut]:
    """Website checks only: a job calls in, so there is no time to count."""
    at = now()
    month = month or f"{at:%Y-%m}"
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise _fail(422, "bad_month", "Give the month as year and month, like 2027-01.")
    return [UptimeOut(**r) for r in await _store(request).uptime(month, at)]


class ReportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on: bool
    contact_point_id: str | None = Field(default=None, max_length=40)


@router.get("/checks/report")
async def get_report(request: Request) -> dict:
    return await request.app.state.monitoring.uptime_report.get()


@router.put("/checks/report")
async def put_report(body: ReportIn, request: Request) -> dict:
    report = request.app.state.monitoring.uptime_report
    try:
        await _audited(
            request,
            "check_report",
            "Monthly uptime mail",
            {"on": body.on},
            lambda: report.put(body.on, body.contact_point_id, now()),
        )
    except UnknownContactPoint:
        raise _fail(422, "bad_contact_point", "That contact point is not there.") from None
    except ValueError as exc:
        raise _fail(422, "not_email", str(exc)) from None
    return await report.get()


@router.post("/checks/report/send")
async def send_report(request: Request) -> dict:
    """Last month's mail now, to the contact point saved."""
    report = request.app.state.monitoring.uptime_report
    saved = await report.get()
    if saved["contact_point_id"] is None:
        raise _fail(409, "no_contact_point", saved["last_error"] or "Pick a contact point first.")
    at = now()
    month = previous_month(at)
    problem, counted = await report.send(month, at, tries=1)  # the user can press again
    if counted:  # some people got it: the monthly round must not send it again
        await report.mark_sent(month)
    if problem:
        raise _fail(502, "not_sent", problem)
    return await report.get()


class ImportIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checks: list[CheckIn] = Field(min_length=1, max_length=MOST)


@router.post("/checks/import", status_code=201)
async def import_checks(body: ImportIn, request: Request) -> dict:
    """All or nothing. One that is already there (same name and address; a job: same name) is
    left out and counted, so the same file twice adds nothing. A job's new address is in the
    answer once, here."""
    if any(c.cert_owner_id for c in body.checks):
        raise _fail(422, "no_owner", "An import cannot put a certificate date in Calendar.")
    if any(c.through_id for c in body.checks):
        raise _fail(
            422, "no_through", "An import cannot set which check a website is reached through."
        )
    store = _store(request)
    have = {(r.name, r.url if r.kind == "web" else "") for r in await store.list()}
    fresh = []
    for c in body.checks:  # also the same row twice in one file
        key = (c.name, c.url if c.kind == "web" else "")
        if key not in have:
            have.add(key)
            fresh.append(c)
    if len(await store.list()) + len(fresh) > MOST:
        raise _fail(422, "too_many", f"There can be {MOST} checks. Delete one first.")

    async def allowed(c: CheckIn) -> None:
        if await resolves_blocked(c.url):
            raise _fail(422, "blocked_address", f"{c.name}: {BLOCKED}")

    await asyncio.gather(*(allowed(c) for c in fresh if c.kind == "web"))
    base = await _ping_base(request) if any(c.kind == "job" for c in fresh) else None
    who, at = who_of(request), now()
    secrets: list[str | None] = []
    rows = []
    for c in fresh:
        values = {**c.model_dump(), "created_by": who}
        secret = None
        if c.kind == "job":
            secret, values["secret_digest"] = _new_secret()
        secrets.append(secret)
        rows.append(values)
    made = []

    async def add_all():
        for row, secret in zip(await store.add_many(rows, at), secrets, strict=True):
            made.append(
                {"id": row.id, "name": row.name, "ping_url": base + secret if secret else None}
            )
        return True

    if fresh:
        await _audited(request, "check_import", "Imported checks", {"count": len(fresh)}, add_all)
    return {"added": made, "skipped": len(body.checks) - len(fresh)}


@router.get("/checks/{id}")
async def get_check(id: str, request: Request) -> CheckDetail:
    row = await _found(request, id)
    store = request.app.state.monitoring.incidents
    held = await store.holding(f"check:{id}") or await store.holding(f"check:{id}:cert")
    changes = [_change(c) for c in await _store(request).changes(id)]
    rows, at = await _store(request).list(), now()
    return CheckDetail(
        **_out(
            row,
            _admin(request),
            at,
            {r.id: r.name for r in rows},
            await _behind(request, rows, row, at),
        ).model_dump(),
        changes=changes,
        incident_id=held.id if held is not None else None,
    )


@router.put("/checks/{id}")
async def change_check(id: str, body: CheckIn, request: Request) -> CheckOut:
    row = await _found(request, id)
    if body.kind != row.kind:
        raise _fail(
            422, "wrong_kind", "A website check and a job cannot be turned into each other."
        )
    if body.url != row.url:
        await _allowed(body.url)
    await _through(_store(request), id, body.through_id)
    await _owner(request, body, row)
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
async def delete_check(id: str, request: Request, clear: bool = False) -> None:
    """Others reached through it stop being (that is asked first: `clear=true` says yes)."""
    row = await _found(request, id)
    others = await _store(request).behind(id)
    if others and not clear:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "others_go_through",
                "message": "Other checks are reached through this one. Deleting it clears that.",
                "names": others[:20],
            },
        )
    await _audited(
        request,
        "check_remove",
        row.name,
        {"host": urlsplit(row.url).hostname, "cleared": len(others)},
        lambda: _store(request).remove(id),
    )
    hub = request.app.state.monitoring.hub
    if (
        row.cert_owner_id or row.cert_date_sent is not None
    ) and hub is not None:  # its date goes from Calendar too
        # shortcut: if Calendar is off now the key date stays, and a person can delete it there
        await certdates.send(hub, [{"source_id": id, "date": None}])


@router.post("/checks/{id}/address")
async def new_address(id: str, request: Request) -> CheckCreated:
    """A new secret for a job: the old address stops at once."""
    row = await _found(request, id)
    if row.kind != "job":
        raise _fail(409, "not_a_job", "Only a job has an address to call.")
    base = await _ping_base(request)
    secret, digest = _new_secret()
    await _audited(
        request,
        "check_change",
        row.name,
        {"host": "job", "new_address": True},
        lambda: _store(request).new_address(id, digest),
    )
    return CheckCreated(
        **_out(await _found(request, id), True, now()).model_dump(), ping_url=base + secret
    )


@router.post("/checks/{id}/run")
async def run_now(id: str, request: Request) -> CheckOut:
    row = await _found(request, id)
    if row.kind == "job":
        raise _fail(409, "job", "A job is not called by OmniKrux: it calls in.")
    at = now()
    last = utc(row.last_at)
    if last is not None and at - last < RUN_EVERY:
        raise _fail(429, "too_soon", "It was checked a moment ago. Wait a few seconds.")
    if row.paused:
        raise _fail(409, "paused", "The check is paused.")
    await request.app.state.monitoring.check_runner.run_now(id)
    return _out(await _found(request, id), _admin(request), now())
