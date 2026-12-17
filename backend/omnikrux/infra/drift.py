"""The automatic drift check: every few hours (a Cloud setting) each environment whose code was
applied or written gets a plan of that code, only to read. Something to add, change or remove
means the cloud drifted: one bell notice per drift, none again until it is back in sync. A cloud
that can't be read is not drift; three failures in a row get a notice. A run in the environment
always wins: a check never starts while one goes, and starting one stops the check."""

import asyncio
import importlib
import logging
from contextlib import suppress
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from omnikrux.audit.store import actor_of
from omnikrux.infra import decisions, history
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.infra.environments import environment_or_404, label, render_input
from omnikrux.infra.models import Drift, Environment, History, Plan, Setting, utc
from omnikrux.infra.routes import Session, fail, iso

TICK_SECONDS = 60.0
DEFAULT_HOURS = 6
WARN_AFTER = 3
FAILED = "The check could not run. Its output says why."

log = logging.getLogger(__name__)
router = APIRouter()


class DriftSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hours: Literal[0, 1, 6, 12, 24] | None = None  # 0 is Off
    watch: bool | None = None  # the activity log watcher (`watch.py`)


async def setting_of(session) -> Setting:
    row = await session.get(Setting, 1)
    if row is None:
        row = Setting(id=1, drift_hours=DEFAULT_HOURS)
        session.add(row)
        await session.flush()
    return row


async def loop(state) -> None:
    while True:
        try:
            await tick(state)
        except Exception:
            log.exception("The drift check failed; trying again later")
        with suppress(TimeoutError):
            await asyncio.wait_for(state.drift_wake.wait(), TICK_SECONDS)
        state.drift_wake.clear()


async def tick(state) -> None:
    """A round when one is due, or asked for with Check now."""
    asked = state.drift_asked  # cleared with the round flag set, below
    now = state.clock()
    async with state.sessionmaker() as session:
        setting = await setting_of(session)
        hours, last = setting.drift_hours, setting.drift_checked_at
        if not asked and (not hours or (last and now < utc(last) + timedelta(hours=hours))):
            await session.commit()
            return
        setting.drift_checked_at = now
        await session.commit()
        ids = [
            e.id for e in await session.scalars(select(Environment)) if e.code or e.last_apply_at
        ]
    # shortcut: one check at a time across all accounts (so one per account), make it one per
    # account in parallel once a round takes too long
    state.drift_round, state.drift_asked, state.drift_warned = True, False, []
    try:
        for environment_id in ids:
            await check_soon(state, environment_id, asked or history.AUTOMATIC)
        await tell_warned(state, state.drift_warned)
    finally:
        state.drift_round = False


async def tell_warned(state, warned: list[tuple[str, str, str | None]]) -> None:
    """One notice per environment of a round that could not be checked WARN_AFTER times, each
    (id, name, message), so a scoped person never sees another environment's name; the ones the
    hub did not take are told next time."""
    refused = []
    for environment_id, name, message in warned:
        why = f": {message.rstrip('.')}." if message else "."
        title = f"{name} could not be checked for drift {WARN_AFTER} times in a row{why}"
        link = f"/#/infra/build/{quote(environment_id, safe='')}"
        if not await state.hub_cloud.notify(title, link, environment_id):
            refused.append(environment_id)
    if not refused:
        return
    async with state.sessionmaker() as session:
        for environment_id in refused:
            environment = await session.get(Environment, environment_id)
            if environment is not None and environment.drift:
                environment.drift = {**environment.drift, "warned": False}
        await session.commit()


async def check_soon(state, environment_id: str, actor: str = history.AUTOMATIC) -> None:
    """Checks unless a run goes there; claiming the environment for a run cancels the check."""
    runs = state.runs
    if runs.stopping or environment_id in runs.busy or environment_id in runs.checks:
        return
    task = asyncio.create_task(check(state, environment_id, actor))
    runs.checks[environment_id] = task  # before any await, so claim always sees it
    try:
        await asyncio.wait({task})
    finally:
        if runs.checks.get(environment_id) is task:
            del runs.checks[environment_id]
        task.cancel()
    if not task.cancelled() and task.exception() is not None:
        log.error("The drift check of %s failed", environment_id, exc_info=task.exception())


async def check(state, environment_id: str, actor: str = history.AUTOMATIC) -> None:
    started, lines = state.clock(), []
    async with state.sessionmaker() as session:
        environment = await session.get(Environment, environment_id)
        if environment is None:
            return
        plan = None
        if not environment.code:
            plan = await session.scalar(
                select(Plan)
                .where(Plan.environment_id == environment_id, Plan.status == "applied")
                .order_by(Plan.created_at.desc())
                .limit(1)
            )
        code = environment.code or (plan and plan.code)
        if not code:
            return
        try:
            if plan is not None and await accepted_since(session, environment_id, plan.created_at):
                code = applied_code(state, environment)
            listed, result, message = await state.runs.check(session, environment, code, lines), "done", None  # fmt: skip
        except TofuFailed as exc:
            listed, result, message = [], "failed", exc.message
        except Exception:
            log.exception("Checking %s for drift failed", environment_id)
            listed, result, message = [], "failed", FAILED
        row = await history.record(
            state, session, environment_id=environment_id, kind="drift", actor=actor,
            started=started, result=result, changes=listed, output=lines, message=message,
        )  # fmt: skip
        counts = None  # a failed check leaves the decisions as the last good one found them
        if result == "done":  # the History row keeps every change; expected ones don't count
            counts = history.counts(await decisions.record(session, environment, row.changes, state.clock()))  # fmt: skip
        drift, notice = advance(environment.drift, row, iso(state.clock()), counts)
        before = environment.drift or {}
        # the banner says who found the drift: the check that started the episode
        found_before = drift["status"] == "drifted" and before.get("status") == "drifted"
        drift["actor"] = before.get("actor", actor) if found_before else actor
        # Marked as told before telling: a run cancelling this check mid call then never tells twice.
        environment.drift = drift | {notice: True} if notice else drift
        await session.commit()
        if notice is None:
            return
        name = label(environment)
        if notice == "warned":
            warned = [(environment_id, name, row.message)]  # secrets hidden
            if state.drift_round:  # told once for the whole round, by `tick`
                state.drift_warned += warned
            else:
                await tell_warned(state, warned)
            return
        title = f"{name} drifted from its code: {said(drift['counts'])}."
        link = f"/#/infra/build/{quote(environment_id, safe='')}"
        if not await state.hub_cloud.notify(title, link, environment_id):
            environment.drift = drift  # the hub did not take it: the next check tries again
            await session.commit()


async def accepted_since(session, environment_id: str, at: datetime) -> bool:
    query = select(Drift.id).where(
        Drift.environment_id == environment_id, Drift.outcome == "accepted", Drift.decided_at > at
    )
    return await session.scalar(query.limit(1)) is not None


def applied_code(state, environment: Environment) -> dict:
    """An accept rewrites the applied definitions, not the applied plan's code: render them again,
    or the next check finds the accepted change again. Only then, so that an upgrade of OmniKrux
    alone is never drift."""
    translator = state.codegen or importlib.import_module("omnikrux.infra.codegen")
    own = {"definitions": environment.applied, "removed": []}
    return translator.render(render_input(environment, {}, state.endpoints) | own)


def advance(
    old: dict | None, row: History, now: str, counts: tuple[int, int, int] | None = None
) -> tuple[dict, str | None]:
    """The environment's drift after this check, and the notice it needs ("noticed" for a new
    drift, "warned" for failures in a row), if any. `counts` (added, changed, removed) leaves
    out expected changes; by default the row's."""
    old = old or {}
    if row.result != "done":
        failures = old.get("failures", 0) + 1
        new = old | {"status": "failed", "checked_at": now, "message": row.message,
                     "failures": failures, "history_id": row.id}  # fmt: skip
        return new, "warned" if failures >= WARN_AFTER and not old.get("warned") else None
    base = {"checked_at": now, "history_id": row.id, "message": None, "failures": 0,
            "warned": False}  # fmt: skip
    added, changed, removed = counts or (row.added, row.changed, row.removed)
    if not (added or changed or removed):
        return {"status": "in_sync", **base}, None  # the drift is over: the next one is new
    counts = {"added": added, "changed": changed, "removed": removed}
    noticed = old.get("noticed", False)
    new = {"status": "drifted", **base, "found_at": old.get("found_at") or now,
           "counts": counts, "noticed": noticed}  # fmt: skip
    return new, None if noticed else "noticed"


def said(counts: dict) -> str:
    words = [f"{counts[k]} to {verb}" for k, verb in
             (("added", "add"), ("changed", "change"), ("removed", "remove")) if counts[k]]  # fmt: skip
    return ", ".join(words) or "a change in place"


async def settings_out(request: Request, session) -> dict:
    setting = await setting_of(session)
    hours, last = setting.drift_hours, setting.drift_checked_at
    state = request.app.state
    if not hours:
        due = None
    else:
        due = max(utc(last) + timedelta(hours=hours), state.clock()) if last else state.clock()
    watcher, watching = state.watcher, setting.drift_watch
    return {
        "hours": hours,
        "checked_at": iso(last),
        "next_at": iso(due),
        "checking": bool(state.runs.checks or state.drift_asked or state.drift_round),
        "watch": watching,
        "watched_at": iso(watcher.watched_at) if watching else None,
        "watch_accounts": watcher.tried if watching else 0,
        "watch_problems": [
            {"account_id": account_id, "message": message}
            for account_id, message in sorted(watcher.problems.items())
        ]
        if watching
        else [],
    }


@router.get("/drift/settings")
async def get_settings(request: Request, session: Session) -> dict:
    out = await settings_out(request, session)
    await session.commit()
    return out


@router.put("/drift/settings")
async def put_settings(body: DriftSettings, request: Request, session: Session) -> dict:
    setting = await setting_of(session)
    if body.hours is not None:
        setting.drift_hours = body.hours
    if body.watch is not None:
        setting.drift_watch = body.watch
    await session.commit()
    request.app.state.drift_wake.set()  # a shorter interval may be due already
    return await settings_out(request, session)


@router.post("/drift/check", status_code=202)
async def check_now(request: Request, session: Session) -> dict:
    """Checks every environment soon, whatever the interval; it only reads."""
    state = request.app.state
    if state.drift_round or state.drift_asked or state.runs.checks:
        raise fail(409, "check_running", "A check is already running. Wait for it to finish.")
    state.drift_asked = actor_of(request)  # who pressed Check now is who ran the round
    state.drift_wake.set()
    return await settings_out(request, session)


def history_out(row: History) -> dict:
    return {
        "id": row.id,
        "kind": row.kind,
        "actor": row.actor,
        "started_at": iso(row.started_at),
        "finished_at": iso(row.finished_at),
        "result": row.result,
        "added": row.added,
        "changed": row.changed,
        "removed": row.removed,
        # bare imports: one that also changes fields is counted in "changed" already
        "imported": sum(c["action"] == "import" and not c.get("fields") for c in row.changes or []),
        "message": row.message,
    }


@router.get("/environments/{environment_id}/history")
async def list_history(environment_id: str, session: Session) -> dict:
    await environment_or_404(session, environment_id)
    rows = await session.scalars(
        select(History)
        .where(History.environment_id == environment_id)
        .order_by(History.finished_at.desc(), History.started_at.desc())
    )
    return {"items": [history_out(row) for row in rows]}


@router.get("/history/{history_id}")
async def get_history(history_id: str, session: Session) -> dict:
    row = await session.get(History, history_id)
    if row is None:
        raise fail(404, "not_found", "This line is no longer in the history.")
    return history_out(row) | {"changes": row.changes, "output": row.output}
