"""The audit log: who did what, on which cluster, when, and how it ended.

Every change goes through `AuditLog.begin` before it is made ("no audit, no change": a failure
raises `AuditUnavailable` and the change isn't made) and `finish` once it is known how it ended.
Records never hold secret values: callers pass key names, never the values.

Tamper evidence: a hash chain. A record has two events, each one link of the chain: `begin`
(seq, prev, hash) covers what the record says when it is written, `end` (end_seq, end_prev,
end_hash) how it ended. `hash` is the SHA-256 of the event's fields and `prev`, the hash of the
event just before it, so changing a finished record or removing one breaks the chain where it
happened. The chain starts with a "chain started" record; older records are "before the chain".
Pruning removes only a stretch at the start of the chain and first writes a checkpoint record
holding the hash of the last event removed, so the chain still checks after retention runs."""

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel
from sqlalchemy import and_, case, delete, func, not_, or_, select, text, tuple_, union_all, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement
from starlette.requests import HTTPConnection

from omnikrux.audit.models import AuditRecord, ChainHead
from omnikrux.clusters.registry import ClusterInfo
from omnikrux.security.identity import SCOPE_KEY

log = logging.getLogger(__name__)

LOCAL_ACTOR = "local"
# A spreadsheet runs a cell that starts with one of these as a formula.
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")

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
    "suspend",
    "resume",
    "run_now",
    "argo_refresh",
    "argo_sync",
    "flux_reconcile",
    "wazuh_install",  # S6: the Wazuh Security asks the Kubernetes app for
    "wazuh_agents",
    "wazuh_config",
    "wazuh_credentials",  # X159: the logins of a Wazuh that was already running
    "falco_install",  # S7: the Falco Security asks the Kubernetes app for
    "change_request",
    "change_review",
    "shell",
    "debug_container",
    "node_shell",
    "port_forward",
    "secret_reveal",
    "cluster_add",
    "cluster_remove",
    "cluster_dismiss",
    "cluster_environment",
    "cluster_read_only",
    "cluster_unlock",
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
    "incident_open",
    "incident_take",
    "incident_note",
    "incident_severity",
    "incident_close",
    "incident_settings",
    "incident_status_page",
    "status_page",
    "check_add",
    "check_change",
    "check_remove",
    "check_report",
    "check_import",
    "server_add",
    "server_change",
    "server_remove",
    "server_key",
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
    "mail_schedule",
    "mail_schedule_change",
    "mail_schedule_discard",
    "signature_change",
    "mail_sender_change",
    "mail_claim",
    "mail_claim_takeover",
    "mail_claim_release",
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
    "calendar_key_date_add",
    "calendar_key_date_change",
    "calendar_key_date_remove",
    "calendar_key_date_sync",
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
    "calendar_link_add",
    "calendar_link_remove",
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
    "alive_change",
    "open_links_change",
    "backup_plan_change",
    "oauth_client_change",
    "infra_environment_add",
    "infra_environment_change",
    "infra_environment_remove",
    "infra_protect",
    "infra_template_save",
    "infra_template_remove",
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
    "infra_finding_expire",
    "infra_logins_set",
    "infra_repo_set",
    "infra_repo_remove",
    "infra_repo_test",
    "infra_git_commit",
    "infra_spend_source_set",
    "infra_spend_source_remove",
    "infra_spend_limit_set",
    "infra_spend_limit_remove",
    "infra_git_pull",
    "infra_state_move",
    "infra_agent_install",
    "compliance_scan",
    "compliance_task_add",
    "compliance_attest",
    "compliance_exception_add",
    "compliance_exception_end",
    "compliance_record_save",
    "compliance_record_delete",
    "compliance_policy_save",
    "compliance_policy_publish",
    "compliance_accept",
    "compliance_evidence_add",
    "compliance_evidence_download",
    "compliance_evidence_delete",
    "compliance_task_remind",
    "compliance_task_edit",
    "compliance_export",
    "compliance_access_link",
    "compliance_access_unlink",
    "compliance_access_prefix",
    "compliance_review_start",
    "compliance_review_decide",
    "compliance_review_cancel",
    "compliance_framework_add",
    "compliance_framework_change",
    "compliance_framework_remove",
    "secops_connection_add",
    "secops_connection_change",
    "secops_connection_remove",
    "secops_owner_set",
    "secops_accept",
    "secops_accept_end",
    "secops_check_off",
    "secops_check_on",
    "secops_fix_open",
    "secops_registry_add",
    "secops_registry_change",
    "secops_registry_remove",
    "secops_signing_change",
    "secops_kyverno_turn_on",
    "secops_exposure_public",
    "secops_exposure_public_undo",
    "secops_siem_link",
    "secops_siem_unlink",
    "secops_siem_test",
    "secops_siem_install",
    "secops_siem_agents",
    "secops_siem_source",
    "secops_siem_destination_add",
    "secops_siem_destination_change",
    "secops_siem_destination_remove",
    "secops_siem_destination_test",
    "secops_detection_state",
    "secops_detection_rule_change",
    "secops_falco_plan",
    "audit_chain_start",
    "audit_prune",
    "audit_export",
    "audit_keep_change",
    "sign_in",
    "setup_claim",
    "break_glass_reset",
    "grant_add",
    "grant_remove",
    "token_create",
    "token_revoke",
    "token_asks_change",
    "sso_change",
    "directory_change",
    "directory_read",
    "session_settings_change",
    "backup",
    "restore",
    "restore_test",
    "key_export",
    "sessions_end",
    "totp_enrol",
    "totp_replace",
    "password_change",
    "invite_create",
    "invite_revoke",
    "invite_accept",
    "sign_in_reset",
    "person_remove",
    "compliance_on",
    "compliance_off",
    "assistant_provider_add",
    "assistant_provider_change",
    "assistant_provider_remove",
    "assistant_consent_change",
    "assistant_price_change",
    "assistant_setting_change",
    "assistant_connection_change",
    "agents_unlock",  # X155: no longer written (X205); old records must still read and verify
    "agents_claim",
    "agents_take_over",
    "agents_install",
    "agents_session",
    "agents_connect",
    "agents_program_add",  # X173: the owner's own programs (never the command)
    "agents_program_change",
    "agents_program_remove",
]
App = Literal[
    "kubernetes",
    "monitoring",
    "email",
    "calendar",
    "infra",
    "compliance",
    "secops",
    "assistant",
    "agents",
    "hub",
]
ANY_APP = "*"
Outcome = Literal["started", "succeeded", "failed", "ended", "unknown"]
STARTED: Outcome = "started"

INTERRUPTED = "The console stopped before this finished."
NO_AUDIT = "Nothing was changed: the audit log can't be written ({reason})."
UNKNOWN_PROVIDER = "unknown"
MAX_MESSAGE = 2000
MAX_REASON = 200
SIZE_CACHE_SECONDS = 60
CHAIN_CACHE_SECONDS = 300
GENESIS = "0" * 64  # the `prev` of the chain's first event
SYSTEM_ACTOR = "omnikrux"
CHAIN_STARTED = (
    "Records from here on carry a hash chained to the one before. Older records are before the "
    "chain."
)
BEGIN_FIELDS = (
    "started_at",
    "app",
    "actor",
    "action",
    "cluster_id",
    "cluster_name",
    "provider",
    "namespace",
    "kind",
    "name",
    "diff",
    "details",
    "opened_by",
)
END_FIELDS = ("outcome", "message", "finished_at")
HOW_TO_CHECK = (
    "Each record has a begin event (seq, prev, hash) and, once finished, an end event (end_seq, "
    "end_prev, end_hash). A begin hash is the SHA-256 (hex) of the UTF-8 JSON object "
    '{"event": "begin", "seq", "prev", "id", ' + ", ".join(f'"{f}"' for f in BEGIN_FIELDS) + "}, "
    'an end hash of {"event": "end", "seq", "prev", "id", '
    + ", ".join(f'"{f}"' for f in END_FIELDS)
    + "}, with the values exactly as exported, keys sorted and no spaces. Each event's prev is "
    "the hash of the event whose seq is one lower; the first event's prev is 64 zeros, or after "
    "pruning the last_hash of the audit_prune record whose removed_through is one lower."
)


# The audit actions that change a cluster or a cloud environment (G6b, OPS-17), through the action
# pipeline or Cloud's plans. Compliance judges them; Monitoring lists them next to an incident.
KUBE_CHANGES = ("create", "edit", "scale", "restart", "rollback", "delete", "evict", "cordon",
                "uncordon", "drain", "suspend", "resume", "run_now", "argo_sync",
                "flux_reconcile")  # fmt: skip
CHANGES = or_(
    and_(AuditRecord.app == "kubernetes", AuditRecord.action.in_(KUBE_CHANGES)),
    AuditRecord.action.in_(("infra_apply", "infra_protect")),
)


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
    app: Literal[
        "monitoring",
        "email",
        "calendar",
        "infra",
        "compliance",
        "secops",
        "assistant",
        "agents",
        "hub",
    ]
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


def keep_audit(
    audit: "AuditLog", days: Callable[[], Awaitable[int]], *, every: float = 86400
) -> asyncio.Task:
    """Delete finished records older than `days()` now, then once a day and whenever
    `audit.prune_soon()` is called. 0 keeps the log for ever."""

    async def run() -> None:
        while True:
            audit.wake.clear()
            try:
                keep = await days()
                if keep > 0:
                    count = await audit.prune(_now() - timedelta(days=keep))
                    if count:
                        log.info("Deleted %d audit records older than %d days", count, keep)
            except Exception as exc:  # noqa: BLE001 (tried again tomorrow)
                log.warning("Could not delete old audit records (%s)", type(exc).__name__)
            with suppress(TimeoutError):
                await asyncio.wait_for(audit.wake.wait(), every)

    return asyncio.create_task(run(), name="audit-keep")


def _utc(moment: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without their zone; they were written in UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


def _stamp(moment: datetime | None) -> str | None:
    return None if moment is None else _utc(moment).isoformat(timespec="microseconds")


def fields(row: AuditRecord) -> dict[str, Any]:
    """A record's values as stored: what its hashes cover and what an export holds."""
    return {
        "id": row.id,
        "started_at": _stamp(row.started_at),
        "finished_at": _stamp(row.finished_at),
        "app": row.app,
        "actor": row.actor,
        "action": row.action,
        "cluster_id": row.cluster_id,
        "cluster_name": row.cluster_name,
        "provider": row.provider,
        "namespace": row.namespace,
        "kind": row.kind,
        "name": row.name,
        "outcome": row.outcome,
        "message": row.message,
        "diff": row.diff,
        "details": row.details,
        "opened_by": row.opened_by,
        "seq": row.seq,
        "prev": row.prev,
        "hash": row.hash,
        "end_seq": row.end_seq,
        "end_prev": row.end_prev,
        "end_hash": row.end_hash,
    }


def _digest(event: str, seq: int | None, prev: str | None, values: dict, keys: tuple) -> str:
    payload = {"event": event, "seq": seq, "prev": prev, "id": values["id"]}
    payload |= {key: values[key] for key in keys}
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def begin_hash(values: dict) -> str:
    return _digest("begin", values["seq"], values["prev"], values, BEGIN_FIELDS)


def end_hash(values: dict) -> str:
    return _digest("end", values["end_seq"], values["end_prev"], values, END_FIELDS)


class ChainStatus(BaseModel):
    intact: bool
    broken_id: int | None = None  # the record where the chain breaks
    broken_at: datetime | None = None  # when that record started
    checked_at: datetime
    good_through: int | None = None  # on a break: the last event position the check verified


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
    chained: bool  # False: a record from before the chain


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
        chained=row.hash is not None,
    )


class AuditLog:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], registry: ClusterLookup):
        self._sessionmaker = sessionmaker
        self._registry = registry
        self._size_cache: tuple[float, dict[str, int]] | None = None
        self._chain_cache: tuple[float, ChainStatus] | None = None
        self._lock = asyncio.Lock()  # this process's writers queue here, not in SQLite
        self._check_lock = asyncio.Lock()  # one chain check at a time
        self.wake = asyncio.Event()  # set: the keeper prunes now
        self.stream = False  # compliance mode: every event is also a JSON line on stdout
        self._streamed: list[dict[str, Any]] = []

    def prune_soon(self) -> None:
        self.wake.set()

    async def _write(self, work: Callable[[AsyncSession, ChainHead], Awaitable[Any]]) -> Any:
        """Run `work` in one transaction that holds the chain's head; the first write starts
        the chain with its "chain started" record."""
        async with self._lock, self._sessionmaker() as session:
            # A write before any read takes the database's write lock: writers in every process
            # take turns, each sees the newest head, and the chain never forks.
            await session.execute(update(ChainHead).values(seq=ChainHead.seq))
            head = await session.get(ChainHead, 1)
            self._streamed = []
            if head is None:
                head = ChainHead(id=1, seq=0, hash=GENESIS)
                session.add(head)
                start = await self._add(session, head, _hub_row("audit_chain_start", None))
                self._end(head, start, "succeeded", CHAIN_STARTED)
                head.start_id = start.id
            result = await work(session, head)
            await session.commit()
            for event in self._streamed if self.stream else ():
                print(json.dumps({"audit": event}, default=str), flush=True)
            return result

    async def head(self) -> dict[str, Any]:
        """The chain's newest event."""
        async with self._sessionmaker() as session:
            head = await session.get(ChainHead, 1)
        return {"seq": head.seq, "hash": head.hash} if head else {"seq": 0, "hash": GENESIS}

    async def _add(self, session: AsyncSession, head: ChainHead, row: AuditRecord) -> AuditRecord:
        """Insert `row` as the chain's next event (its begin)."""
        row.started_at = _now()  # taken in turn, so time follows the chain
        session.add(row)
        await session.flush()  # its id, which the hash covers
        head.seq += 1
        row.seq, row.prev = head.seq, head.hash
        row.hash = head.hash = begin_hash(fields(row))
        self._streamed.append(fields(row) | {"event": "begin"})
        return row

    def _end(
        self,
        head: ChainHead,
        row: AuditRecord,
        outcome: Outcome,
        message: str | None,
        *,
        ended: bool = True,
    ) -> None:
        """Finish `row` as the chain's next event (its end)."""
        row.outcome, row.message = outcome, _cap(message)
        row.finished_at = _now() if ended else None
        head.seq += 1
        row.end_seq, row.end_prev = head.seq, head.hash
        row.end_hash = head.hash = end_hash(fields(row))
        self._streamed.append(fields(row) | {"event": "end"})

    async def start_chain(self) -> None:
        """At startup: start the chain if this database has none yet."""
        await self._write(lambda session, head: asyncio.sleep(0))

    async def _begin(self, row: AuditRecord) -> int:
        try:
            return (await self._write(lambda session, head: self._add(session, head, row))).id
        except Exception as exc:
            reason = _reason(exc)
            log.warning("Could not write the audit record for %s (%s)", row.action, reason)
            raise AuditUnavailable(reason) from exc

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
        except Exception as exc:
            reason = _reason(exc)
            log.warning("Could not write the audit record for %s (%s)", entry.action, reason)
            raise AuditUnavailable(reason) from exc
        return await self._begin(
            AuditRecord(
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
        )

    async def begin_app(self, entry: AppAuditEntry, *, opened_by: str | None = None) -> int:
        """Write a `started` record for an app without clusters and return its id.
        Raises AuditUnavailable."""
        return await self._begin(
            AuditRecord(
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
        )

    async def finish(self, record_id: int, outcome: Outcome, message: str | None = None) -> bool:
        """Record how a `started` record ended. Never raises: a failure is logged as a WARNING,
        and so is a record that isn't open (it keeps how it first finished).
        Returns whether this call finished it."""

        async def close(session: AsyncSession, head: ChainHead) -> bool:
            row = await session.get(AuditRecord, record_id)
            if row is None or row.outcome != STARTED:
                return False
            self._end(head, row, outcome, message)
            return True

        try:
            done = await self._write(close)
        except Exception as exc:  # noqa: BLE001 (the change already happened; say so in the log)
            log.warning(
                "Could not finish audit record %s as %s (%s)", record_id, outcome, _reason(exc)
            )
            return False
        if not done:
            log.warning("Audit record %s isn't open; not finished as %s", record_id, outcome)
        return done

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
        actor: str | None = None,
        changes: bool = False,
        since: datetime | None = None,
        until: datetime | None = None,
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
        if actor is not None:
            query = query.where(AuditRecord.actor == actor)
        if changes:
            query = query.where(CHANGES)
        if since is not None:
            query = query.where(AuditRecord.started_at >= since)
        if until is not None:
            query = query.where(AuditRecord.started_at < until)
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
        query = select(AuditRecord).where(AuditRecord.outcome == STARTED)
        if opened_by != ANY_APP:
            query = query.where(
                AuditRecord.opened_by.is_(None)
                if opened_by is None
                else AuditRecord.opened_by == opened_by
            )
        if before is not None:
            query = query.where(AuditRecord.started_at < before)

        async def close(session: AsyncSession, head: ChainHead) -> int:
            rows = (await session.execute(query.order_by(AuditRecord.id))).scalars().all()
            for row in rows:
                self._end(head, row, "unknown", INTERRUPTED, ended=False)  # when: unknown
            return len(rows)

        return await self._write(close)

    async def prune(self, before: datetime, batch: int = 5000) -> int:
        """Delete the finished records started before `before`; `started` ones stay (their
        app may still finish them). Returns how many.

        Chained records go only as a stretch at the start of the chain: up to the last event
        before the first one a kept record has, and never through the middle of a record (its
        begin removed, its end kept). A checkpoint record written first holds that last event's
        hash. shortcut: a record left open for longer than the retention holds back pruning of
        everything chained after it, until it ends or a restart marks it interrupted.

        Deletes in batches, each its own short transaction, so a first prune of a big log never
        holds back new records for long."""
        prunable = and_(AuditRecord.started_at < before, AuditRecord.outcome != STARTED)
        low = func.coalesce(AuditRecord.seq, AuditRecord.end_seq)  # a record's first event
        high = func.coalesce(AuditRecord.end_seq, AuditRecord.seq)  # and its last

        async def plan(session: AsyncSession, head: ChainHead) -> int:
            kept = await session.scalar(select(func.min(low)).where(not_(prunable)))
            cut = head.seq if kept is None else kept - 1
            while straddles := await session.scalar(
                select(func.min(low)).where(low <= cut, high > cut)
            ):
                cut = straddles - 1  # a record cut in two: stop before it
            chained = await session.scalar(select(func.count()).where(high <= cut))
            if chained:
                last = head.hash
                if cut != head.seq:
                    last = await session.scalar(
                        select(
                            case(
                                (AuditRecord.seq == cut, AuditRecord.hash),
                                else_=AuditRecord.end_hash,
                            )
                        ).where(or_(AuditRecord.seq == cut, AuditRecord.end_seq == cut))
                    )
            # No event at the cut: an earlier prune, cut short, already left its checkpoint.
            if chained and last is not None:
                details = {
                    "removed_through": cut,
                    "last_hash": last,
                    "records": chained,
                    "started_before": _stamp(before),
                }
                row = await self._add(session, head, _hub_row("audit_prune", details))
                self._end(head, row, "succeeded", f"Removing {chained} records past retention.")
            return cut

        cut = await self._write(plan)
        old = (
            select(AuditRecord.id)
            .where(prunable, or_(high.is_(None), high <= cut))
            .order_by(AuditRecord.id)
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

    async def chain_status(self) -> ChainStatus:
        """The last check, if it is newer than CHAIN_CACHE_SECONDS; a new one otherwise."""
        async with self._check_lock:
            cached = self._chain_cache
            if cached and time.monotonic() - cached[0] < CHAIN_CACHE_SECONDS:
                return cached[1]
            return await self._check()

    async def check(self) -> ChainStatus:
        """A fresh check of the whole chain."""
        async with self._check_lock:
            return await self._check()

    async def _check(self) -> ChainStatus:
        """Walk the chain from the newest checkpoint on: every event follows the one before it,
        every record still matches its hashes, and the newest event is the head's. Reports the
        first break. Records below the newest checkpoint are being pruned: only their hashes are
        checked, so a prune cut short (or still running) never reads as a break."""
        breaks: list[tuple[int, datetime | None]] = []
        good: int | None = None
        r = AuditRecord
        async with self._sessionmaker() as session:
            # One snapshot for every read below: records written meanwhile are not half seen.
            await session.execute(text("BEGIN"))
            head = await session.get(ChainHead, 1)
            checkpoints: dict[int, str] = {}
            for seq, raw in await session.execute(
                select(r.seq, r.details).where(r.action == "audit_prune", r.seq.is_not(None))
            ):
                found = json.loads(raw or "{}")
                through = found.get("removed_through")
                # Only a checkpoint inside the walked stretch counts: a forged one cannot fit.
                if isinstance(through, int) and seq > through:
                    checkpoints[through] = found.get("last_hash")
            start = max(checkpoints, default=0)
            events = union_all(
                select(r.seq.label("pos"), r.prev, r.hash, r.id, r.started_at).where(r.seq > start),
                select(r.end_seq, r.end_prev, r.end_hash, r.id, r.started_at).where(
                    r.end_seq > start
                ),
            ).order_by("pos")
            at, digest = start, checkpoints[start] if start else GENESIS
            newest: tuple[int, datetime] | None = None
            async for pos, prev, this, record_id, started in await session.stream(events):
                if (pos, prev) != (at + 1, digest):
                    breaks.append((record_id, started))
                    good = at
                    break
                at, digest, newest = pos, this, (record_id, started)
            else:
                tail = None if head is None else (head.seq, head.hash)
                if tail != (at, digest) and (tail is not None or newest is not None):
                    # The newest records were removed, or the head row was.
                    breaks.append(newest or ((head.start_id or 0) if head else 0, None))
                    good = at
            start_id = head.start_id if head else None
            after = 0
            while True:  # hash every row, so good_through never covers one left unread
                rows = (
                    await session.scalars(select(r).where(r.id > after).order_by(r.id).limit(1000))
                ).all()
                if not rows:
                    break
                bad = await asyncio.to_thread(_first_bad, rows, start_id)  # hashing is CPU
                if bad is not None:
                    breaks.append((bad.id, bad.started_at))
                    first = bad.seq or bad.end_seq
                    # Rows after a bad one were not checked: nothing past it counts as good.
                    cap = first - 1 if first else 0
                    good = cap if good is None else min(good, cap)
                    break
                after = rows[-1].id
                session.expunge_all()  # keeps memory flat on a big log
        first_break = min(breaks, key=lambda b: b[0], default=None)
        status = ChainStatus(
            intact=first_break is None,
            broken_id=first_break[0] if first_break else None,
            broken_at=_utc(first_break[1]) if first_break else None,
            checked_at=_now(),
            good_through=good if first_break else None,
        )
        self._chain_cache = (time.monotonic(), status)
        return status

    async def range_intact(self, status: ChainStatus, start: datetime, end: datetime) -> bool:
        """Whether every record started in [start, end) is in the stretch the check verified:
        all of its events, and the begin of a record started later, so none at its end is gone."""
        if status.intact:
            return True
        if status.good_through is None:
            return False
        r = AuditRecord
        async with self._sessionmaker() as session:
            need = await session.scalar(
                select(func.max(func.coalesce(r.end_seq, r.seq))).where(
                    r.started_at >= start, r.started_at < end
                )
            )
            past = await session.scalar(select(func.min(r.seq)).where(r.started_at >= end))
        return past is not None and max(past, need or 0) <= status.good_through

    async def export(
        self,
        start: datetime,
        end: datetime,
        after: tuple[datetime, int] | None = None,
        where: ColumnElement[bool] | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Every record started in [start, end), oldest first, as `fields` gives it; read in
        batches, each its own short read. With `where`, only the records it matches."""
        r = AuditRecord
        query = select(r).where(r.started_at >= start, r.started_at < end)
        if where is not None:
            query = query.where(where)
        last = after
        while True:
            page = query if last is None else query.where(tuple_(r.started_at, r.id) > last)
            async with self._sessionmaker() as session:
                rows = (await session.scalars(page.order_by(r.started_at, r.id).limit(500))).all()
            for row in rows:
                yield fields(row)
            if len(rows) < 500:
                return
            last = (rows[-1].started_at, rows[-1].id)  # keyset on the started_at index

    async def actors(self) -> Sequence[str]:
        """Everyone any record names, people and apps, for the Who filter."""
        # A failed sign-in names whatever a stranger typed: not a person (text search finds it).
        typed = and_(AuditRecord.action == "sign_in", AuditRecord.outcome == "failed")
        query = select(AuditRecord.actor).where(AuditRecord.actor != "", not_(typed)).distinct()
        async with self._sessionmaker() as session:
            names = (await session.execute(query)).scalars().all()
        return sorted(names, key=str.lower)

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


def _hub_row(action: Action, details: dict | None) -> AuditRecord:
    """A record OmniKrux writes about the audit trail itself."""
    return AuditRecord(
        finished_at=None,
        app="hub",
        actor=SYSTEM_ACTOR,
        action=action,
        cluster_id="",
        cluster_name="",
        provider="",
        namespace=None,
        kind="Audit trail",
        name=None,
        outcome=STARTED,
        message=None,
        opened_by=None,
        diff=None,
        details=json.dumps(details) if details is not None else None,
    )


def _matches(row: AuditRecord, start_id: int | None) -> bool:
    """The record still says what its hashes cover; from the chain's start on, it has them."""
    in_chain = start_id is not None and row.id >= start_id
    values = fields(row)
    if row.seq is None:
        begun = not in_chain
    else:
        begun = begin_hash(values) == row.hash
    if row.end_seq is None:  # open: nothing about how it ended may be there yet
        ended = not in_chain or (
            row.outcome == STARTED and row.message is None and row.finished_at is None
        )
    else:
        ended = row.outcome != STARTED and end_hash(values) == row.end_hash
    return begun and ended


def _first_bad(rows: Sequence[AuditRecord], start_id: int | None) -> AuditRecord | None:
    return next((row for row in rows if not _matches(row, start_id)), None)
