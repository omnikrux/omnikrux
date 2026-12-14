"""What Compliance reads from Monitoring (hub relay, read only): rules, contact points, owed
notifications, what fired and whether it was sent, and active silences. No secrets, no addresses."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

from fastapi import APIRouter, Request
from sqlalchemy import func, select

from omnikrux.monitoring.alerts import owed as owing
from omnikrux.monitoring.alerts.api import SilenceProblemOut, SilencesOut, list_silences
from omnikrux.monitoring.alerts.silences import matches as silence_matches
from omnikrux.monitoring.alerts.store import DELIVERIES_TOTAL, KEEP_FOR
from omnikrux.monitoring.models import AlertHistoryRow, AlertOwedRow, DeliveryRow, now, utc

internal = APIRouter(prefix="/internal")

# Caps keep the answer under the relay's limit; a cut answer says so and never passes a check.
RULES, CONTACTS, ITEMS = 500, 200, 200
PROJECTS = 5000  # over all rules
SENT_WITHIN = timedelta(hours=1)  # a firing younger than this may still be on its way
SILENCE_SECONDS = 5  # under the relay's 8, so a silent Alertmanager doesn't lose the whole answer


@internal.get("/evidence")
async def evidence(request: Request) -> dict:
    services = request.app.state.monitoring
    moment = now()
    every = await services.alerts.list_rules()
    targets = [t for t in await services.alerts.targets() if not t.leaving]
    projects = {p.id: p for p in await services.projects.list()}
    points = await services.contact_points.list(decrypt=False)
    by_rule = {r.id: r for r in every}
    by_target = {t.id: t for t in targets}

    async with services.sessionmaker() as session:
        deliveries = list(await session.scalars(select(DeliveryRow).where(DeliveryRow.ok)))
        logged, oldest = (
            await session.execute(select(func.count(), func.min(DeliveryRow.at)))
        ).one()
        waiting = list(
            await session.scalars(select(AlertOwedRow).order_by(AlertOwedRow.created_at))
        )
        fired = list(
            await session.scalars(
                select(AlertHistoryRow)
                .where(AlertHistoryRow.kind == "firing")
                .order_by(AlertHistoryRow.at.desc())
            )
        )

    worked = {p.id: p.last_delivery_at for p in points if p.last_delivery_ok and p.last_delivery_at}
    sent: dict[str, list] = {}
    for d in deliveries:
        at = utc(d.at)
        if d.contact_point_id not in worked or at > worked[d.contact_point_id]:
            worked[d.contact_point_id] = at
        if d.kind == "firing":
            sent.setdefault(d.target_id, []).append(at)

    # A firing muted by a silence of OmniKrux is not owed a notification.
    muted = await services.silences.list(include_expired_since=moment - KEEP_FOR)
    firings: dict[tuple, list] = {}
    for h in fired:
        firings.setdefault((h.target_id, utc(h.at)), []).append(json.loads(h.labels or "{}"))
    counted, unsent, unproven = 0, [], 0
    for (target_id, at), labels in firings.items():
        target = by_target.get(target_id)
        # A rule in a tool sends through that tool: there is no delivery of ours to look for.
        if at > moment - SENT_WITHIN or (target and target.engine != "omnikrux"):
            continue
        counted += 1
        if any(at <= s <= at + SENT_WITHIN for s in sent.get(target_id, ())):
            continue
        if all(
            any(s.starts_at <= at < s.ended_at and silence_matches(s, one) for s in muted)
            for one in labels
        ):
            continue
        rule = by_rule.get(target.rule_id) if target else None
        # Deleting a contact point deletes its deliveries and changes the rule, so for a firing
        # older than that change the log proves nothing either way.
        # A full delivery log has dropped its oldest rows while the firings stay.
        pushed_out = logged >= DELIVERIES_TOTAL and at < utc(oldest)
        if rule is None or rule.updated_at > at or pushed_out:
            unproven += 1
            continue
        project = projects.get(target.project_id)
        unsent.append(
            {
                "rule": rule.name,
                "project": project.name if project else "",
                "at": at.isoformat(),
            }
        )

    owed = []
    for row in waiting[:ITEMS]:
        notice = owing.load(row.notice)
        owed.append(
            {
                "rule": notice.rule_name,
                "project": notice.project_name,
                "contact_id": row.contact_point_id,
                "created_at": utc(row.created_at).isoformat(),
            }
        )

    try:
        silences = await asyncio.wait_for(list_silences(request), SILENCE_SECONDS)
    except TimeoutError:
        late = SilenceProblemOut(
            source_id="", source_name="Alertmanager", message="did not answer in time",
            unreachable=True,
        )  # fmt: skip
        silences = SilencesOut(silences=[], problems=[late])
    active = [s for s in silences.silences if s.state == "active"]

    def of_project(target) -> dict:
        project = projects.get(target.project_id)
        return {
            "name": project.name if project else "",
            "cluster_id": project.cluster_id if project else None,
            "state": target.state,
            "last_eval_at": target.last_eval_at and utc(target.last_eval_at).isoformat(),
        }

    listed, room = [], PROJECTS
    for r in every[:RULES]:
        mine = [of_project(t) for t in targets if t.rule_id == r.id]
        listed.append((r, mine[:room]))
        room -= len(mine[:room])
    cut_projects = sum(t.rule_id in by_rule for t in targets) > PROJECTS

    return {
        "read_at": moment.isoformat(),
        "history_days": KEEP_FOR.days,
        "rules": [
            {
                "id": r.id,
                "name": r.name,
                "engine": r.engine,
                "paused": r.paused,
                "every_seconds": r.condition.every_seconds,
                "contact_ids": list(r.contact_point_ids),
                "receiver": r.channel.receiver if r.channel else None,
                "projects": mine,
            }
            for r, mine in listed
        ],
        "contacts": [
            {
                "id": p.id,
                "name": p.name,
                "type": p.type,
                "last_ok_at": worked[p.id].isoformat() if p.id in worked else None,
            }
            for p in points[:CONTACTS]
        ],
        "owed": owed,
        "fired": counted,
        "unsent": unsent[:ITEMS],
        "unproven": unproven,
        "silences": [
            {
                "matchers": s.matchers[:300],
                "where": s.where.source_name or "OmniKrux",
                "starts_at": s.starts_at.isoformat(),
                "ends_at": s.ends_at.isoformat(),
                "created_by": s.created_by.split("@")[0],  # often an email
            }
            for s in active[:ITEMS]
        ],
        "problems": [f"{p.source_name}: {p.message}" for p in silences.problems],
        "truncated": any(
            (
                len(every) > RULES,
                cut_projects,
                len(points) > CONTACTS,
                len(waiting) > ITEMS,
                len(unsent) > ITEMS,
                len(active) > ITEMS,
            )
        ),
    }
