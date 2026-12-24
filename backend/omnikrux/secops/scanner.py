"""Scans: list a connection's repos, read the wanted files of each, run the checks, keep the
findings. Runs in the background, one scan per connection at a time; a rate limited scan waits
and resumes where it stopped (repos already checked in this scan are skipped).

Findings keep their key (repo, check, path, evidence) across scans. A finding not hit again is
"fixed" only when its file was read this time; one whose file, repo or check is no longer
there is "gone". A file that was not read changes nothing: never passed by not looking."""

import asyncio
import logging
from contextvars import ContextVar
from datetime import date, timedelta
from typing import Any

from sqlalchemy import delete, select, update

from omnikrux.appkit import HubAnswered, HubClient, HubUnreachable
from omnikrux.secops import clusters, code, exploits, exposure, identity, images, reads, rules
from omnikrux.secops.models import (
    CheckOff,
    CodeRef,
    Connection,
    Finding,
    Fix,
    Gap,
    PackageRow,
    Repo,
    RunRow,
    Sbom,
    Scan,
    new_id,
    utc,
)
from omnikrux.secops.platforms import Platform, PlatformError
from omnikrux.secops.platforms import Repo as PlatformRepo
from omnikrux.secops.siem import scan as siem_scan

log = logging.getLogger(__name__)

MAX_FILES = 500  # wanted files read per repo; more says "partly checked"
DUE_DAYS = {"critical": 7, "high": 30, "medium": 90}  # low: no due date
# Score per repo: 100 less these for each open finding, never below 0. Accepted ones count 0.
WEIGHT = {"critical": 25, "high": 10, "medium": 4, "low": 1}
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
EVERY = timedelta(days=1)  # the daily scan
# A live scan that could not reach an app runs again after these, at most that often: the apps
# start together, so the first scan is often too early.
RETRY = (timedelta(minutes=2), timedelta(minutes=10), timedelta(minutes=30))
AWAY = (
    "app_not_responding",
    "app_not_installed",
)  # the hub's words; the latter until it says hello
DAILY = "Security, the daily scan"
FIX_LOOK = timedelta(hours=1)  # how often open fix PRs and accept end dates are looked at
TICK_SECONDS = 60
UNKNOWN_WAIT = 60.0  # seconds, a rate limit that gave no Retry-After
LIVE = ("open", "accepted")
FILE_AREAS = frozenset({"cicd", "dockerfile"})
TARGET_KIND = {"platform": "setting", "identity": "org", "runs": "pipeline", "images": "image",
               "exposure": "exposure", "siem": "siem", "detections": "detection"}  # fmt: skip
IMAGES = "images"  # the connection id of the scan of images (clusters and registries)

PLATFORM_SAYS = {
    "auth": "The platform refused the token. Give the connection a new token.",
    "forbidden": "The token may not read this. Give it read rights on the repos.",
    "not_found": "The platform did not find it. It may have been moved or deleted.",
    "unreachable": "The platform can't be reached. The scan tries again on the next run.",
    "conflict": "The branch changed meanwhile. Scan again, then try again.",
    "rate_limited": "The platform's rate limit was reached.",
}


# The live scan running in this task collects here the apps it could not reach.
MISSED: ContextVar[list[str] | None] = ContextVar("secops_missed", default=None)


class Hub(HubClient):
    """Security's hub client, noting the calls that did not get to an app."""

    async def call(self, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        try:
            return await super().call(method, path, *args, **kwargs)
        except (HubUnreachable, HubAnswered) as exc:
            missed = MISSED.get()
            detail = exc.detail if isinstance(exc, HubAnswered) else None
            away = isinstance(detail, dict) and detail.get("code") in AWAY
            if missed is not None and (isinstance(exc, HubUnreachable) or away):
                missed.append(path)
            raise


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


async def notify(state: Any, title: str, level: str = "warning") -> None:
    """The bell, and the default notification channel the hub has set up."""
    try:
        await state.hub.call("POST", "/internal/notify", {"title": title, "link": "/#/secops",
                                                         "level": level})  # fmt: skip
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
            await notify(state, f"Security: {critical} new critical finding{plural}", "critical")


async def _run(state: Any, scan_id: str) -> int:
    """The scan's work; the number of new critical findings."""
    async with state.sessionmaker() as session:
        scan = await session.get(Scan, scan_id)
        conn = await session.get(Connection, scan.connection_id) if scan else None
        if scan is None:
            return 0
        if scan.connection_id == IMAGES:
            scan.state, scan.resume_at, scan.error = "running", None, None
            await session.commit()
            missed: list[str] = []
            MISSED.set(missed)
            broken: list[
                str
            ] = []  # the parts that stopped: old results of those must not look current
            try:
                await exploits.refresh(state)  # first: the findings below use it
            except Exception as exc:  # noqa: BLE001 (exploit data never stops the scan)
                log.warning("The exploit data refresh failed (%s)", type(exc).__name__)
            try:
                critical = await clusters.run_live(state, scan_id)
            except Exception as exc:  # noqa: BLE001 (the clusters part never stops the images scan)
                log.warning("The clusters part of the scan failed (%s)", type(exc).__name__)
                critical = 0
                broken.append("clusters")
            try:
                critical += await identity.run(state, scan_id)
            except Exception as exc:  # noqa: BLE001 (identity never stops the images scan)
                log.warning("The identity part of the scan failed (%s)", type(exc).__name__)
                broken.append("identity")
            try:
                critical += await images.run(state, scan_id)
            except Exception as exc:  # noqa: BLE001 (exposure still runs, the scan says it failed)
                log.warning("The images part of the scan failed (%s)", type(exc).__name__)
                broken.append("images")
            try:
                critical += await exposure.run(state, scan_id)
            except Exception as exc:  # noqa: BLE001 (exposure never stops the images scan)
                log.warning("The exposure part of the scan failed (%s)", type(exc).__name__)
                broken.append("exposure")
            try:
                critical += await siem_scan.run(state, scan_id)
            except Exception as exc:  # noqa: BLE001 (the SIEM never stops the images scan)
                log.warning("The SIEM part of the scan failed (%s)", type(exc).__name__)
                broken.append("SIEM")
            async with state.sessionmaker() as session:  # done only now: every finding is written
                scan = await session.get(Scan, scan_id)
                scan.finished_at = state.clock()
                if broken:
                    scan.state = "failed"
                    scan.error = (f"The {', '.join(broken)} part of the scan stopped on an unexpected error."
                                  " It runs again tomorrow.")  # fmt: skip
                else:
                    scan.state = "done"
                await session.commit()
            # shortcut: kept in memory, so a restart between two tries waits for the daily scan.
            if not missed:
                state.retry_at, state.retries = None, 0
            elif state.retry_at is None and state.retries < len(RETRY):
                state.retry_at = state.clock() + RETRY[state.retries]
                state.retries += 1
            return critical
        if conn is None:  # its connection was removed meanwhile: never relaunch it
            await session.delete(scan)
            await session.commit()
            return 0
        scan.state, scan.resume_at, scan.error = "running", None, None
        await session.commit()
        started, only_repo = utc(scan.started_at), scan.repo_id
    platform = platform_for(state, conn)
    critical = 0
    try:
        listed = await platform.repos()
        targets = await _keep_listing(
            state, conn, scan_id, listed, set(getattr(platform, "skipped", ()) or ())
        )
        for row_id in targets:
            async with state.sessionmaker() as session:
                row = await session.get(Repo, row_id)
                if row.checked_at is not None and utc(row.checked_at) >= started:
                    continue  # done before a rate limit paused this scan
            try:
                critical += await scan_repo(state, platform, conn, row, scan_id)
            except PlatformError:
                raise
            except Exception as exc:  # noqa: BLE001 (one odd repo never stops the scan of the rest)
                log.warning("A repo could not be checked (%s)", type(exc).__name__)
                await _repo_failed(state, row_id, scan_id)
        if only_repo is None:  # a scan of one repo (after a fix PR) leaves organizations alone
            critical += await scan_orgs(state, platform, conn, scan_id)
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


async def _repo_failed(state: Any, row_id: str, scan_id: str) -> None:
    async with state.sessionmaker() as session:
        stored = await session.get(Repo, row_id)
        stored.state, stored.checked_at = "error", state.clock()
        stored.note = "This repo could not be checked because of an unexpected error."
        await _done_one(session, scan_id)
        await session.commit()


async def _keep_listing(
    state: Any, conn: Connection, scan_id: str, listed, skipped: frozenset[str] | set[str] = ()
) -> list[str]:
    """Store every listed repo; the ids of the repos this scan checks. `skipped`: full names the
    token may not read today. They stay as they were, findings included."""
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
        for row in rows.values():
            if row.full_name in skipped and row.platform_id not in seen:
                row.state, row.checked_at = "error", state.clock()
                row.note = "The token may not read this repo."
        gone = [
            r.id
            for pid, r in rows.items()
            if (pid not in seen and r.full_name not in skipped)
            or r.archived
            or not in_scope(conn, r.full_name)
        ]
        for pid, row in rows.items():
            if pid not in seen and row.full_name not in skipped:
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
            and not (r.platform_id not in seen and r.full_name in skipped)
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
        code_files, code_notes = await code.read_files(platform, repo, paths, files)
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
    hits = await asyncio.to_thread(rules.scan, files, facts)
    cut = rules.long_lines(files)
    notes = [
        f"Partly checked: {path} has {len(at)} line{'' if len(at) == 1 else 's'} over "
        f"{rules.MAX_LINE} characters (first: line {at[0]}), left out."
        for path, at in sorted(cut.items())
    ]
    odd = await asyncio.to_thread(rules.odd_yaml, {**files, **code_files})
    notes += [
        f"Partly checked: {path} repeats too much (YAML aliases or depth) to be read in full."
        for path in odd
    ]
    if len(want) > MAX_FILES:
        notes.append(
            f"Checked the first {MAX_FILES} of {len(want)} pipeline files and Dockerfiles."
        )
    if unread:
        notes.append(f"{unread} file{'' if unread == 1 else 's'} could not be read "
                     "(binary or over 1 MB), so not checked.")  # fmt: skip
    new_critical = await read_more(state, platform, conn, row, repo, scan_id, facts, files,
                                   complete=not notes)  # fmt: skip
    async with state.sessionmaker() as session:
        # a file with a line left out was not wholly read: its findings are not closed
        read_whole = {p: t for p, t in files.items() if p not in cut and p not in odd}
        new_critical += await keep(state, session, scan_id, row.id, hits, read_whole,
                                   frozenset(paths), complete=not notes,
                                   areas=FILE_AREAS)  # fmt: skip
        await session.commit()
    found, code_gap = await code.scan_repo(
        state, row, code_files, frozenset(paths), scan_id, complete=not code_notes
    )
    new_critical += found
    new_critical += await clusters.scan_repo(
        state, row, code_files, frozenset(paths), scan_id, complete=not (code_notes or odd)
    )
    notes += code_notes
    if code_gap:
        notes.append(f"Code was not checked: {code_gap}")
    async with state.sessionmaker() as session:
        stored = await session.get(Repo, row.id)
        stored.state = "partly" if notes else "checked"
        stored.note = " ".join(notes) or None
        stored.files_read, stored.checked_at = len(files), state.clock()
        await _done_one(session, scan_id)
        await session.commit()
    return new_critical


async def read_more(state, platform, conn, row, repo, scan_id, facts, files, *, complete) -> int:
    """Settings and run history of one repo: findings, run summaries and the parts not checked.
    A rate limit goes up and pauses the scan; any other platform error leaves that part as it was."""
    critical, gaps = 0, []
    try:
        s = await platform.settings(repo)
        sure = True
    except PlatformError as exc:
        if exc.code == "rate_limited":
            raise
        s = None
        sure = exc.code in ("forbidden", "not_found")  # else: not told, the old gaps stay
        if sure:
            gaps.append(("settings", reads.SETTINGS_NEED[conn.kind]))
    if s is not None:
        hits = rules.check_repo_settings(s, facts, files)
        if conn.kind == "azure":  # no CODEOWNERS there: reviewers come from branch policies
            hits = [h for h in hits if h.check != "plat.pipeline-no-codeowners"]
        held = reads.unread(reads.REPO_FIELDS, s.missing)
        if not complete:  # some pipeline files were not read
            held |= {"plat.pipeline-no-codeowners"}
        gaps += list(s.missing.items())
        async with state.sessionmaker() as session:
            critical += await keep(state, session, scan_id, row.id, hits, {}, frozenset(),
                                   complete=True, areas=frozenset({"platform"}),
                                   hold=lambda f: f.check_id in held)  # fmt: skip
            await session.commit()
    read, need = await reads.read_runs(state, platform, repo, row.id)
    if need:
        gaps.append(("runs", need))
    if read:
        async with state.sessionmaker() as session:
            runs = await reads.stored_runs(session, row.id)
            hits = rules.check_history(rules.stats(runs), runs, files)
            critical += await keep(
                state, session, scan_id, row.id, hits, files, frozenset(), complete=True,
                areas=frozenset({"runs"}),
                hold=lambda f: f.check_id != "runs.flaky" and f.path not in files,
            )  # fmt: skip
            await session.commit()
    async with state.sessionmaker() as session:
        await reads.replace_gaps(session, conn.id, gaps, repo_id=row.id, settings=sure,
                                 runs=read or bool(need))  # fmt: skip
        await session.commit()
    return critical


async def scan_orgs(state: Any, platform: Platform, conn: Connection, scan_id: str) -> int:
    """Organization settings and members: identity findings, one place per organization."""
    try:
        orgs = await platform.orgs()
    except PlatformError as exc:
        if exc.code == "rate_limited":
            raise
        if exc.code in ("forbidden", "not_found"):
            async with state.sessionmaker() as session:
                await reads.replace_gaps(session, conn.id, [("orgs", reads.ORGS_NEED[conn.kind])],
                                         org=reads.ALL_ORGS)  # fmt: skip
                await session.commit()
        return 0  # not read: the identity findings stay as they were
    critical, seen = 0, []
    for org in orgs:
        key = reads.org_key(conn.id, org.name)
        seen.append(key)
        held = reads.unread(reads.ORG_FIELDS, org.missing)
        async with state.sessionmaker() as session:
            await reads.replace_gaps(session, conn.id, list(org.missing.items()), org=org.name)
            critical += await keep(
                state, session, scan_id, key, rules.check_org(org, state.clock()), {}, frozenset(),
                complete=True, areas=frozenset({"identity"}),
                hold=lambda f, held=held: f.check_id in held,
            )  # fmt: skip
            await session.commit()
    async with state.sessionmaker() as session:
        await session.execute(delete(Gap).where(
            Gap.connection_id == conn.id, Gap.org.is_not(None),
            Gap.org.not_in([o.name for o in orgs])))  # fmt: skip
        await session.execute(
            update(Finding)
            .where(Finding.repo_id.like(f"{reads.ORG_PREFIX}{conn.id}:%"), Finding.repo_id.not_in(seen),
                   Finding.status.in_(LIVE))
            .values(status="gone", closed_at=state.clock(),
                    note="The organization is no longer visible to the token.")
        )  # fmt: skip
        await session.commit()
    return critical


async def _done_one(session, scan_id: str) -> None:
    scan = await session.get(Scan, scan_id)
    scan.repos_done += 1


def _file_gone(finding: Finding, paths) -> bool:
    # Only a file finding can lose its file; other targets close when their check says so.
    return finding.target_kind == "file" and finding.path not in paths and not _creates(finding)


async def keep(
    state: Any, session, scan_id: str, repo_id: str, hits, files, paths, *, complete: bool,
    areas: frozenset[str], hold=lambda f: False,
) -> int:  # fmt: skip
    """Merge hits into the findings of `areas` (file hits and platform reads close their own
    findings only); the number of new critical ones. `hold(finding)` says the input of that
    finding was not read this time, so it stays as it was."""
    now = state.clock()
    today = now.date()
    off = await checks_off(session, repo_id)
    existing = {
        _key(f.area, f.check_id, f.path, f.evidence, f.place): f
        for f in await session.scalars(select(Finding).where(Finding.repo_id == repo_id))
        if f.area in areas
    }
    hit_keys = set()
    new_critical = 0
    added = 0
    for hit in hits:
        check = rules.CHECKS.get(hit.check)
        key = _key(check.area if check else "", hit.check, hit.path, hit.evidence, hit.place)
        if hit.check in off or check is None or key in hit_keys:
            continue
        hit_keys.add(key)
        finding = existing.get(key)
        if finding is None:
            finding = Finding(id=new_id("fnd"), repo_id=repo_id, check_id=hit.check,
                              path=hit.path, evidence=hit.evidence, first_seen=now)  # fmt: skip
            finding.target = {} if check.area in FILE_AREAS else (
                {"pipeline": hit.path} if check.area == "runs" else {"place": hit.place})  # fmt: skip
            live = hit.target is not None and hit.target.get("source") == "live"
            finding.target_kind = "cluster_object" if live else TARGET_KIND.get(check.area, "file")
            session.add(finding)
            finding.status, finding.due = "open", due_for(hit.severity, today)
            added += 1
            new_critical += hit.severity == "critical"
        elif finding.status not in LIVE:
            # a repo lost for a day (gone) must not cost an acceptance that is still running
            kept = (finding.status == "gone" and finding.accept_until is not None
                    and finding.accept_until >= today)  # fmt: skip
            finding.status, finding.closed_at = ("accepted" if kept else "open"), None
            if not kept:
                finding.due, finding.accept_until = due_for(hit.severity, today), None
            finding.note = "Found again after it was closed."
        if finding.status == "accepted" and finding.accept_until and finding.accept_until < today:
            finding.status, finding.note = "open", "The acceptance ended."
        finding.area, finding.system = check.area, check.system
        finding.severity, finding.title, finding.line = hit.severity, hit.title, hit.line
        finding.place, finding.evidence = hit.place, hit.evidence
        finding.why, finding.steps, finding.last_seen = hit.why, hit.steps, now
        finding.edits = [{"path": e.path, "old": e.old, "new": e.new} for e in hit.edits]
        if hit.target is not None:
            kept = {
                k: v for k, v in finding.target.items() if k == "live"
            }  # set by the cluster scan
            finding.target = hit.target | kept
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
        elif hold(finding):
            continue  # its input was not read this time: unknown, left as it was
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


def _key(
    area: str, check_id: str, path: str, evidence: str, place: str = ""
) -> tuple[str, str, str]:
    """A file finding is its line (it keeps its history when the line moves). Settings, identity
    and run findings are one per check and place: their evidence (a share, a list of names)
    changes from scan to scan and must not make a new finding."""
    if area in (
        "images",
        "code",
        "clusters",
    ):  # one per image, per file and package or rule, per object
        return (check_id, path, place)
    if area == "exposure":  # path is the entry point and vulnerability: a rename keeps the history
        return (check_id, path, "")
    return (check_id, path, evidence if area in FILE_AREAS or not area else "")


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
    await clusters.look_at_prs(state)


async def forget(session, connection_id: str) -> None:
    """A removed connection takes its repos, findings, fixes and scans with it."""
    repo_ids = select(Repo.id).where(Repo.connection_id == connection_id)
    await session.execute(delete(Fix).where(Fix.repo_id.in_(repo_ids)))
    await session.execute(delete(Finding).where(Finding.repo_id.in_(repo_ids)))
    await session.execute(
        delete(Finding).where(Finding.repo_id.like(f"{reads.ORG_PREFIX}{connection_id}:%"))
    )
    await session.execute(delete(RunRow).where(RunRow.repo_id.in_(repo_ids)))
    await clusters.forget_repos(session, repo_ids)  # before the repos go
    await session.execute(delete(Gap).where(Gap.connection_id == connection_id))
    await session.execute(delete(CheckOff).where(CheckOff.repo_id.in_(repo_ids)))
    await session.execute(delete(Repo).where(Repo.connection_id == connection_id))
    await session.execute(delete(Scan).where(Scan.connection_id == connection_id))
    # What the repos' files gave: packages, SBOMs, the images they name, the code gaps.
    await session.execute(delete(PackageRow).where(PackageRow.source_kind == "repo",
                                                   PackageRow.source_id.in_(repo_ids)))  # fmt: skip
    await session.execute(
        delete(Sbom).where(Sbom.source_kind == "repo", Sbom.source_id.in_(repo_ids))
    )
    await session.execute(delete(CodeRef).where(CodeRef.repo_id.in_(repo_ids)))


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
                await start(state, conn.id, DAILY)
        last = (await session.scalars(
            select(Scan.started_at).where(Scan.connection_id == IMAGES)
            .order_by(Scan.started_at.desc()).limit(1)
        )).first()  # fmt: skip
        due = last is None or now - utc(last) >= EVERY
        if due:
            state.retries = 0
        if due or (state.retry_at is not None and now >= state.retry_at):
            state.retry_at = None
            await start(state, IMAGES, DAILY)
    if state.fixes_looked_at is None or now - state.fixes_looked_at >= FIX_LOOK:
        state.fixes_looked_at = now
        await look_at_fixes(state)
    from omnikrux.secops.detections import (
        sources as detection_sources,
    )  # lazy: sources imports this module

    await detection_sources.poll(state)


async def jobs(state: Any) -> None:
    while True:
        try:
            await tick(state)
        except Exception as exc:  # noqa: BLE001 (the next minute tries again)
            log.warning("Security's scheduled work failed (%s: %s)", type(exc).__name__, exc)
        await asyncio.sleep(TICK_SECONDS)
