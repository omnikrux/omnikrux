"""The backup schedule: one plan for the hub and every app that keeps data. Each process runs its
own backups (`omnikrux.backup_schedule`); the hub keeps the plan and what went wrong."""

import asyncio
import json
import logging
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.audit.models import AuditRecord
from omnikrux.backup import CHAINS, NOTED
from omnikrux.backup_schedule import ACTOR, scheduled_backups
from omnikrux.hub.api import audited_change
from omnikrux.hub.models import HubSetting
from omnikrux.joinkey import caller
from omnikrux.stamp import check, guard, stamp

log = logging.getLogger(__name__)
PLAN = "backup_plan"
DEFAULT = {"every": "off", "hour": 3, "keep": 3}
TITLES = {"backup": "A scheduled backup failed", "restore_test": "A restore test failed"}

router = APIRouter()
internal = APIRouter(prefix="/internal", include_in_schema=False)


async def read_plan(sessionmaker: async_sessionmaker[AsyncSession]) -> dict[str, Any]:
    async with sessionmaker() as session:
        row = await session.get(HubSetting, PLAN)
    return {**DEFAULT, **json.loads(row.value)} if row else dict(DEFAULT)


async def _app_state(sessionmaker: async_sessionmaker[AsyncSession], app: str) -> dict[str, Any]:
    """When this app last backed up and last passed a restore test, and its open failure."""
    keys = [
        f"last_backup:{app}",
        f"last_restore_test:{app}",
        *(f"{k}_failed:{app}" for k in TITLES),
    ]
    async with sessionmaker() as session:
        rows = {
            r.key: r.value
            for r in await session.scalars(select(HubSetting).where(HubSetting.key.in_(keys)))
        }
    failed = max(
        (json.loads(rows[k]) for k in keys[2:] if k in rows), key=lambda f: f["at"], default={}
    )
    return {
        "app": app,
        "last_backup": rows.get(keys[0]),
        "last_restore_test": rows.get(keys[1]),
        "failed_at": failed.get("at"),
        "message": failed.get("message"),
    }


async def record(state: Any, app: str, kind: str, ok: bool, message: str) -> None:
    """The end of a run made by the schedule: a success clears the app's open failure of that
    kind; a failure is saved, and said once (the first one, not each night)."""
    key = f"{kind}_failed:{app}"
    first = False
    async with state.sessionmaker() as session:
        if ok:
            await session.execute(delete(HubSetting).where(HubSetting.key == key))
        else:
            value = {"kind": kind, "at": datetime.now(UTC).isoformat(), "message": message[:300]}
            row = HubSetting(key=key, value=json.dumps(value))
            # One writer wins the insert and tells: two tabs settling at once tell once.
            made = await session.execute(
                sqlite_insert(HubSetting).values(key=key, value=row.value).on_conflict_do_nothing()
            )
            first = made.rowcount == 1
            if not first:
                await session.merge(row)  # keep the newest time and words
        await session.commit()
    if first:
        from omnikrux.hub.compliance import security_event

        await security_event(state, f"{TITLES[kind]}: {app}", always=True)


async def _settled(state: Any, app: str) -> dict[str, Any]:
    """`_app_state`, after one more check: a scheduled backup the process was killed in (its
    audit record became `unknown` and nothing reported it) counts as a failure."""
    now = await _app_state(state.sessionmaker, app)
    async with state.sessionmaker() as session:
        # Nothing at or before the last told result matters: the rule below skips it anyway,
        # and the bound keeps the scan off the whole table.
        told = [datetime.fromisoformat(t) for t in (now["last_backup"], now["failed_at"]) if t]
        later = (
            [AuditRecord.started_at > max(told).astimezone(UTC).replace(tzinfo=None)]
            if told
            else []
        )
        cut = await session.scalar(
            select(AuditRecord)
            .where(
                AuditRecord.app == app,
                AuditRecord.actor == ACTOR,
                AuditRecord.action == "backup",
                AuditRecord.outcome == "unknown",
                *later,
            )
            .order_by(AuditRecord.id.desc())
            .limit(1)
        )
        if cut is None:
            return now
        # A restore of the hub puts a copy made while the record was open: not a cut-off run.
        restored = await session.scalar(
            select(AuditRecord.started_at)
            .where(
                AuditRecord.app == "hub",
                AuditRecord.action == "restore",
                AuditRecord.outcome == "succeeded",
            )
            .order_by(AuditRecord.started_at.desc())
            .limit(1)
        )
    started = cut.started_at.replace(tzinfo=UTC)
    # Already told: a later good backup, or a failure (of either kind) noted after the cut.
    if (restored is not None and cut.started_at <= restored) or any(
        t and datetime.fromisoformat(t) >= started for t in (now["last_backup"], now["failed_at"])
    ):
        return now
    await record(state, app, "backup", False, "The backup was cut off when the process stopped.")
    return await _app_state(state.sessionmaker, app)


async def after_finish(state: Any, record_id: int) -> None:
    """An app finished an audit record: when the schedule made it, settle its result."""
    try:
        async with state.sessionmaker() as session:
            row = await session.get(AuditRecord, record_id)
        if (
            row is None
            or (row.actor != ACTOR and row.outcome == "failed")  # a good one by hand clears too
            or row.action not in NOTED
            or row.app not in CHAINS
            or row.opened_by != row.app
            or row.outcome not in ("succeeded", "failed")
        ):
            return
        await record(state, row.app, row.action, row.outcome == "succeeded", row.message or "")
    except Exception:
        log.warning("Could not settle scheduled backup record %s", record_id, exc_info=True)


def run_hub(state: Any) -> asyncio.Task:
    async def plan() -> dict[str, Any]:
        return {
            **await read_plan(state.sessionmaker),
            **await _settled(state, "hub"),
        }

    async def report(kind: str, ok: bool, message: str) -> None:
        await record(state, "hub", kind, ok, message)

    return asyncio.create_task(scheduled_backups(state.settings, plan, report))


class PlanIn(BaseModel):
    every: Literal["off", "day", "week"]
    hour: int = Field(ge=0, le=23)
    keep: int = Field(ge=1, le=14)
    version: str | None = None


async def _out(request: Request) -> dict[str, Any]:
    state = request.app.state
    plan = await read_plan(state.sessionmaker)
    apps = ["hub", *(a.id for a in state.directory.apps() if a.id in CHAINS and a.id != "hub")]
    return {
        "plan": plan,
        "version": stamp(plan),
        "apps": [await _settled(state, app) for app in apps],
    }


@router.get("/api/hub/backups")
async def get_backups(request: Request) -> dict[str, Any]:
    return await _out(request)


@router.put("/api/hub/backups")
async def put_backups(body: PlanIn, request: Request) -> dict[str, Any]:
    state = request.app.state
    async with guard("backup_plan"):
        check(body.version, stamp(await read_plan(state.sessionmaker)))
        plan = {"every": body.every, "hour": body.hour, "keep": body.keep}
        async with (
            audited_change(request, "backup_plan_change", "Setting", "Backups", plan),
            state.sessionmaker() as session,
        ):
            await session.merge(HubSetting(key=PLAN, value=json.dumps(plan)))
            await session.commit()
    return await _out(request)


@internal.get("/backup-plan")
async def backup_plan(request: Request) -> dict[str, Any]:
    state = request.app.state
    return {
        **await read_plan(state.sessionmaker),
        **await _settled(state, caller(request)),
    }
