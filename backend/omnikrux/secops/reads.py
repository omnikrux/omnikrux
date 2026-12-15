"""What a scan reads beyond files: repo settings, organizations and run history. The findings go
through `scanner.keep`; this module holds the parts not checked (Gaps) and 90 days of run
summaries. A part the token could not read is a Gap naming the right it needs, never a pass."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select

from omnikrux.secops import facts
from omnikrux.secops.models import Gap, Repo, RunRow, new_id, utc
from omnikrux.secops.platforms import PlatformError

KEEP_DAYS = 90
OVERLAP = timedelta(days=1)  # re-read a day back: a run that finished late is caught, ids dedupe
ORG_PREFIX = "org:"

RUNS_NEED = {
    "github": "Actions: read on the repo",
    "gitlab": "Reporter role on the project (read pipelines)",
    "azure": "Build (read) on the project",
}
ORGS_NEED = {
    "github": "Organization: members read",
    "gitlab": "Group Owner role",
    "azure": "Project Collection Administrator",
}
ALL_ORGS = "*"  # the org of a gap for the list of organizations itself
SETTINGS_NEED = {
    "github": "Administration: read on the repo",
    "gitlab": "Maintainer role on the project",
    "azure": "Project Collection Administrator",
}

# Checks fed by a settings field: while the field is not read, an open finding stays as it is.
REPO_FIELDS = {
    "plat.default-unprotected": ("branch",),
    "plat.force-push": ("branch",),
    "plat.admins-bypass": ("branch",),
    "plat.no-required-reviews": ("branch", "branch.required_reviews"),
    "plat.no-required-checks": ("branch", "branch.required_checks"),
    "plat.fork-pr-no-approval": ("fork_approval",),
    "plat.token-write-default": ("token_write_default",),
    "plat.secret-any-branch": ("secrets", "secrets.group"),
    "plat.runner-public-repos": ("runners", "runners.org"),
    "plat.old-write-key": ("keys",),
    "plat.outside-writer": ("collaborators",),
}
ORG_FIELDS = {
    "id.owner-no-mfa": ("members", "mfa"),
    "id.member-no-mfa": ("members", "mfa"),
    "id.too-many-owners": ("members",),
    "id.broad-app": ("apps",),
    "id.old-write-key": ("keys",),
}


def org_key(connection_id: str, name: str) -> str:
    """The id org findings carry where repo findings carry a repo id."""
    return f"{ORG_PREFIX}{connection_id}:{name}"


def unread(table: dict[str, tuple[str, ...]], missing) -> frozenset[str]:
    return frozenset(c for c, keys in table.items() if any(k in missing for k in keys))


async def replace_gaps(session, connection_id: str, rows, *, repo_id=None, org=None,
                       settings=True, runs=True) -> None:  # fmt: skip
    """The parts not checked for one repo or organization, as this scan found them. A part this
    scan could not tell about (a network error) keeps what the last scan said: settings=False
    leaves the settings gaps, runs=False the runs gap."""
    where = Gap.repo_id == repo_id if repo_id else Gap.org == org
    if settings or runs:
        part = Gap.field.is_not(None) if settings and runs else (
            Gap.field != "runs" if settings else Gap.field == "runs")  # fmt: skip
        await session.execute(delete(Gap).where(Gap.connection_id == connection_id, where, part))
    for field, need in rows:
        session.add(Gap(id=new_id("gap"), connection_id=connection_id, repo_id=repo_id, org=org,
                        field=field, need=need))  # fmt: skip


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.astimezone(UTC).isoformat()


def _when(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


def job_json(job: facts.Job) -> dict:
    return {"name": job.name, "status": job.status, "queued": _iso(job.queued),
            "started": _iso(job.started), "finished": _iso(job.finished),
            "steps": [[s.name, s.seconds] for s in job.steps]}  # fmt: skip


def run_from_row(row: RunRow) -> facts.Run:
    jobs = tuple(
        facts.Job(j["name"], j["status"], _when(j["queued"]), _when(j["started"]),
                  _when(j["finished"]), tuple(facts.Step(n, s) for n, s in j["steps"]))
        for j in row.jobs
    )  # fmt: skip
    return facts.Run(row.run_id, row.pipeline, row.commit, row.branch, row.event, row.status,
                     utc(row.created), utc(row.finished), jobs)  # fmt: skip


async def read_runs(state: Any, platform, repo, row_id: str) -> tuple[bool, str | None]:
    """Read the runs created since the last complete read and store their summaries. Returns
    (read, need): read is True after a complete read; need names the right a forbidden token
    lacks. A rate limit stores what was read, then goes up to pause the scan."""
    now = state.clock()
    oldest = now - timedelta(days=KEEP_DAYS)
    async with state.sessionmaker() as session:
        until = utc((await session.get(Repo, row_id)).runs_until)
        await session.execute(delete(RunRow).where(RunRow.created < oldest))  # every repo's
        await session.commit()
    since = oldest if until is None else max(oldest, until - OVERLAP)
    got: list[facts.Run] = []
    failure: PlatformError | None = None
    try:
        async for run in platform.runs(repo, since):
            got.append(run)
    except PlatformError as exc:
        failure = exc
    async with state.sessionmaker() as session:
        have = set(await session.scalars(select(RunRow.run_id).where(RunRow.repo_id == row_id)))
        for r in got:
            if r.id not in have:
                have.add(r.id)
                session.add(RunRow(id=new_id("run"), repo_id=row_id, run_id=r.id,
                                   pipeline=r.pipeline, commit=r.commit, branch=r.branch,
                                   event=r.event, status=r.status, created=r.created.astimezone(UTC),
                                   finished=r.finished and r.finished.astimezone(UTC),
                                   jobs=[job_json(j) for j in r.jobs]))  # fmt: skip
        if failure is None:  # a complete read, even of nothing
            row = await session.get(Repo, row_id)
            row.runs_until = max([utc(r.created) for r in got] + [until or oldest])
        await session.commit()
    if failure is None:
        return True, None
    if failure.code == "rate_limited":
        raise failure
    return False, RUNS_NEED[platform.kind] if failure.code in ("forbidden", "not_found") else None


async def stored_runs(session, repo_id: str) -> list[facts.Run]:
    query = select(RunRow).where(RunRow.repo_id == repo_id).order_by(RunRow.created.desc())
    return [run_from_row(r) for r in await session.scalars(query)]
