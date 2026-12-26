"""Who unlocked which read-only cluster: one person, in one browser session, for 30 minutes.

Kept in memory only, so a restart locks every cluster again. Each unlock is one audit record, open
from the unlock until it ends, which says how it ended."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from omnikrux.audit.store import AuditEntry, AuditLog, AuditUnavailable, no_audit_message
from omnikrux.clusters.api import PERSON_ONLY
from omnikrux.hub.apps import CLUSTER_APPS
from omnikrux.hub.people.gate import browser_session
from omnikrux.hub.people.store import People
from omnikrux.hub.people.streams import CHECK_SECONDS
from omnikrux.security.compliance import REASON_MAX, REASON_REQUIRED
from omnikrux.security.identity import Identity, forbidden, identity_of, scopes

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/clusters")
UNLOCK_TIME = timedelta(minutes=30)
NOT_READ_ONLY = {"code": "not_read_only", "message": "This cluster is not read only."}

Key = tuple[tuple[str, str], str]  # (the session's credential, cluster id)


@dataclass
class _Unlock:
    until: datetime
    record: int
    task: asyncio.Task


class Unlocks:
    def __init__(self, people: People, audit: AuditLog) -> None:
        self._people = people
        self._audit = audit
        self._open: dict[Key, _Unlock] = {}

    def until(self, who: Identity | None, cluster_id: str) -> datetime | None:
        """When this caller's unlock ends; None while the cluster is locked for them."""
        if who is None or not browser_session(who):
            return None
        found = self._open.get((who.credential, cluster_id))
        return found.until if found and found.until > datetime.now(UTC) else None

    async def unlock(self, who: Identity, cluster_id: str, name: str, reason: str) -> None:
        """Raises AuditUnavailable: no audit, no unlock."""
        key = (who.credential, cluster_id)
        until = datetime.now(UTC) + UNLOCK_TIME
        record = await self._audit.begin(
            AuditEntry(
                who.actor,
                "cluster_unlock",
                cluster_id,
                None,
                "clusters",
                name,
                details={"reason": reason, "until": until.isoformat()},
            )
        )
        old = self._open.get(key)
        self._open[key] = _Unlock(until, record, asyncio.create_task(self._watch(key, until)))
        if old is not None:
            await self._close(old, "Unlocked again with a new reason.")

    async def lock(self, who: Identity, cluster_id: str) -> None:
        await self._end((who.credential, cluster_id), "Locked again by the person.")

    async def lock_all(self, cluster_id: str | None, message: str) -> None:
        """Every unlock of this cluster; None: of every cluster."""
        for key in [k for k in self._open if cluster_id in (None, k[1])]:
            await self._end(key, message)

    async def _end(self, key: Key, message: str) -> None:
        found = self._open.pop(key, None)  # locked before anything here can fail
        if found is not None:
            await self._close(found, message)

    async def _close(self, found: _Unlock, message: str) -> None:
        if found.task is not asyncio.current_task():
            found.task.cancel()
        try:
            await self._audit.finish(found.record, "ended", message)
        except Exception as exc:  # noqa: BLE001 (it is locked; the record closes at a restart)
            log.warning("Could not record the end of an unlock (%s)", type(exc).__name__)

    async def _watch(self, key: Key, until: datetime) -> None:
        while (left := (until - datetime.now(UTC)).total_seconds()) > 0:
            await asyncio.sleep(min(left, CHECK_SECONDS))
            try:
                gone = await self._people.by_credential(key[0]) is None
            except Exception as exc:  # noqa: BLE001 (asked again; every use of it asks too)
                log.warning("Could not check who holds an unlock (%s)", type(exc).__name__)
                continue
            if gone:
                await self._end(key, "The person signed out.")
                return
        await self._end(key, "The time was over.")


class UnlockIn(BaseModel):
    reason: str = Field(max_length=REASON_MAX)


@router.post("/{cluster_id}/unlock", status_code=204)
async def unlock(cluster_id: str, body: UnlockIn, request: Request) -> None:
    """For the caller only, and only what they may already do: no new right."""
    state, who = request.app.state, identity_of(request)
    try:
        info = await state.registry.get(cluster_id)
    except KeyError:
        raise HTTPException(404, "Unknown cluster") from None
    refused = None
    if not browser_session(who):
        refused = HTTPException(403, PERSON_ONLY)
    elif not any(scopes(who, app, "operator").sees_cluster(cluster_id) for app in CLUSTER_APPS):
        refused = forbidden("kubernetes", "operator", "this cluster")
    try:
        if refused is not None:
            entry = AuditEntry(who.actor, "cluster_unlock", cluster_id, None, "clusters", info.name)
            record = await state.audit.begin(entry)
            await state.audit.finish(record, "failed", refused.detail["message"])
            raise refused
        if not info.read_only:
            raise HTTPException(409, NOT_READ_ONLY)
        if not (reason := body.reason.strip()):
            raise HTTPException(422, REASON_REQUIRED | {"message": "Give a short reason."})
        await state.unlocks.unlock(who, cluster_id, info.name, reason)
    except AuditUnavailable as exc:
        raise HTTPException(503, no_audit_message(exc)) from None


@router.delete("/{cluster_id}/unlock", status_code=204)
async def lock_again(cluster_id: str, request: Request) -> None:
    await request.app.state.unlocks.lock(identity_of(request), cluster_id)
