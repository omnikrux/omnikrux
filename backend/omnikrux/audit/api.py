"""GET /api/audit: the audit log, newest first; its retention, chain check and export."""

import csv
import io
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime, BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.asyncutil import finish_even_if_cancelled
from omnikrux.audit.store import (
    FORMULA_START,
    HOW_TO_CHECK,
    AppAuditEntry,
    AuditLog,
    AuditPage,
    AuditUnavailable,
    ChainStatus,
    actor_of,
    no_audit_message,
)
from omnikrux.config import Settings
from omnikrux.hub.models import COMPLIANCE_KEY, HubSetting

log = logging.getLogger(__name__)

router = APIRouter()

MAX_LIMIT = 500
KEEP_KEY = "audit_keep_days"
AUDIT_HOLD_KEY = "audit_period_start"
KEEP_DEFAULT = 400  # a 12 month SOC 2 period plus margin
KEEP_MIN = 90
KEEP_MIN_STRICT = 400  # compliance mode: a 12 month audit period plus margin
KEEP_MAX = 36500
KeepSource = Literal["environment", "settings", "default"]


async def open_audit_period_days(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """Days since the earliest open audit period began, as the Compliance app last said."""
    async with sessionmaker() as session:
        row = await session.get(HubSetting, AUDIT_HOLD_KEY)
    return (datetime.now(UTC).date() - date.fromisoformat(row.value)).days + 1 if row else 0


async def keep_floor(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """The shortest retention allowed: longer in compliance mode."""
    async with sessionmaker() as session:
        row = await session.get(HubSetting, COMPLIANCE_KEY)
    on = row is not None and json.loads(row.value).get("on")
    # an open period holds its records even after compliance mode is turned off
    base = KEEP_MIN_STRICT if on else KEEP_MIN
    return max(base, await open_audit_period_days(sessionmaker))


async def keep_setting(
    settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]
) -> tuple[int, KeepSource]:
    """How many days finished records are kept (0: for ever), and where that comes from. A value
    under the floor (the environment's too) is raised to it."""
    if settings.audit_keep_days is not None:
        days, source = settings.audit_keep_days, "environment"
    else:
        async with sessionmaker() as session:
            row = await session.get(HubSetting, KEEP_KEY)
        days, source = (int(row.value), "settings") if row else (KEEP_DEFAULT, "default")
    return (max(days, await keep_floor(sessionmaker)) if days else 0), source


async def keep_days(settings: Settings, sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    return (await keep_setting(settings, sessionmaker))[0]


def _unreadable(what: str, exc: Exception) -> HTTPException:
    log.warning("Could not read the audit %s (%s)", what, type(exc).__name__)
    return HTTPException(
        status_code=503, detail="The audit log can't be read right now. Try again."
    )


@router.get("/api/audit/size")
async def audit_size(request: Request) -> dict[str, int | str]:
    """How much the log holds, and how long it keeps finished records (0: for ever)."""
    audit: AuditLog = request.app.state.audit
    try:
        size = await audit.size()
        days, source = await keep_setting(
            request.app.state.settings, request.app.state.sessionmaker
        )
    except Exception as exc:
        log.warning("Could not read the audit log size (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503, detail="The audit log size can't be read right now. Try again."
        ) from exc
    return size | {"keep_days": days, "keep_source": source}


class KeepIn(BaseModel):
    days: int  # 0: for ever


@router.put("/api/audit/keep")
async def put_keep(body: KeepIn, request: Request) -> dict[str, int | str]:
    """Change how long finished records are kept; the keeper prunes right away."""
    state = request.app.state
    if state.settings.audit_keep_days is not None:
        raise HTTPException(
            status_code=409,
            detail="OMNIKRUX_AUDIT_KEEP_DAYS sets the retention. Change it there, or unset it.",
        )
    floor = await keep_floor(state.sessionmaker)
    if body.days != 0 and not floor <= body.days <= KEEP_MAX:
        raise HTTPException(
            status_code=422,
            detail=f"Keep records for ever, or for {floor} to {KEEP_MAX} days.",
        )
    audit: AuditLog = state.audit
    before, _ = await keep_setting(state.settings, state.sessionmaker)
    try:
        record = await audit.begin_app(
            AppAuditEntry(
                actor=actor_of(request),
                app="hub",
                action="audit_keep_change",
                kind="Setting",
                name="Audit retention",
                details={"days": body.days, "was": before},
            )
        )
    except AuditUnavailable as exc:
        raise HTTPException(
            status_code=503, detail={"code": "audit_unavailable", "message": no_audit_message(exc)}
        ) from None
    try:
        async with state.sessionmaker() as session:
            await session.merge(HubSetting(key=KEEP_KEY, value=str(body.days)))
            await session.commit()
    except Exception as exc:
        await audit.finish(record, "failed", f"Couldn't save it ({type(exc).__name__}).")
        raise
    await audit.finish(record, "succeeded")
    audit.prune_soon()
    from omnikrux.hub.compliance import security_event  # it reads the retention from here

    kept = "for ever" if body.days == 0 else f"{body.days} days"
    await security_event(state, f"Audit retention changed to {kept}", bell_when_off=False)
    return await audit_size(request)


@router.get("/api/audit/chain")
async def audit_chain(request: Request) -> ChainStatus:
    """Whether the hash chain is intact (checked every few minutes at most)."""
    try:
        return await request.app.state.audit.chain_status()
    except Exception as exc:
        raise _unreadable("chain", exc) from exc


def _csv_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(FORMULA_START):
        return "'" + value
    return value


@router.get("/api/audit/export")
async def audit_export(
    request: Request,
    start: date,
    end: date,
    format: Literal["csv", "json"] = "csv",
) -> StreamingResponse:
    """Every record started from `start` to `end` (UTC days, both included), oldest first,
    with the hashes and whether the chain is intact. The export is itself recorded."""
    if end < start:
        raise HTTPException(status_code=422, detail="The end date is before the start date.")
    if end >= date.max:
        raise HTTPException(status_code=422, detail="The end date is too far ahead.")
    since = datetime.combine(start, time(), UTC)
    until = datetime.combine(end + timedelta(days=1), time(), UTC)
    audit: AuditLog = request.app.state.audit
    try:
        record = await audit.begin_app(
            AppAuditEntry(
                actor=actor_of(request),
                app="hub",
                action="audit_export",
                kind="Audit trail",
                name=f"{start} to {end}",
                details={"start": str(start), "end": str(end), "format": format},
            )
        )
    except AuditUnavailable as exc:
        raise HTTPException(
            status_code=503, detail={"code": "audit_unavailable", "message": no_audit_message(exc)}
        ) from None

    async def body() -> AsyncIterator[str]:
        count, outcome = 0, "failed"
        try:  # everything after the record began, so it is always finished
            status = await audit.check()  # fresh: an auditor gets today's answer
            in_range = await audit.range_intact(status, since, until)
            chain = status.model_dump(mode="json", exclude={"good_through"}) | {
                "range_intact": in_range
            }
            if format == "json":
                head = {"start": str(start), "end": str(end), "chain": chain}
                yield json.dumps(head | {"how_to_check": HOW_TO_CHECK})[:-1] + ', "records": ['
            else:
                verdict = "intact"
                if not in_range:
                    where = f" at record {status.broken_id}" if status.broken_id else ""
                    when = f" ({status.broken_at:%d %b %Y})" if status.broken_at else ""
                    verdict = f"broken{where}{when}"
                yield (
                    f"# OmniKrux audit trail, {start} to {end} (UTC). Chain {verdict}, "
                    f"checked {status.checked_at:%Y-%m-%d %H:%M} UTC.\n"
                    f"# {HOW_TO_CHECK}\n"
                    "# Cells starting with = + - @ carry a leading ' so spreadsheets show them "
                    "as text: remove it before checking a hash.\n"
                )
            async for values in audit.export(since, until):
                if format == "json":
                    yield ("," if count else "") + json.dumps(values, ensure_ascii=False)
                else:
                    out = io.StringIO()
                    writer = csv.writer(out)
                    if not count:
                        writer.writerow(values)
                    writer.writerow(_csv_cell(v) for v in values.values())
                    yield out.getvalue()
                count += 1
            if format == "json":
                yield "]}"
            outcome = "succeeded"
        finally:
            await finish_even_if_cancelled(
                audit.finish(record, outcome, f"{count} records exported.")  # type: ignore[arg-type]
            )

    name = f"omnikrux-audit-{start}-to-{end}.{format}"
    return StreamingResponse(
        body(),
        media_type="text/csv; charset=utf-8" if format == "csv" else "application/json",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/api/audit/clusters")
async def audit_clusters(request: Request) -> list[dict[str, str]]:
    """The audit page's cluster filter: clusters that only appear in records are listed too."""
    audit: AuditLog = request.app.state.audit
    try:
        return await audit.clusters()
    except Exception as exc:
        raise _unreadable("clusters", exc) from exc


@router.get("/api/audit/actors")
async def audit_actors(request: Request) -> list[str]:
    """The audit page's Who filter."""
    audit: AuditLog = request.app.state.audit
    try:
        return list(await audit.actors())
    except Exception as exc:
        raise _unreadable("people", exc) from exc


@router.get("/api/audit")
async def audit_records(
    request: Request,
    cluster: str | None = None,
    action: str | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    outcome: Literal["failed"] | None = None,
    who: str | None = None,
    changes: bool = False,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    before: int | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> AuditPage:
    audit: AuditLog = request.app.state.audit
    try:
        return await audit.list(
            cluster_id=cluster or None,
            action=action or None,
            text=q,
            outcome=outcome,
            actor=who or None,
            changes=changes,
            since=since.astimezone(UTC) if since else None,
            until=until.astimezone(UTC) if until else None,
            before=before,
            limit=limit,
        )
    except Exception as exc:
        raise _unreadable("log", exc) from exc
