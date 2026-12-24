"""Who is told what after a check of a rule OmniKrux runs.

One check of a target builds at most one `Notice` and sends it to each contact point of the rule
(grouped per rule and check). It holds the instances that are newly firing (or firing and never
told: a delivery that failed everywhere, or a silence that ended), those still firing whose last
notice is older than `REPEAT_SECONDS`, and those resolved that somebody was told about. Instances
an active silence matches are left out and marked `silenced`; nothing is sent when nothing is
left. An instance's `last_notified_at` moves only once its notice reached at least one contact
point.

Telling is kept per contact point (`InstanceRecord.told_to`): one that failed is tried again on
the next check, with a back-off that doubles up to `REPEAT_SECONDS`, while the others are not sent
the same notice twice. A notice that is not about an instance still firing (a resolve, "can't
check", "checking again") that no contact point took is owed in the database (`owed.py`) and sent
again by `send_owed`. Notices to one contact point about one target go out in order.

Deliveries run in the background, at most `DELIVERY_CONCURRENCY` attempts at once (a retry wait
holds no slot), each through `senders.deliver` (its retries), so a slow contact point never holds
up a check or another notice. Each delivery is recorded (the delivery log and the contact point's
last delivery) with copy that carries no secret.

`instances_lock(target_id)` serialises the writes of a target's instances between the engine (a
check) and this notifier (marking what was told), so neither overwrites the other."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.alerts.contact_points.senders import DROPPED, deliver
from omnikrux.monitoring.alerts.contact_points.types import (
    DeliveryFailed,
    Notice,
    NoticeInstance,
    UnknownContactPoint,
)
from omnikrux.monitoring.alerts.evaluate import StepResult
from omnikrux.monitoring.alerts.owed import (
    CHECKING_AGAIN_SUMMARY,
    LINK_HINT,
    OWED_KEEP,
    RESOLVED_SUMMARY,
    next_try,
)
from omnikrux.monitoring.alerts.rule_expr import render_message
from omnikrux.monitoring.alerts.silences import Silence, silenced_by
from omnikrux.monitoring.alerts.store import InstanceRecord, RuleRecord, TargetRecord
from omnikrux.monitoring.models import now as now_utc

if TYPE_CHECKING:
    from omnikrux.monitoring.services import MonitoringServices

log = logging.getLogger(__name__)

# A firing instance is told again after this long (4 hours); so is a rule that still can't be
# checked.
REPEAT_SECONDS = 14400
# Deliveries running at once, every contact point together.
DELIVERY_CONCURRENCY = 4
# How long `drain` waits for queued deliveries (at shutdown too).
DRAIN_SECONDS = 15.0

NoticeReason = Literal["evaluation", "cant_check", "checking_again"]

# -- copy --------------------------------------------------------------------------------------

FIRING_SUMMARY = "{count} firing ({op} {threshold})."
CANT_CHECK_SUMMARY = "OmniKrux couldn't check this rule {count} times in a row. {message}"
BELL_TITLE = "{rule} is firing in {project}"


def dedup_key(target_id: str, reason: NoticeReason) -> str:
    """One incident per target for what fires, and one for not being checked: a resolve closes
    the firing incident; a "checking again" closes the one "can't check" opened."""
    if reason == "evaluation":
        return f"omnikrux-{target_id}"
    return f"omnikrux-{target_id}-cant-check"


def _due(instance: InstanceRecord, cp_id: str, now: datetime) -> bool:
    """Whether a firing instance is to be told to this contact point: never told to it, or told
    `REPEAT_SECONDS` ago. An instance told before telling was kept per contact point counts as
    told to all."""
    told = instance.told_to.get(cp_id)
    if told is None and not instance.told_to:
        told = instance.last_notified_at
    return told is None or (now - told).total_seconds() >= REPEAT_SECONDS


def _by_labels(instance: InstanceRecord) -> list[tuple[str, str]]:
    """Instances in a message read in the order of their labels."""
    return sorted(instance.labels.items())


def _threshold(value: float) -> str:
    return f"{value:g}"


class _LockEntry:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.users = 0


class Notifier:
    def __init__(
        self,
        services: MonitoringServices,
        *,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        clock: Callable[[], datetime] = now_utc,
    ) -> None:
        self._services = services
        self._sleep = sleep
        self._clock = clock
        self._slots = asyncio.Semaphore(DELIVERY_CONCURRENCY)
        self._tasks: set[asyncio.Task] = set()
        self._in_flight: set[tuple[str, str, str]] = set()  # (target, fingerprint, contact point)
        self._locks: dict[object, _LockEntry] = {}
        # (target, contact point) -> (do not tell before, failed groups in a row)
        self._backoff: dict[tuple[str, str], tuple[datetime, int]] = {}
        self._owed_busy: set[int] = set()
        # Targets whose firing episode is already in the hub's bell.
        # shortcut: kept in memory, so a restart while a rule fires may post one repeat notice;
        # upgrade if that proves noisy.
        self._belled: set[str] = set()

    def forget_belled(self, live: set[str]) -> None:
        """Drop the bell memory of targets no longer checked (paused, deleted), so a rule that
        fires again after being enabled again gets a new notice."""
        self._belled &= live

    def forget_targets(self, live: set[str]) -> None:
        """Drop the back-off of targets that are gone."""
        for key in [k for k in self._backoff if k[0] not in live]:
            del self._backoff[key]

    # -- the per-target lock -------------------------------------------------------------------

    @asynccontextmanager
    async def instances_lock(self, target_id: str) -> AsyncIterator[None]:
        """Held while a target's instances are read and written back."""
        async with self._keyed(target_id):
            yield

    @asynccontextmanager
    async def _keyed(self, key: object) -> AsyncIterator[None]:
        entry = self._locks.get(key)
        if entry is None:
            entry = self._locks[key] = _LockEntry()
        entry.users += 1
        try:
            async with entry.lock:
                yield
        finally:
            entry.users -= 1
            if entry.users == 0 and self._locks.get(key) is entry:
                del self._locks[key]

    # -- notify --------------------------------------------------------------------------------

    async def notify(
        self,
        target: TargetRecord,
        rule: RuleRecord,
        project_name: str,
        result: StepResult | None,
        kind: NoticeReason,
        now: datetime,
    ) -> None:
        """Queue what this check of `target` has to tell (see the module's words). Returns once
        the notice is queued; `drain` waits for the deliveries."""
        cp_ids = list(rule.contact_point_ids)
        if kind == "evaluation":
            plans = await self._evaluation_notices(target, rule, project_name, result, now)
        else:
            notice = self._state_notice(target, rule, project_name, kind)
            plans = {cp_id: (notice, frozenset()) for cp_id in cp_ids}
        for cp_id, (notice, marks) in plans.items():
            self._in_flight |= {(target.id, fp, cp_id) for fp in marks}
            self._spawn(self._send(cp_id, target.id, notice, marks, now))

    async def _evaluation_notices(
        self,
        target: TargetRecord,
        rule: RuleRecord,
        project_name: str,
        result: StepResult | None,
        now: datetime,
    ) -> dict[str, tuple[Notice, frozenset[str]]]:
        """Per contact point: the notice for it and the fingerprints it tells as firing."""
        silences = await self._services.silences.active(now)
        async with self.instances_lock(target.id):
            current = await self._services.alerts.instances(target.id)
            current = await self._mark_silenced(target.id, current, silences)
        self._tell_bell(target, rule, project_name, current, now)
        # A resolve is sent even while silenced when the firing notice went out before.
        resolved = [
            r
            for r in (result.resolved if result is not None else ())
            if r.last_notified_at is not None
            or (
                any(
                    (target.id, r.fingerprint, cp) in self._in_flight
                    for cp in rule.contact_point_ids
                )
                and not silenced_by(silences, r.labels)
            )
        ]
        resolved.sort(key=_by_labels)
        still_firing = any(i.state == "firing" and not i.silenced for i in current)
        plans: dict[str, tuple[Notice, frozenset[str]]] = {}
        for cp_id in rule.contact_point_ids:
            backed_off = self._backoff.get((target.id, cp_id), (now, 0))[0] > now
            firing = (
                []
                if backed_off
                else [
                    i
                    for i in current
                    if i.state == "firing"
                    and not i.silenced
                    and (target.id, i.fingerprint, cp_id) not in self._in_flight
                    and _due(i, cp_id, now)
                ]
            )
            if not firing and not resolved:
                continue
            firing.sort(key=_by_labels)
            parts = []
            if firing:
                parts.append(
                    FIRING_SUMMARY.format(
                        count=len(firing),
                        op=rule.condition.op,
                        threshold=_threshold(rule.condition.threshold),
                    )
                )
            if resolved:
                parts.append(RESOLVED_SUMMARY.format(count=len(resolved)))
            instances = [self._instance(rule, i, None) for i in firing]
            instances += [self._instance(rule, r, now) for r in resolved]
            notice = Notice(
                kind="firing" if firing or still_firing else "resolved",
                rule_name=rule.name,
                project_name=project_name,
                severity=rule.severity,
                summary=" ".join(parts),
                instances=tuple(instances),
                link_hint=LINK_HINT,
                dedup_key=dedup_key(target.id, "evaluation"),
            )
            plans[cp_id] = (notice, frozenset(i.fingerprint for i in firing))
        return plans

    def resolved_notice(
        self,
        rule: RuleRecord,
        project_name: str,
        target_id: str,
        ended: Sequence[InstanceRecord],
        now: datetime,
        *,
        still_firing: bool = False,
    ) -> Notice:
        """The notice for resolved instances, as the engine owes it in the transaction that drops
        them (a crash before the delivery must not lose the resolve). While other series of the
        target still fire, it is a "firing" notice that carries the ended ones: delivered late,
        it must not close an incident that is still open."""
        ordered = sorted(ended, key=_by_labels)
        return Notice(
            kind="firing" if still_firing else "resolved",
            rule_name=rule.name,
            project_name=project_name,
            severity=rule.severity,
            summary=RESOLVED_SUMMARY.format(count=len(ordered)),
            instances=tuple(self._instance(rule, r, now) for r in ordered),
            link_hint=LINK_HINT,
            dedup_key=dedup_key(target_id, "evaluation"),
        )

    def _tell_bell(
        self,
        target: TargetRecord,
        rule: RuleRecord,
        project_name: str,
        current: Sequence[InstanceRecord],
        now: datetime,
    ) -> None:
        """One bell-only notice when a rule starts firing (the hub's bell, no channel). Nothing
        while the same episode goes on, on a resolve, or while every firing instance is silenced."""
        firing = [i for i in current if i.state == "firing"]
        if not firing:
            self._belled.discard(target.id)
            return
        if target.id in self._belled or all(i.silenced for i in firing):
            return
        self._belled.add(target.id)
        body = {
            "app": "monitoring",
            "title": BELL_TITLE.format(rule=rule.name, project=project_name)[
                :200
            ],  # the hub's limit
            "when": now.isoformat(),
            "link": f"/#/monitoring/alerts/{quote(rule.id, safe='')}",
            "level": "warning",
            "bell_only": True,
        }
        self._spawn(self._post_bell(body))

    async def _post_bell(self, body: dict) -> None:
        hub = self._services.hub
        if hub is None:
            return
        try:
            await hub.call("POST", "/internal/notify", body)
        except (HubUnreachable, HubAnswered) as exc:  # not retried: the next episode posts again
            log.warning("Could not post a bell notice through the hub (%s)", type(exc).__name__)

    def _state_notice(
        self,
        target: TargetRecord,
        rule: RuleRecord,
        project_name: str,
        kind: Literal["cant_check", "checking_again"],
    ) -> Notice:
        if kind == "cant_check":
            summary = CANT_CHECK_SUMMARY.format(
                count=target.failures, message=target.message or ""
            ).strip()
        else:
            summary = CHECKING_AGAIN_SUMMARY
        return Notice(
            kind=kind,
            rule_name=rule.name,
            project_name=project_name,
            severity=rule.severity,
            summary=summary,
            instances=(),
            link_hint=LINK_HINT,
            dedup_key=dedup_key(target.id, kind),
        )

    @staticmethod
    def _instance(rule: RuleRecord, i: InstanceRecord, ended: datetime | None) -> NoticeInstance:
        message = render_message(rule.message, i.labels, i.value) if rule.message else ""
        return NoticeInstance(
            labels=dict(i.labels),
            value=i.value,
            starts_at=i.fired_at or i.active_since,
            ends_at=ended,
            message=message,
        )

    async def _mark_silenced(
        self, target_id: str, current: Sequence[InstanceRecord], silences: Sequence[Silence]
    ) -> list[InstanceRecord]:
        """Each instance with `silenced` as the active silences say now; written back when that
        changed (under the instances lock). An instance whose silence ended forgets when it was
        told, so it is told again at once while it still fires (a resolve sent meanwhile may have
        closed its incident). While silenced it keeps `last_notified_at`: its resolve is still
        sent, because the notice that opened the incident went out."""
        marked = []
        for i in current:
            silenced = bool(silenced_by(silences, i.labels))
            if i.silenced and not silenced:
                marked.append(replace(i, silenced=False, last_notified_at=None, told_to={}))
            else:
                marked.append(replace(i, silenced=silenced))
        if marked != list(current):
            await self._services.alerts.replace_instances(target_id, marked, only_existing=True)
        return marked

    # -- deliveries ----------------------------------------------------------------------------

    def _spawn(self, work: Awaitable[None]) -> None:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._finished)

    def _finished(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            log.warning("A notification delivery failed unexpectedly (%s)", type(exc).__name__)

    async def _send(
        self,
        cp_id: str,
        target_id: str,
        notice: Notice,
        marks: frozenset[str],
        now: datetime,
    ) -> None:
        keys = {(target_id, fp, cp_id) for fp in marks}
        alerts = self._services.alerts
        ok = False
        try:
            async with self._keyed(("order", target_id, cp_id)):
                ok, message = await self._attempt(cp_id, notice)
                if message is not None or ok:
                    await self._record(cp_id, target_id, notice, ok, message)
                if ok:
                    self._backoff.pop((target_id, cp_id), None)
                    # A firing notice takes the owed resolve only when it carried those series.
                    if not marks or notice.has_ended:
                        await alerts.drop_owed(
                            target_id,
                            cp_id,
                            notice.dedup_key,
                            only_ended=bool(marks),
                            sent=notice.instances if notice.has_ended else None,
                        )
                    if marks:
                        await self._mark_told(target_id, cp_id, marks, now)
                elif message is not None:
                    if marks:
                        # The resolved instances are gone from the store: owe them on their own.
                        gone = tuple(i for i in notice.instances if i.ends_at is not None)
                        if gone:
                            part = replace(
                                notice,
                                instances=gone,
                                summary=RESOLVED_SUMMARY.format(count=len(gone)),
                            )
                            await alerts.owe_notice(target_id, cp_id, part, now, attempts=1)
                        failed = self._backoff.get((target_id, cp_id), (now, 0))[1] + 1
                        self._backoff[(target_id, cp_id)] = (next_try(now, failed), failed)
                    else:
                        await alerts.owe_notice(target_id, cp_id, notice, now, attempts=1)
        except Exception as exc:  # noqa: BLE001 (logged; the next check tells it again)
            log.warning(
                "Couldn't finish a delivery for target %s (%s)", target_id, type(exc).__name__
            )
        finally:
            self._in_flight -= keys

    async def send_owed(self, now: datetime) -> None:
        """Send again the notices still owed whose time has come (the engine calls it on each
        tick); one nobody can take for a day is dropped."""
        alerts = self._services.alerts
        for row in await alerts.owed(now, skip=self._owed_busy):
            if now - row.created_at > OWED_KEEP:
                await alerts.owed_done(row.id)
                continue
            self._owed_busy.add(row.id)
            self._spawn(self._send_owed(row, now))

    async def _send_owed(self, row, now: datetime) -> None:
        alerts = self._services.alerts
        try:
            async with self._keyed(("order", row.target_id, row.contact_point_id)):
                notice = await alerts.owed_notice(row.id)  # as it is now, after any partial send
                if notice is None:  # taken or replaced while we waited
                    return
                if notice.has_ended and notice.kind in ("firing", "resolved"):
                    # What the target needs now, not what it needed when this was owed.
                    now_firing = any(
                        i.state == "firing" and not i.silenced
                        for i in await alerts.instances(row.target_id)
                    )
                    notice = replace(notice, kind="firing" if now_firing else "resolved")
                ok, message = await self._attempt(row.contact_point_id, notice)
                if message is not None or ok:
                    await self._record(row.contact_point_id, row.target_id, notice, ok, message)
                if ok or message is None:  # taken, or the contact point is gone
                    await alerts.owed_done(row.id)
                else:
                    await alerts.owed_failed(row.id, now)
        except Exception as exc:  # noqa: BLE001 (logged; it is tried again)
            log.warning("Couldn't send an owed notice (%s)", type(exc).__name__)
        finally:
            self._owed_busy.discard(row.id)

    async def _attempt(self, cp_id: str, notice: Notice) -> tuple[bool, str | None]:
        """(delivered, copy when not). A contact point deleted since is skipped: (False, None)."""
        try:
            cp = await self._services.contact_points.get(cp_id)
        except UnknownContactPoint:
            return False, None
        try:
            await deliver(self._services.senders, cp, notice, sleep=self._sleep, slot=self._slots)
        except DeliveryFailed as exc:
            # Some recipients got it: delivered, with the warning kept in the delivery record.
            return exc.delivered_some, exc.message
        except Exception as exc:  # noqa: BLE001 (said in words; its own text may hold an address)
            log.warning(
                "Contact point %s (%s) failed unexpectedly: %s", cp.id, cp.type, type(exc).__name__
            )
            return False, DROPPED.format(name=cp.name)
        return True, None

    async def _record(
        self, cp_id: str, target_id: str, notice: Notice, ok: bool, message: str | None
    ) -> None:
        at = self._clock()
        try:
            await self._services.contact_points.add_delivery(
                cp_id, target_id, notice.kind, ok, message, at
            )
            await self._services.contact_points.record_delivery(cp_id, ok, message, at)
        except UnknownContactPoint:
            pass  # deleted while the notice was on its way
        except Exception as exc:  # noqa: BLE001 (the delivery itself is done; only its record is lost)
            log.warning(
                "A delivery to contact point %s wasn't recorded (%s)", cp_id, type(exc).__name__
            )

    async def _mark_told(
        self, target_id: str, cp_id: str, marks: frozenset[str], at: datetime
    ) -> None:
        """This contact point took the firing notice for `marks`."""
        alerts = self._services.alerts
        async with self.instances_lock(target_id):
            current = await alerts.instances(target_id)
            told = [
                replace(i, last_notified_at=at, told_to={**i.told_to, cp_id: at})
                if i.fingerprint in marks
                and i.state == "firing"
                and i.fired_at is not None
                and i.fired_at <= at
                else i
                for i in current
            ]
            if told != current:
                await alerts.replace_instances(target_id, told, only_existing=True)

    async def drain(self, timeout: float = DRAIN_SECONDS) -> bool:
        """Wait for the queued deliveries, at most `timeout` seconds; whether all finished."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while self._tasks:
            left = deadline - loop.time()
            if left <= 0:
                return False
            await asyncio.wait(set(self._tasks), timeout=left)
        return True

    async def close(self) -> None:
        """Cancel the deliveries still running (after `drain`) and wait until they have
        stopped."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
