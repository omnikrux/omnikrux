"""The process "Get ready for ISO 27001 and SOC 2": read the facts, run every check,
keep the scan as dated evidence, close the tasks whose check now passes, and, while compliance
mode is on, raise a notice and a task for every new blocker. "No audit, no change" holds: a scan
whose audit record can't be written is not kept."""

import asyncio
import logging
import secrets
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.audit.store import Action, AppAuditEntry
from omnikrux.compliance import access, alerting, changes, checks, secops, security
from omnikrux.compliance.models import AccessState, Risk, Scan, Task, utc

log = logging.getLogger(__name__)

DAILY = "compliance (daily scan)"
EVERY = timedelta(days=1)
LOOK_EVERY_SECONDS = 3600.0
AFTER_START_SECONDS = 300.0  # the other apps start with us: a scan now would read them as down
TASK_DAYS = 14  # a task the daily scan makes is due in two weeks


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


async def audited(state: Any, actor: str, action: Action, kind: str, name: str, details, work):
    """Write "started", do `work`, finish the record. Raises `AuditUnavailable` (nothing done)
    when the hub can't write the record."""
    record = await state.audit.begin_app(
        AppAuditEntry(
            actor=actor, app="compliance", action=action, kind=kind, name=name, details=details
        )
    )
    try:
        result = await work()
    except Exception:
        await state.audit.finish(record, "failed", "The change could not be saved.")
        raise
    await state.audit.finish(record, "succeeded")
    return result


async def read_facts(state: Any) -> dict | str:
    """The hub's compliance facts for the whole install, as the app itself: a person's read would
    leave out the mail accounts they can't use, so a plain one could pass. Why not, in words, when
    they can't be read."""
    try:
        return await state.hub.call("GET", "/internal/compliance")
    except HubUnreachable:
        return "The hub can't be reached."
    except HubAnswered as exc:
        if exc.status == 404:
            return "This hub does not share its compliance facts yet."
        if isinstance(exc.detail, dict) and isinstance(exc.detail.get("message"), str):
            return exc.detail["message"]
        return f"The hub answered HTTP {exc.status}."


async def read_clusters(state: Any) -> list[dict] | str:
    try:
        return await state.hub.call("GET", "/internal/clusters")
    except HubUnreachable:
        return "the hub can't be reached."
    except HubAnswered as exc:
        return f"the hub answered HTTP {exc.status}."


async def accepted(session, today: date) -> set[tuple[str, str | None]]:
    rows = await session.scalars(select(Risk).where(Risk.ended_at.is_(None), Risk.expires >= today))
    return {(r.check_id, r.target) for r in rows}


async def attested(session, now: datetime) -> set[str]:
    since = now - timedelta(days=checks.ATTEST_DAYS)
    rows = await session.scalars(
        select(Task.check_id).where(Task.note.is_not(None), Task.done_at >= since)
    )
    return set(rows)


async def latest(session) -> Scan | None:
    return await session.scalar(select(Scan).order_by(Scan.finished_at.desc()).limit(1))


async def latest_read(session) -> Scan | None:
    """The latest scan that read the hub's facts: an outage between two scans is no new issue."""
    return await session.scalar(
        select(Scan)
        .where(func.json_extract(Scan.facts, "$.unread").is_(None))
        .order_by(Scan.finished_at.desc())
        .limit(1)
    )


def _on(scan: Scan | None) -> bool | None:
    return None if scan is None else scan.facts.get("on")


async def run(state: Any, actor: str) -> Scan:
    """One scan at a time (`state.writing`), so a manual and the daily scan never both raise."""
    async with state.writing:
        return await _run(state, actor)


async def blocking_then(session, scan: Scan | None) -> set[tuple[str, str | None]]:
    """What blocked when `scan` ran: a risk that ended or lapsed since makes its issue new again."""
    if scan is None:
        return set()
    then = utc(scan.finished_at)
    taken = {
        (r.check_id, r.target)
        for r in await session.scalars(select(Risk).where(Risk.created_at <= then))
        if r.expires >= then.date() and (r.ended_at is None or utc(r.ended_at) > then)
    }
    return {(r["check"], r["target"]) for r in scan.results if checks.blocks(r, taken)}


def _kept(facts: dict) -> dict:
    """What a scan keeps as evidence: the directory's read and its count, not every person in it
    (up to 50,000 a scan)."""
    read = facts.get("directory")
    if not read:
        return facts
    return facts | {"directory": read | {"people": len(read.get("people") or [])}}


READS = (
    "The hub's facts",
    "The clusters",
    "Security settings",
    "Who can reach what",
    "Alerting",
    "Changes",
    "Security app findings",
)


class Progress:
    """What the running scan is reading, for the page to show: done of total and what is open now."""

    def __init__(self, state: Any, started: datetime) -> None:
        self.state, self.started, self.total, self.running, self.done = (
            state,
            started,
            len(READS) + 1,
            [],
            0,
        )
        state.progress = self

    async def read(self, label: str, work):
        self.running.append(label)
        try:
            return await work
        finally:
            self.running.remove(label)
            self.done += 1

    def out(self) -> dict:
        return {
            "started_at": self.started.isoformat(),
            "done": self.done,
            "total": self.total,
            "reading": list(self.running),
        }


async def _run(state: Any, actor: str) -> Scan:
    started = state.clock()
    progress = Progress(state, started)
    try:
        return await _scan(state, actor, started, progress)
    finally:
        state.progress = None


async def _scan(state: Any, actor: str, started: datetime, progress: Progress) -> Scan:
    r = progress.read
    facts = await r(READS[0], state.read_facts(state))
    clusters = await r(READS[1], read_clusters(state))
    read, reach, alerts, changed, safe = await asyncio.gather(
        r(READS[2], security.read(state, clusters)),
        r(READS[3], access.read(state, clusters, started)),
        r(READS[4], alerting.read(state, started)),
        r(READS[5], changes.read(state, started)),
        r(READS[6], secops.read(state)),
    )
    progress.running.append("Checking and saving the results")
    checked = read.pop("checked")
    async with state.sessionmaker() as session:
        before = await latest_read(session)
        was = await blocking_then(session, before)
        taken = await accepted(session, started.date())
        results = checks.evaluate(
            facts, clusters, await attested(session, started), checked, started
        )
        held = await access.stored(session)
    seen = access.view(reach, held["links"], held["prefixes"], started)
    access.settle(seen, held["reviews"], held["items"], started)
    people_read = reach.get("hub") or {}
    rerouted = access.reroute(seen, people_read, held["reviews"], held["items"], started)
    results += access.results(seen, held["reviews"], started)
    results += alerting.results(alerts, clusters, started)
    results += changes.results(changed)
    results += secops.results(safe)
    scan = Scan(
        id=new_id("scan"),
        started_at=started,
        finished_at=state.clock(),
        started_by=actor,
        # each read kept as it was, dated by its read_at: an old one shows as old, never current
        facts=(_kept(facts) if isinstance(facts, dict) else {"unread": facts})
        | {
            "security": read,
            "access_area": access.kept(seen),
            "alerting": alerting.kept(alerts),
            "changes": changes.kept(changed),
            "secops": safe,
        },
        results=results,
    )
    on = scan.facts.get("on") if isinstance(facts, dict) else _on(before)
    new = [r for r in results if checks.blocks(r, taken) and (r["check"], r["target"]) not in was]
    # Unread facts raise nothing: the facts result would be a task no later scan could close.
    raise_new = bool(on and before and isinstance(facts, dict))
    blockers = sum(checks.blocks(r, taken) for r in results)
    details = {"blockers": blockers, "new_blockers": len(new) if raise_new else 0}
    if rerouted:  # their starter left: an Admin decides them now
        details["rerouted"] = [f"{i.review_id}/{i.key}" for i in rerouted]

    async def keep() -> Scan:
        if isinstance(facts, dict):
            state.switched_on = False  # this scan says whether it is on
        async with state.sessionmaker() as session:
            session.add(scan)
            # shortcut: the whole latest read in one row (the directory too, up to 50,000 people),
            # replaced each scan; split it once the Access pages feel slow
            await session.merge(AccessState(key="read", value=reach, at=started, by=actor))
            fresh = await access.stored(session)  # a reviewer may have decided since the read
            access.settle(seen, fresh["reviews"], fresh["items"], started, close=False)
            access.reroute(seen, people_read, fresh["reviews"], fresh["items"], started)
            await session.flush()
            await access.close_done(session, started)
            passed = {(r["check"], r["target"]) for r in results if r["status"] == "pass"}
            # a cluster removed from OmniKrux has no result any more: its tasks end with it, but
            # only when the cluster list was read, so an outage never closes a task
            ids = {
                c["id"] for c in clusters if isinstance(c, dict) and isinstance(c.get("id"), str)
            }
            known = {(r["check"], r["target"]) for r in results}
            gone = isinstance(facts, dict) and isinstance(clusters, list)
            for task in await session.scalars(select(Task).where(Task.done_at.is_(None))):
                if (task.check_id, task.target) in passed:
                    task.done_at, task.done_by = scan.finished_at, f"the scan {scan.id}"
                elif gone and not ids and task.check_id == alerting.RULES.id and not task.target:
                    # the old "no cluster is connected" finding: with none, there is nothing to check
                    task.done_at = scan.finished_at
                    task.done_by = f"the scan {scan.id}: there is no cluster to check"
                elif (gone and task.target and task.check_id.startswith("K")  # K: the cluster checks
                      and task.target not in ids and (task.check_id, task.target) not in known):  # fmt: skip
                    task.done_at = scan.finished_at
                    task.done_by = f"the scan {scan.id}: its target was removed"
            open_tasks = select(Task.check_id, Task.target).where(Task.done_at.is_(None))
            open_for = {tuple(row) for row in await session.execute(open_tasks)}
            for result in new if raise_new else ():
                if (result["check"], result["target"]) not in open_for:
                    session.add(
                        make_task(result, actor, started.date() + timedelta(days=TASK_DAYS))
                    )
            await session.commit()
        return scan

    kept = await audited(state, actor, "compliance_scan", "scan", scan.id, details, keep)
    if raise_new and new:
        await notify(
            state, f"Compliance: {len(new)} new blocker{'' if len(new) == 1 else 's'} found"
        )
    return kept


def make_task(result: dict, actor: str, due: date | None, owner: str | None = None) -> Task:
    return Task(
        id=new_id("task"),
        check_id=result["check"],
        target=result["target"],
        title=result["title"],
        owner=owner,
        due=due,
        created_by=actor,
    )


async def notify(
    state: Any, title: str, link: str = "/#/compliance", level: str = "warning"
) -> bool:
    body = {"title": title, "link": link, "level": level}
    try:
        await state.hub.call("POST", "/internal/notify", body)
    except (HubUnreachable, HubAnswered) as exc:
        log.warning("Could not raise the compliance notice (%s)", type(exc).__name__)
        return False
    return True


async def due(state: Any) -> bool:
    """A daily scan runs only once an Admin ran the process, a day after the last scan."""
    async with state.sessionmaker() as session:
        last = await latest(session)
    return last is not None and state.clock() - utc(last.finished_at) >= EVERY


async def daily(state: Any) -> None:
    await asyncio.sleep(AFTER_START_SECONDS)
    while True:
        try:
            if await due(state):
                await run(state, DAILY)
        except Exception as exc:  # noqa: BLE001 (the next hour tries again)
            log.warning("The daily compliance scan failed (%s: %s)", type(exc).__name__, exc)
        await asyncio.sleep(LOOK_EVERY_SECONDS)
