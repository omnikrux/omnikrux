"""Destinations for sending (S6d). Viewers and Operators read; Admins add, change, test and
delete. Secrets are write only: answers say `secret_set`. Every change writes its audit record
first.

GET    /siem/destinations              every destination with its state (last sent, queued, dropped)
POST   /siem/destinations              add one {kind, name, enabled, send, config, secret}
PATCH  /siem/destinations/{id}         change any of those (a secret given replaces that field)
DELETE /siem/destinations/{id}         remove it with its queue
POST   /siem/destinations/{id}/test    send one test event now"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from omnikrux.audit.store import AppAuditEntry, AuditUnavailable, actor_of, no_audit_message
from omnikrux.secops.models import SiemDestination, SiemQueued, new_id
from omnikrux.secops.router import WRITE, audited, fail, refuse_cross_origin
from omnikrux.secops.siem import sending
from omnikrux.security.identity import role_check
from omnikrux.stamp import guard

ADDRESS = frozenset({"url", "dce_url", "host", "port", "tenant_id"})
ADMIN = frozenset({"/api/secops/siem/destinations", "/api/secops/siem/destinations/{dest_id}",
                   "/api/secops/siem/destinations/{dest_id}/test"})  # fmt: skip
router = APIRouter(prefix="/api/secops/siem/destinations",
                   dependencies=[Depends(refuse_cross_origin), Depends(role_check("secops", admin=ADMIN))])  # fmt: skip
Name = Annotated[str, Field(min_length=1, max_length=200)]
Value = Annotated[str, Field(max_length=20000)]


class Send(BaseModel):
    findings: bool = True
    audit: bool = True


class DestBody(BaseModel):
    kind: Literal["wazuh", "splunk", "elastic", "sentinel", "syslog"]
    name: Name
    enabled: bool = True
    send: Send = Send()
    config: dict[str, str | int | None] = {}
    secret: dict[str, Value] = {}


class SendPatch(BaseModel):
    findings: bool | None = None
    audit: bool | None = None


class DestPatch(BaseModel):
    """Only what the person changed: what is left out keeps what is stored (X150c)."""

    name: Name | None = None
    enabled: bool | None = None
    send: SendPatch | None = None
    config: dict[str, str | int | None] | None = None
    secret: dict[str, Value] | None = None


def refuse(exc: sending.Invalid):
    return fail(422, "destination_invalid", str(exc))


async def stored(session, dest_id: str) -> SiemDestination:
    row = await session.get(SiemDestination, dest_id)
    if row is None:
        raise fail(404, "no_destination", "There is no such destination.")
    return row


@router.get("")
async def listing(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        rows = await session.scalars(select(SiemDestination).order_by(SiemDestination.created_at))
        return {"items": [await sending.out(session, r) for r in rows]}


@router.post("", dependencies=WRITE)
async def add(request: Request, body: DestBody) -> dict:
    state = request.app.state
    try:
        config, secret = sending.clean(body.kind, body.config, body.secret)
    except sending.Invalid as exc:
        raise refuse(exc) from None

    async def work() -> dict:
        async with state.sessionmaker() as session:
            row = SiemDestination(id=new_id("dst"), kind=body.kind, name=body.name.strip(), enabled=body.enabled,
                                  send_findings=body.send.findings, send_audit=body.send.audit, config=config,
                                  secret=sending.seal(state, secret), created_by=actor_of(request))  # fmt: skip
            session.add(row)
            await session.commit()
            return await sending.out(session, row)

    return await audited(request, "secops_siem_destination_add", "siem destination", body.name,
                         {"kind": body.kind, "send": body.send.model_dump()}, work)  # fmt: skip


@router.patch("/{dest_id}", dependencies=WRITE)
async def change(request: Request, dest_id: str, body: DestPatch) -> dict:
    async with guard(
        f"destination:{dest_id}"
    ):  # the merge with what is stored and the write are one step
        return await _change(request, dest_id, body)


async def _change(request: Request, dest_id: str, body: DestPatch) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        row = await stored(session, dest_id)
        old_secret, given = sending.unseal(state, row), body.secret or {}
        moved = any(k in ADDRESS and v != row.config.get(k) for k, v in (body.config or {}).items())
        if moved and not set(old_secret) <= set(given):
            # else an Admin could point the stored token at their own host and read it from the test
            raise fail(
                422, "destination_invalid", "Changing the address needs the secret entered again."
            )
        try:
            config, secret = sending.clean(row.kind, {**row.config, **(body.config or {})},
                                           {**old_secret, **given})  # fmt: skip
        except sending.Invalid as exc:
            raise refuse(exc) from None
        kind, name = row.kind, row.name

    async def work() -> dict:
        async with state.sessionmaker() as session:
            row = await stored(session, dest_id)
            row.config, row.secret = config, sending.seal(state, secret)
            if body.name is not None:
                row.name = body.name.strip()
            if body.enabled is not None:
                row.enabled = body.enabled
                if body.enabled:
                    row.retry_at = None  # turned on again: try at once
            if body.send is not None:
                if body.send.findings is not None:
                    row.send_findings = body.send.findings
                if body.send.audit is not None:
                    row.send_audit = body.send.audit
            await session.commit()
            return await sending.out(session, row)

    return await audited(request, "secops_siem_destination_change", "siem destination", name,
                         {"kind": kind, "fields": sorted(body.model_dump(exclude_none=True)),
                          "secret_changed": bool(body.secret)}, work)  # fmt: skip


@router.delete("/{dest_id}", dependencies=WRITE)
async def remove(request: Request, dest_id: str) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        row = await stored(session, dest_id)
        kind, name = row.kind, row.name

    async def work() -> dict:
        async with state.sessionmaker() as session:
            await session.execute(delete(SiemQueued).where(SiemQueued.destination_id == dest_id))
            await session.execute(delete(SiemDestination).where(SiemDestination.id == dest_id))
            await session.commit()
        return {"deleted": True}

    return await audited(request, "secops_siem_destination_remove", "siem destination", name,
                         {"kind": kind}, work)  # fmt: skip


@router.post("/{dest_id}/test")
async def test(request: Request, dest_id: str) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        row = await stored(session, dest_id)

    entry = AppAuditEntry(actor_of(request), "secops", "secops_siem_destination_test",
                          "siem destination", row.name, {"kind": row.kind})  # fmt: skip
    try:
        record = await state.audit.begin_app(entry)
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None
    result = await sending.test_event(state, row)
    await state.audit.finish(record, "succeeded" if result["ok"] else "failed", result["error"])
    return result
