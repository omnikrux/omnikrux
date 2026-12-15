"""Scans: list a connection's repos, read the wanted files of each, run the checks, keep the
findings. Runs in the background, one scan per connection at a time; a rate limited scan waits
and resumes where it stopped (repos already checked in this scan are skipped).

Findings keep their key (repo, check, path, evidence) across scans. A finding not hit again is
"fixed" only when its file was read this time; one whose file, repo or check is no longer
there is "gone". A file that was not read changes nothing: never passed by not looking."""

import asyncio
import logging
from datetime import date, timedelta
from typing import Any

from sqlalchemy import delete, select, update

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops import rules
from omnikrux.secops.models import CheckOff, Connection, Finding, Fix, Repo, Scan, new_id, utc
from omnikrux.secops.platforms import Platform, PlatformError
from omnikrux.secops.platforms import Repo as PlatformRepo

log = logging.getLogger(__name__)

MAX_FILES = 500  # wanted files read per repo; more says "partly checked"
DUE_DAYS = {"critical": 7, "high": 30, "medium": 90}  # low: no due date
# Score per repo: 100 less these for each open finding, never below 0. Accepted ones count 0.
WEIGHT = {"critical": 25, "high": 10, "medium": 4, "low": 1}
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
EVERY = timedelta(days=1)  # the daily scan
FIX_LOOK = timedelta(hours=1)  # how often open fix PRs and accept end dates are looked at
TICK_SECONDS = 60
UNKNOWN_WAIT = 60.0  # seconds, a rate limit that gave no Retry-After
LIVE = ("open", "accepted")

PLATFORM_SAYS = {
    "auth": "The platform refused the token. Give the connection a new token.",
    "forbidden": "The token may not read this. Give it read rights on the repos.",
    "not_found": "The platform did not find it. It may have been moved or deleted.",
    "unreachable": "The platform can't be reached. The scan tries again on the next run.",
    "conflict": "The branch changed meanwhile. Scan again, then try again.",
    "rate_limited": "The platform's rate limit was reached.",
}


def platform_message(exc: PlatformError) -> str:
    return PLATFORM_SAYS.get(exc.code, "The platform answered with an error.")


def due_for(severity: str, today: date) -> date | None:
    days = DUE_DAYS.get(severity)
    return today + timedelta(days=days) if days else None


def score(findings: list[Finding]) -> int:
    lost = sum(WEIGHT.get(f.severity, 0) for f in findings if f.status == "open")
    return max(0, 100 - lost)


def platform_repo(row: Repo) -> PlatformRepo:
    return PlatformRepo(
        id=row.platform_id,
        full_name=row.full_name,
        default_branch=row.default_branch,
        head=row.head,
        public=row.public,
        archived=row.archived,
        url=row.url,
    )


def platform_for(state: Any, conn: Connection) -> Platform:
    token = state.box.decrypt(conn.token).decode()
    return state.make_platform(conn.kind, token, conn.base_url)


def in_scope(conn: Connection, full_name: str) -> bool:
    if conn.mode == "chosen":
        return full_name in conn.chosen
    return full_name not in conn.excluded


async def notify(state: Any, title: str) -> None:
    """The bell, and the default notification channel the hub has set up."""
    try:
        await state.hub.call("POST", "/internal/notify", {"title": title, "link": "/#/secops",
                                                         "level": "warning"})  # fmt: skip
    except (HubUnreachable, HubAnswered) as exc:
        log.warning("Could not raise the Security notice (%s)", type(exc).__name__)


async def running_scan(session, connection_id: str) -> Scan | None:
    query = select(Scan).where(
        Scan.connection_id == connection_id, Scan.state.in_(("running", "waiting"))
    )
    return (await session.scalars(query)).first()


async def start(state: Any, connection_id: str, actor: str, repo_id: str | None = None) -> Scan:
    """A new scan in the background, or the one already going for this connection."""
    async with state.starting, state.sessionmaker() as session:  # one check-then-insert at a time
        going = await running_scan(session, connection_id)
        if going is not None:
            return going
        scan = Scan(id=new_id("scan"), connection_id=connection_id, repo_id=repo_id,
                    started_at=state.clock(), started_by=actor, state="running")  # fmt: skip
        session.add(scan)
        await session.commit()
    launch(state, scan.id)
    return scan


def launch(state: Any, scan_id: str) -> None:
    if scan_id in state.scans:
        return
    task = asyncio.create_task(run(state, scan_id))
    state.scans[scan_id] = task
    task.add_done_callback(lambda _: state.scans.pop(scan_id, None))


async def run(state: Any, scan_id: str) -> None:
    critical = 0
    try:
        critical = await _run(state, scan_id)
    except Exception as exc:  # noqa: BLE001 (said on the scan; the next run tries again)
        log.warning("A Security scan failed (%s)", type(exc).__name__)
        async with state.sessionmaker() as session:
            scan = await session.get(Scan, scan_id)
            if scan is not None and scan.state == "running":
                scan.state, scan.finished_at = "failed", state.clock()
                scan.error = "The scan stopped on an unexpected error. It runs again tomorrow."
                await session.commit()
    finally:
        if critical:
            plural = "" if critical == 1 else "s"
            await notify(state, f"Security: {critical} new critical finding{plural}")


async def _run(state: Any, scan_id: str) -> int:
    """The scan's work; the number of new critical findings."""
    async with state.sessionmaker() as session:
        scan = await session.get(Scan, scan_id)
        conn = await session.get(Connection, scan.connection_id) if scan else None
        if scan is None:
            return 0
        if conn is None:  # its connection was removed meanwhile: never relaunch it
            await session.delete(scan)
            await session.commit()
            return 0
        scan.state, scan.resume_at, scan.error = "running", None, None
        await session.commit()
        started = utc(scan.started_at)
    platform = platform_for(state, conn)
    critical = 0
    try:
        listed = await platform.repos()
        targets = await _keep_listing(state, conn, scan_id, listed)
        for row_id in targets:
            async with state.sessionmaker() as session:
                row = await session.get(Repo, row_id)
                if row.checked_at is not None and utc(row.checked_at) >= started:
                    continue  # done before a rate limit paused this scan
            critical += await scan_repo(state, platform, conn, row, scan_id)
        async with state.sessionmaker() as session:
            scan = await session.get(Scan, scan_id)
            scan.state, scan.finished_at = "done", state.clock()
            await session.commit()
    except PlatformError as exc:
        async with state.sessionmaker() as session:
            scan = await session.get(Scan, scan_id)
            if exc.code == "rate_limited":
                wait = exc.retry_after if exc.retry_after is not None else UNKNOWN_WAIT
                scan.state = "waiting"
                scan.resume_at = state.clock() + timedelta(seconds=max(wait, 1))
                scan.error = f"{platform_message(exc)} The scan goes on by itself after that."
            else:
                scan.state, scan.finished_at = "failed", state.clock()
                scan.error = platform_message(exc)
            await session.commit()
    finally:
        await platform.aclose()
    return critical


async def _keep_listing(state: Any, conn: Connection, scan_id: str, listed) -> list[str]:
    """Store every listed repo; the ids of the repos this scan checks."""
    async with state.sessionmaker() as session:
        scan = await session.get(Scan, scan_id)
        rows = {
            r.platform_id: r
            for r in await session.scalars(select(Repo).where(Repo.connection_id == conn.id))
        }
        seen = set()
        for repo in listed:
            seen.add(repo.id)
            row = rows.get(repo.id)
            if row is None:
                row = Repo(id=new_id("repo"), connection_id=conn.id, platform_id=repo.id,
                           state="not_checked", files_read=0)  # fmt: skip
                session.add(row)
                rows[repo.id] = row
            row.full_name, row.default_branch, row.head = (
                repo.full_name,
                repo.default_branch,
                repo.head,
            )
            row.public, row.archived, row.url, row.listed = (
                repo.public,
                repo.archived,
                repo.url,
                True,
            )
        gone = [
            r.id
            for pid, r in rows.items()
            if pid not in seen or r.archived or not in_scope(conn, r.full_name)
        ]
        for pid, row in rows.items():
            if pid not in seen:
                row.listed = False
        if gone:
            await session.execute(
                update(Finding)
                .where(Finding.repo_id.in_(gone), Finding.status.in_(LIVE))
                .values(
                    status="gone", closed_at=state.clock(), note="The repo is no longer scanned."
                )
            )
        targets = [
            r.id
            for r in sorted(rows.values(), key=lambda r: r.full_name)
            if r.listed and not r.archived and in_scope(conn, r.full_name)
            and (scan.repo_id is None or r.id == scan.repo_id)
        ]  # fmt: skip
        scan.repos_total = len(targets)
        await session.commit()
    return targets


async def scan_repo(
    state: Any, platform: Platform, conn: Connection, row: Repo, scan_id: str
) -> int:
    """Check one repo. PlatformError "rate_limited" goes up to pause the scan; any other
    platform error marks this repo and the scan goes on."""
    repo = platform_repo(row)
    try:
        paths = await platform.tree(repo)
        want = sorted(p for p in paths if rules.wanted(p))
        files: dict[str, str] = {}
        unread = 0
        for path in want[:MAX_FILES]:
            text = await platform.read(repo, path)
            if text is None:
                unread += 1
            else:
                files[path] = text
    except PlatformError as exc:
        if exc.code == "rate_limited":
            raise
        async with state.sessionmaker() as session:
            stored = await session.get(Repo, row.id)
            stored.state, stored.note, stored.checked_at = (
                "error",
                platform_message(exc),
                state.clock(),
            )
            if exc.code == "not_found":  # the repo is gone: its findings come back if it returns
                await session.execute(
                    update(Finding)
                    .where(Finding.repo_id == row.id, Finding.status.in_(LIVE))
                    .values(
                        status="gone", closed_at=state.clock(), note="The repo is no longer there."
                    )
                )
            await _done_one(session, scan_id)
            await session.commit()
        return 0
    facts = rules.RepoFacts(public=repo.public, default_branch=repo.default_branch,
                            paths=frozenset(paths))  # fmt: skip
    hits = rules.scan(files, facts)
    notes = []
    if len(want) > MAX_FILES:
        notes.append(
            f"Checked the first {MAX_FILES} of {len(want)} pipeline files and Dockerfiles."
        )
    if unread:
        notes.append(f"{unread} file{'' if unread == 1 else 's'} could not be read "
                     "(binary or over 1 MB), so not checked.")  # fmt: skip
    async with state.sessionmaker() as session:
        new_critical = await keep(state, session, scan_id, row.id, hits, files, frozenset(paths),
                                  complete=not notes)  # fmt: skip
        stored = await session.get(Repo, row.id)
        stored.state = "partly" if notes else "checked"
        stored.note = " ".join(notes) or None
        stored.files_read, stored.checked_at = len(files), state.clock()
        await _done_one(session, scan_id)
        await session.commit()
    return new_critical


async def _done_one(session, scan_id: str) -> None:
    scan = await session.get(Scan, scan_id)
    scan.repos_done += 1


def _file_gone(finding: Finding, paths) -> bool:
    # Only a file finding can lose its file; other targets close when their check says so.
    return finding.target_kind == "file" and finding.path not in paths and not _creates(finding)


async def keep(
    state: Any, session, scan_id: str, repo_id: str, hits, files, paths, *, complete: bool
) -> int:
    """Merge this repo's hits into its findings; the number of new critical ones."""
    now = state.clock()
    today = now.date()
    off = await checks_off(session, repo_id)
    existing = {
        (f.check_id, f.path, f.evidence): f
        for f in await session.scalars(select(Finding).where(Finding.repo_id == repo_id))
    }
    hit_keys = set()
    new_critical = 0
    added = 0
    for hit in hits:
        check = rules.CHECKS.get(hit.check)
        key = (hit.check, hit.path, hit.evidence)
        if hit.check in off or check is None or key in hit_keys:
            continue
        hit_keys.add(key)
        finding = existing.get(key)
        if finding is None:
            finding = Finding(id=new_id("fnd"), repo_id=repo_id, check_id=hit.check,
                              path=hit.path, evidence=hit.evidence, first_seen=now)  # fmt: skip
            session.add(finding)
            finding.status, finding.due = "open", due_for(hit.severity, today)
            added += 1
            new_critical += hit.severity == "critical"
        elif finding.status not in LIVE:
            finding.status, finding.closed_at = "open", None
            finding.due = due_for(hit.severity, today)
            finding.note = "Found again after it was closed."
        if finding.status == "accepted" and finding.accept_until and finding.accept_until < today:
            finding.status, finding.note = "open", "The acceptance ended."
        finding.area, finding.system = check.area, check.system
        finding.severity, finding.title, finding.line = hit.severity, hit.title, hit.line
        finding.why, finding.steps, finding.last_seen = hit.why, hit.steps, now
        finding.edits = [{"path": e.path, "old": e.old, "new": e.new} for e in hit.edits]
    for key, finding in existing.items():
        if key in hit_keys or finding.status not in LIVE:
            continue
        if finding.check_id in off or finding.check_id not in rules.CHECKS:
            finding.status = "gone"
            finding.note = (
                "The check was turned off."
                if finding.check_id in off
                else "The check is no longer part of Security."
            )
        elif finding.path in files or complete or _file_gone(finding, paths):
            gone = _file_gone(finding, paths)
            finding.status = "gone" if gone else "fixed"
            finding.note = "The file is no longer there." if gone else None
        else:
            continue  # its file was not read this time: unknown, left as it was
        finding.closed_at = now
    scan = await session.get(Scan, scan_id)
    scan.new_findings += added
    return new_critical


def _creates(finding: Finding) -> bool:
    """A finding about a file that should exist (".dockerignore"): its path is not in the tree
    while it is open, so a missing path means nothing."""
    return any(e.get("old") == "" and e.get("path") == finding.path for e in finding.edits)


async def checks_off(session, repo_id: str) -> set[str]:
    query = select(CheckOff.check_id).where(
        (CheckOff.repo_id == repo_id) | (CheckOff.repo_id.is_(None))
    )
    return set(await session.scalars(query))


async def look_at_fixes(state: Any) -> None:
    """Hourly: each open fix PR's state. Merged: its repo is checked again, so the finding closes
    by itself. Closed unmerged: the finding stays open with a note. Ended acceptances reopen."""
    today = state.clock().date()
    async with state.sessionmaker() as session:
        await session.execute(
            update(Finding)
            .where(Finding.status == "accepted", Finding.accept_until < today)
            .values(status="open", note="The acceptance ended.")
        )
        await session.commit()
        fixes = list(await session.scalars(select(Fix).where(Fix.status == "open")))
    for fix in fixes:
        async with state.sessionmaker() as session:
            row = await session.get(Repo, fix.repo_id)
            conn = await session.get(Connection, row.connection_id) if row else None
        if conn is None:
            continue
        platform = platform_for(state, conn)
        try:
            now_state = await platform.fix_state(platform_repo(row), fix.number)
        except PlatformError as exc:
            if exc.code != "not_found":
                log.info("Could not read fix PR state (%s)", exc.code)
                continue
            now_state = "missing"
        finally:
            await platform.aclose()
        if now_state == "open":
            continue
        async with state.sessionmaker() as session:
            stored = await session.get(Fix, fix.id)
            if stored is None:  # its connection was removed meanwhile
                continue
            stored.status = "closed" if now_state == "missing" else now_state
            finding = await session.get(Finding, fix.finding_id)
            if finding is not None and now_state != "merged":
                finding.note = (
                    "The fix PR was not found on the platform."
                    if now_state == "missing"
                    else "The fix PR was closed without merging."
                )
            await session.commit()
        if now_state == "merged":
            await start(state, conn.id, "Security, after a fix PR merged", repo_id=row.id)


async def forget(session, connection_id: str) -> None:
    """A removed connection takes its repos, findings, fixes and scans with it."""
    repo_ids = select(Repo.id).where(Repo.connection_id == connection_id)
    await session.execute(delete(Fix).where(Fix.repo_id.in_(repo_ids)))
    await session.execute(delete(Finding).where(Finding.repo_id.in_(repo_ids)))
    await session.execute(delete(CheckOff).where(CheckOff.repo_id.in_(repo_ids)))
    await session.execute(delete(Repo).where(Repo.connection_id == connection_id))
    await session.execute(delete(Scan).where(Scan.connection_id == connection_id))


async def tick(state: Any) -> None:
    """Resume paused or interrupted scans, start the daily ones, look at fix PRs hourly."""
    now = state.clock()
    async with state.sessionmaker() as session:
        for scan in await session.scalars(
            select(Scan).where(Scan.state.in_(("running", "waiting")))
        ):
            if scan.state == "running" or utc(scan.resume_at) <= now:
                launch(state, scan.id)
        for conn in await session.scalars(select(Connection)):
            last = (await session.scalars(
                select(Scan.started_at).where(Scan.connection_id == conn.id, Scan.repo_id.is_(None))
                .order_by(Scan.started_at.desc()).limit(1)
            )).first()  # fmt: skip
            if last is None or now - utc(last) >= EVERY:
                await start(state, conn.id, "Security, the daily scan")
    if state.fixes_looked_at is None or now - state.fixes_looked_at >= FIX_LOOK:
        state.fixes_looked_at = now
        await look_at_fixes(state)


async def jobs(state: Any) -> None:
    while True:
        try:
            await tick(state)
        except Exception as exc:  # noqa: BLE001 (the next minute tries again)
            log.warning("Security's scheduled work failed (%s: %s)", type(exc).__name__, exc)
        await asyncio.sleep(TICK_SECONDS)
