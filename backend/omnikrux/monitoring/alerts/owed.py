"""Notices no contact point took yet: kept in the database, sent again until one takes them.

A resolve, "can't check" and "checking again" have no other memory (a firing notice is picked
again because its instance stays untold). A rule deleted, or moved to another tool or source,
while it fires leaves a resolve here too, written in the same transaction that drops its
instances, so the incident it opened is closed."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.monitoring.alerts.contact_points.types import Notice, NoticeInstance
from omnikrux.monitoring.alerts.rule_expr import render_message
from omnikrux.monitoring.models import (
    AlertInstanceRow,
    AlertOwedRow,
    AlertRuleRow,
    AlertTargetRow,
    utc,
)

RESOLVED_SUMMARY = "{count} resolved."
OWED_KEEP = timedelta(hours=24)  # an older notice is dropped: the incident is long past
BACKOFF_FIRST = timedelta(minutes=1)
BACKOFF_MAX = timedelta(hours=4)


def next_try(now: datetime, attempts: int) -> datetime:
    """1, 2, 4 ... minutes after a failed try, never beyond 4 hours."""
    return now + min(BACKOFF_FIRST * 2 ** max(attempts - 1, 0), BACKOFF_MAX)


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def dump(notice: Notice) -> str:
    return json.dumps(
        {
            "kind": notice.kind,
            "rule_name": notice.rule_name,
            "project_name": notice.project_name,
            "severity": notice.severity,
            "summary": notice.summary,
            "link_hint": notice.link_hint,
            "dedup_key": notice.dedup_key,
            "instances": [
                {
                    "labels": dict(i.labels),
                    "value": i.value,
                    "starts_at": _iso(i.starts_at),
                    "ends_at": _iso(i.ends_at),
                    "message": i.message,
                }
                for i in notice.instances
            ],
        }
    )


def load(blob: str) -> Notice:
    data = json.loads(blob)

    def moment(value: str | None) -> datetime | None:
        return datetime.fromisoformat(value) if value else None

    return Notice(
        kind=data["kind"],
        rule_name=data["rule_name"],
        project_name=data["project_name"],
        severity=data["severity"],
        summary=data["summary"],
        link_hint=data["link_hint"],
        dedup_key=data["dedup_key"],
        instances=tuple(
            NoticeInstance(
                labels=i["labels"],
                value=i["value"],
                starts_at=moment(i["starts_at"]),
                ends_at=moment(i["ends_at"]),
                message=i["message"],
            )
            for i in data["instances"]
        ),
    )


async def owe(
    session: AsyncSession,
    target_id: str,
    cp_ids: Sequence[str],
    notice: Notice,
    now: datetime,
    attempts: int = 0,
) -> None:
    """Remember `notice` for each contact point (replacing an older one of the same incident)."""
    for cp_id in cp_ids:
        old = await session.scalar(
            select(AlertOwedRow).where(
                AlertOwedRow.target_id == target_id,
                AlertOwedRow.contact_point_id == cp_id,
                AlertOwedRow.dedup_key == notice.dedup_key,
            )
        )
        created = now
        merged = notice
        if old is not None:
            before = load(old.notice)
            if before.kind == "resolved" and notice.kind == "resolved":
                # Two resolves of one incident are both owed: keep every series, newest wins.
                kept = {tuple(sorted(i.labels.items())): i for i in before.instances}
                kept.update({tuple(sorted(i.labels.items())): i for i in notice.instances})
                merged = replace(
                    notice,
                    instances=tuple(kept.values()),
                    summary=RESOLVED_SUMMARY.format(count=len(kept)),
                )
                created = utc(old.created_at)
            await session.delete(old)
            await session.flush()
        session.add(
            AlertOwedRow(
                target_id=target_id,
                contact_point_id=cp_id,
                dedup_key=notice.dedup_key,
                notice=dump(merged),
                created_at=created,
                next_at=next_try(now, attempts) if attempts else now,
                attempts=attempts,
            )
        )
    await session.flush()


async def owe_closing(
    session: AsyncSession, target_ids: Sequence[str], now: datetime, reason: str
) -> None:
    """Before these targets lose their instances: a "resolved" for each firing one that was
    told, owed to the rule's contact points. `reason` ends the summary ("The rule was
    deleted.")."""
    if not target_ids:
        return
    rows = await session.execute(
        select(AlertInstanceRow, AlertTargetRow, AlertRuleRow)
        .join(AlertTargetRow, AlertTargetRow.id == AlertInstanceRow.target_id)
        .join(AlertRuleRow, AlertRuleRow.id == AlertTargetRow.rule_id)
        .where(
            AlertInstanceRow.target_id.in_(target_ids),
            AlertInstanceRow.state == "firing",
            AlertInstanceRow.last_notified_at.is_not(None),
        )
        .order_by(AlertInstanceRow.target_id, AlertInstanceRow.fingerprint)
    )
    by_target: dict[str, list] = {}
    for instance, target, rule in rows:
        by_target.setdefault(target.id, [target, rule, []])[2].append(instance)
    for target_id, (target, rule, instances) in by_target.items():
        cp_ids = json.loads(rule.contact_point_ids)
        if not cp_ids:
            continue
        project = await session.scalar(
            text("SELECT name FROM monitoring_projects WHERE id = :id"), {"id": target.project_id}
        )
        ended = []
        for i in instances:
            labels = json.loads(i.labels)
            ended.append(
                NoticeInstance(
                    labels=labels,
                    value=i.value,
                    starts_at=utc(i.fired_at) or utc(i.active_since),
                    ends_at=now,
                    message=render_message(rule.message, labels, i.value) if rule.message else "",
                )
            )
        notice = Notice(
            kind="resolved",
            rule_name=rule.name,
            project_name=project,
            severity=rule.severity,
            summary=f"{RESOLVED_SUMMARY.format(count=len(ended))} {reason}",
            instances=tuple(ended),
            link_hint=None,
            dedup_key=f"omnikrux-{target_id}",
        )
        await owe(session, target_id, cp_ids, notice, now)
