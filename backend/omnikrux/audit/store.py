"""The audit log: who did what, on which cluster, when, and how it ended.

Every change goes through `AuditLog.begin` before it is made ("no audit, no change": a failure
raises `AuditUnavailable` and the change isn't made) and `finish` once it is known how it ended.
Records never hold secret values: callers pass key names, never the values."""

import asyncio
import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import HTTPConnection

from omnikrux.audit.models import AuditRecord
from omnikrux.clusters.registry import ClusterInfo
from omnikrux.security.identity import SCOPE_KEY

log = logging.getLogger(__name__)

LOCAL_ACTOR = "local"

Action = Literal[
    "create",
    "edit",
    "scale",
    "restart",
    "rollback",
    "delete",
    "evict",
    "cordon",
    "uncordon",
    "drain",
    "shell",
    "debug_container",
    "node_shell",
    "port_forward",
    "secret_reveal",
    "cluster_add",
    "cluster_remove",
    "cloud_account_add",
    "cloud_account_remove",
    "cloud_account_edit",
    "cloud_account_keys",
    "source_add",
    "source_change",
    "source_remove",
    "project_add",
    "project_change",
    "project_remove",
    "group_add",
    "group_change",
    "group_remove",
    "dashboard_add",
    "dashboard_save",
    "dashboard_remove",
    "dashboard_restore",
    "alert_rule_add",
    "alert_rule_change",
    "alert_rule_remove",
    "contact_point_add",
    "contact_point_change",
    "contact_point_remove",
    "contact_point_test",
    "install",
    "uninstall",
    "silence_add",
    "silence_remove",
    "loki_rule_write",
    "loki_rule_remove",
    "dashboard_import",
    "dashboard_update",
    "monitoring_export",
    "grafana_add",
    "grafana_change",
    "grafana_remove",
    "app_remove",
    "mail_send",
    "mail_trash",
    "mail_delete",
    "mail_folder_add",
    "mail_folder_change",
    "mail_folder_remove",
    "invite_answer",
    "template_add",
    "template_change",
    "template_remove",
    "calendar_event_add",
    "calendar_event_change",
    "calendar_event_remove",
    "calendar_task_add",
    "calendar_task_change",
    "calendar_task_move",
    "calendar_task_remove",
    "calendar_note_save",
    "calendar_reminder_set",
    "calendar_checklist_add",
    "calendar_checklist_change",
    "calendar_checklist_remove",
    "calendar_window_add",
    "calendar_window_change",
    "calendar_window_remove",
    "calendar_oncall_set",
    "calendar_oncall_remove",
    "calendar_person_add",
    "calendar_person_change",
    "calendar_person_remove",
    "calendar_pto_add",
    "calendar_pto_change",
    "calendar_pto_remove",
    "calendar_zone_set",
    "calendar_invite_calendar_set",
    "account_connect",
    "account_reconnect",
    "account_rename",
    "account_remove",
    "channel_add",
    "channel_change",
    "channel_remove",
    "channel_default",
    "notify_send",
    "address_change",
    "oauth_client_change",
    "infra_environment_add",
    "infra_environment_change",
    "infra_environment_remove",
    "infra_protect",
    "infra_plan",
    "infra_apply",
    "infra_cancel",
    "infra_adopt",
    "infra_codify",
    "infra_codify_cancel",
    "infra_codify_answer",
    "infra_codify_change",
    "infra_secret_add",
    "infra_import",
    "infra_snapshot_remove",
    "infra_snapshot_keep",
    "infra_finding_dismiss",
    "infra_finding_reopen",
    "infra_logins_set",
    "infra_repo_set",
    "infra_repo_remove",
    "infra_repo_test",
    "infra_git_commit",
    "infra_git_pull",
    "infra_state_move",
]
App = Literal["kubernetes", "monitoring", "email", "calendar", "infra", "hub"]
ANY_APP = "*"
Outcome = Literal["started", "succeeded", "failed", "ended", "unknown"]
STARTED: Outcome = "started"

INTERRUPTED = "The console stopped before this finished."
NO_AUDIT = "Nothing was changed: the audit log can't be written ({reason})."
UNKNOWN_PROVIDER = "unknown"
MAX_MESSAGE = 2000
MAX_REASON = 200
SIZE_CACHE_SECONDS = 60


def actor_of(conn: HTTPConnection) -> str:
    """Who is acting: the signed-in caller the hub vouched for (`security.identity`), else the
    single local user (the all-in-one process, internal calls)."""
    # Test doubles of a socket carry no ASGI scope; they act as the local user.
    identity = getattr(conn, "scope", {}).get(SCOPE_KEY)
    return identity.actor if identity is not None else LOCAL_ACTOR


@dataclass
class AuditEntry:
    actor: str
    action: Action
    cluster_id: str
    namespace: str | None
    kind: str
    name: str | None
    details: dict | None = None
    diff: str | None = None
    cluster_name: str | None = None
    provider: str | None = None


@dataclass
class AppAuditEntry:
    """An entry for an app whose changes belong to no cluster."""

    actor: str
    app: Literal["monitoring", "email", "calendar", "infra", "hub"]
    action: Action
    kind: str
    name: str | None
    details: dict | None = None
    diff: str | None = None


class AuditUnavailable(Exception):
    """The record couldn't be written; `reason` says why in a few words."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def no_audit_message(exc: AuditUnavailable) -> str:
    return NO_AUDIT.format(reason=exc.reason)


def _reason(exc: BaseException) -> str:
    """A database error in the driver's own words (never the SQL or its parameters)."""
    source = getattr(exc, "orig", None) or exc
    lines = str(source).strip().splitlines()
    return (lines[0] if lines else type(source).__name__)[:MAX_REASON]


def _cap(message: str | None) -> str | None:
    return message[:MAX_MESSAGE] if message else message


def _now() -> datetime:
    return datetime.now(UTC)


def keep_audit(audit: "AuditLog", days: int, *, every: float = 86400) -> asyncio.Task | None:
    """Delete finished records older than `days` now and then once a day. 0 (the default)
    keeps the log for ever and starts nothing."""
    if days <= 0:
        return None

    async def run() -> None:
        while True:
            try:
                count = await audit.prune(_now() - timedelta(days=days))
                if count:
                    log.info("Deleted %d audit records older than %d days", count, days)
            except Exception as exc:  # noqa: BLE001 (tried again tomorrow)
                log.warning("Could not delete old audit records (%s)", type(exc).__name__)
            await asyncio.sleep(every)

    return asyncio.create_task(run(), name="audit-keep")


def _utc(moment: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without their zone; they were written in UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


class ClusterLookup(Protocol):
    async def get(self, cluster_id: str) -> ClusterInfo: ...


class AuditOut(BaseModel):
    id: int
    started_at: datetime
    finished_at: datetime | None
    app: App
    actor: str
    action: str
    cluster_id: str
    cluster_name: str
    provider: str
    namespace: str | None
    kind: str
    name: str | None
    outcome: str
    message: str | None
    diff: str | None
    details: dict | None


class AuditPage(BaseModel):
    records: list[AuditOut]  # newest first
    next_before: int | None  # pass as `before` for the next page; None: this is the last


def _out(row: AuditRecord) -> AuditOut:
    return AuditOut(
        id=row.id,
        app=row.app,
        started_at=_utc(row.started_at),
        finished_at=_utc(row.finished_at),
        actor=row.actor,
        action=row.action,
        cluster_id=row.cluster_id,
        cluster_name=row.cluster_name,
        provider=row.provider,
        namespace=row.namespace,
        kind=row.kind,
        name=row.name,
        outcome=row.outcome,
        message=row.message,
        diff=row.diff,
        details=json.loads(row.details) if row.details else None,
    )


class AuditLog:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], registry: ClusterLookup):
        self._sessionmaker = sessionmaker
        self._registry = registry
        self._size_cache: tuple[float, dict[str, int]] | None = None

    async def begin(self, entry: AuditEntry, *, opened_by: str | None = None) -> int:
        """Write a `started` record and return its id. The cluster's name and provider are
        snapshotted (its id stands in for an unknown cluster). `opened_by`: the app process
        that will finish it, when it isn't this one. Raises AuditUnavailable."""
        try:
            try:
                info = await self._registry.get(entry.cluster_id)
                cluster_name, provider = info.name, str(info.provider.value)
            except KeyError:
                cluster_name, provider = entry.cluster_id, UNKNOWN_PROVIDER
            row = AuditRecord(
                started_at=_now(),
                finished_at=None,
                app="kubernetes",
                actor=entry.actor,
                action=entry.action,
                cluster_id=entry.cluster_id,
                cluster_name=cluster_name if entry.cluster_name is None else entry.cluster_name,
                provider=provider if entry.provider is None else entry.provider,
                namespace=entry.namespace,
                kind=entry.kind,
                name=entry.name,
                outcome=STARTED,
                message=None,
                opened_by=opened_by,
                diff=entry.diff,
                details=(
                    json.dumps(entry.details, ensure_ascii=False)  # searchable as written
                    if entry.details is not None
                    else None
                ),
            )
            async with self._sessionmaker() as session:
                session.add(row)
                await session.commit()
            return row.id
        except Exception as exc:
            reason = _reason(exc)
            log.warning("Could not write the audit record for %s (%s)", entry.action, reason)
            raise AuditUnavailable(reason) from exc

    async def begin_app(self, entry: AppAuditEntry, *, opened_by: str | None = None) -> int:
        """Write a `started` record for an app without clusters and return its id.
        Raises AuditUnavailable."""
        try:
            row = AuditRecord(
                started_at=_now(),
                finished_at=None,
                app=entry.app,
                actor=entry.actor,
                action=entry.action,
                cluster_id="",
                cluster_name="",
                provider="",
                namespace=None,
                kind=entry.kind,
                name=entry.name,
                outcome=STARTED,
                message=None,
                opened_by=opened_by,
                diff=entry.diff,
                details=(
                    json.dumps(entry.details, ensure_ascii=False)
                    if entry.details is not None
                    else None
                ),
            )
            async with self._sessionmaker() as session:
                session.add(row)
                await session.commit()
            return row.id
        except Exception as exc:
            reason = _reason(exc)
            log.warning("Could not write the audit record for %s (%s)", entry.action, reason)
            raise AuditUnavailable(reason) from exc

    async def finish(self, record_id: int, outcome: Outcome, message: str | None = None) -> bool:
        """Record how a `started` record ended. Never raises: a failure is logged as a WARNING,
        and so is a record that isn't open (it keeps how it first finished).
        Returns whether this call finished it."""
        try:
            async with self._sessionmaker() as session:
                result = await session.execute(
                    update(AuditRecord)
                    .where(AuditRecord.id == record_id, AuditRecord.outcome == STARTED)
                    .values(outcome=outcome, message=_cap(message), finished_at=_now())
                )
                await session.commit()
        except Exception as exc:  # noqa: BLE001 (the change already happened; say so in the log)
            log.warning(
                "Could not finish audit record %s as %s (%s)", record_id, outcome, _reason(exc)
            )
            return False
        if result.rowcount == 0:
            log.warning("Audit record %s isn't open; not finished as %s", record_id, outcome)
            return False
        return True

    async def opener(self, record_id: int) -> str | None:
        """The app process that opened the record (None: the hub's own, or no such record)."""
        async with self._sessionmaker() as session:
            return await session.scalar(
                select(AuditRecord.opened_by).where(AuditRecord.id == record_id)
            )

    async def finish_open(
        self,
        *,
        action: Action,
        cluster_id: str,
        namespace: str | None,
        name: str,
        outcome: Outcome,
        message: str | None = None,
        opened_by: str | None = ANY_APP,
    ) -> bool:
        """Finish the newest `started` record of `action` on that object; False if there is
        none (or it couldn't be read, which is logged). `opened_by`: only that app's records.
        Never raises."""
        mine = [] if opened_by == ANY_APP else [AuditRecord.opened_by == opened_by]
        try:
            async with self._sessionmaker() as session:
                record_id = await session.scalar(
                    select(AuditRecord.id)
                    .where(
                        AuditRecord.outcome == STARTED,
                        AuditRecord.action == action,
                        AuditRecord.cluster_id == cluster_id,
                        AuditRecord.namespace == namespace,
                        AuditRecord.name == name,
                        *mine,
                    )
                    .order_by(AuditRecord.id.desc())
                    .limit(1)
                )
        except Exception as exc:  # noqa: BLE001 (logged; the caller's work is already done)
            log.warning("Could not find the open %s audit record (%s)", action, _reason(exc))
            return False
        if record_id is None:
            return False
        await self.finish(record_id, outcome, message)
        return True

    async def list(
        self,
        *,
        cluster_id: str | None = None,
        action: str | None = None,
        text: str | None = None,
        outcome: Outcome | None = None,
        before: int | None = None,
        limit: int = 100,
    ) -> AuditPage:
        """Newest first. `text` matches (any case) the cluster, namespace, kind, name, actor,
        action, message or details; `before` continues from a page's `next_before`."""
        query = select(AuditRecord).order_by(AuditRecord.id.desc()).limit(limit + 1)
        if cluster_id is not None:
            query = query.where(AuditRecord.cluster_id == cluster_id)
        if action is not None:
            query = query.where(AuditRecord.action == action)
        if outcome is not None:
            query = query.where(AuditRecord.outcome == outcome)
        if before is not None:
            query = query.where(AuditRecord.id < before)
        if text:
            columns = (
                AuditRecord.cluster_name,
                AuditRecord.cluster_id,
                AuditRecord.namespace,
                AuditRecord.kind,
                AuditRecord.name,
                AuditRecord.actor,
                AuditRecord.action,
                AuditRecord.message,
                AuditRecord.details,
            )
            query = query.where(or_(*(c.icontains(text, autoescape=True) for c in columns)))
        async with self._sessionmaker() as session:
            rows = list((await session.execute(query)).scalars())
        more = len(rows) > limit
        rows = rows[:limit]
        return AuditPage(
            records=[_out(row) for row in rows], next_before=rows[-1].id if more else None
        )

    async def mark_interrupted(
        self, *, opened_by: str | None = ANY_APP, before: datetime | None = None
    ) -> int:
        """At startup: records still `started` were cut off when the console stopped; they
        become `unknown`. `opened_by`: only the records that app process opened (None: this
        process's own); `before`: only those started before then. Returns how many."""
        query = update(AuditRecord).where(AuditRecord.outcome == STARTED)
        if opened_by != ANY_APP:
            query = query.where(
                AuditRecord.opened_by.is_(None)
                if opened_by is None
                else AuditRecord.opened_by == opened_by
            )
        if before is not None:
            query = query.where(AuditRecord.started_at < before)
        async with self._sessionmaker() as session:
            result = await session.execute(query.values(outcome="unknown", message=INTERRUPTED))
            await session.commit()
        return result.rowcount

    async def prune(self, before: datetime, batch: int = 5000) -> int:
        """Delete the finished records started before `before`; `started` ones stay (their
        app may still finish them). Returns how many. Works in batches, each its own short
        transaction, so a first prune of a big log never holds back new records for long."""
        old = select(AuditRecord.id).where(
            AuditRecord.started_at < before, AuditRecord.outcome != STARTED
        )
        total = 0
        while True:
            async with self._sessionmaker() as session:
                ids = (await session.execute(old.limit(batch))).scalars().all()
                if ids:
                    await session.execute(delete(AuditRecord).where(AuditRecord.id.in_(ids)))
                    await session.commit()
            total += len(ids)
            self._size_cache = None
            if len(ids) < batch:
                return total
            await asyncio.sleep(0)  # let waiting writers in between batches

    async def clusters(self) -> Sequence[dict[str, str]]:
        """Every cluster any record names (removed ones too), by its newest recorded name."""
        newest = (
            select(AuditRecord.cluster_id, func.max(AuditRecord.id).label("id"))
            .where(AuditRecord.cluster_id != "")
            .group_by(AuditRecord.cluster_id)
            .subquery()
        )
        query = select(AuditRecord.cluster_id, AuditRecord.cluster_name).join(
            newest, AuditRecord.id == newest.c.id
        )
        async with self._sessionmaker() as session:
            rows = (await session.execute(query)).all()
        return sorted(({"id": i, "name": n} for i, n in rows), key=lambda c: c["name"].lower())

    async def size(self) -> dict[str, int]:
        """How many records the log holds and about how many bytes of text. Counting scans every
        row, so an answer is kept for SIZE_CACHE_SECONDS."""
        cached = self._size_cache
        if cached and time.monotonic() - cached[0] < SIZE_CACHE_SECONDS:
            return cached[1]
        columns = (
            AuditRecord.actor,
            AuditRecord.action,
            AuditRecord.cluster_name,
            AuditRecord.namespace,
            AuditRecord.kind,
            AuditRecord.name,
            AuditRecord.message,
            AuditRecord.diff,
            AuditRecord.details,
        )
        text_length = sum(func.coalesce(func.length(column), 0) for column in columns)
        async with self._sessionmaker() as session:
            records, length = (
                await session.execute(select(func.count(), func.sum(text_length)))
            ).one()
        answer = {"records": records, "bytes": int(length or 0)}
        self._size_cache = (time.monotonic(), answer)
        return answer
