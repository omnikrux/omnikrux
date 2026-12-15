"""Run history and the parts not checked, read-only.

GET /pipelines?days=30|90        one row per pipeline: runs, success, flaky jobs, p50, p95, queue,
                                 minutes, weekly success; minutes by platform; repos whose runs the
                                 token cannot read
GET /pipelines/detail?repo_id=&pipeline=   one pipeline: its stats, latest runs, its findings
GET /not-checked                 every part a scan could not read, with the right the token needs"""

from collections import defaultdict
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Query, Request
from sqlalchemy import select

from omnikrux.secops import reads, rules, scanner
from omnikrux.secops.facts import Run
from omnikrux.secops.models import Connection, Finding, Gap, RegistryConn, Repo
from omnikrux.secops.router import DEPENDS, fail, finding_out, iso

router = APIRouter(prefix="/api/secops", dependencies=DEPENDS)
WEEKS = 13
RUN_LIMIT = 100


def stats_out(s: rules.history.PipelineStats) -> dict:
    return {"runs": s.runs, "success_rate": s.success_rate, "flaky_rate": s.flaky_rate,
            "flaky_jobs": [{"job": j, "times": n} for j, n in s.flaky_jobs],
            "p50_seconds": s.p50_seconds, "p95_seconds": s.p95_seconds,
            "queue_p50_seconds": s.queue_p50_seconds, "minutes": s.minutes,
            "slowest_steps": [{"job": j, "step": st, "p50_seconds": p}
                              for j, st, p in s.slowest_steps]}  # fmt: skip


def weekly(runs: list[Run], now) -> list[float | None]:
    """Success rate of each of the last weeks, oldest first; None for a week with no finished run."""
    out = []
    for week in range(WEEKS - 1, -1, -1):
        end, start = now - timedelta(weeks=week), now - timedelta(weeks=week + 1)
        done = [
            r.status
            for r in runs
            if start < r.created <= end and r.status in ("success", "failure")
        ]
        out.append(done.count("success") / len(done) if done else None)
    return out


async def in_scope_repos(session) -> dict[str, tuple[Repo, Connection]]:
    conns = {c.id: c for c in await session.scalars(select(Connection))}
    rows = await session.scalars(select(Repo).where(Repo.listed))
    return {r.id: (r, conns[r.connection_id]) for r in rows
            if scanner.in_scope(conns[r.connection_id], r.full_name)}  # fmt: skip


def repo_ref(repo: Repo, conn: Connection) -> dict:
    return {"id": repo.id, "full_name": repo.full_name, "url": repo.url, "platform": conn.kind}


@router.get("/pipelines")
async def pipelines(request: Request, days: Annotated[int, Query(ge=1, le=90)] = 30) -> dict:
    state = request.app.state
    now = state.clock()
    async with state.sessionmaker() as session:
        repos = await in_scope_repos(session)
        gaps = list(await session.scalars(select(Gap).where(Gap.field == "runs")))
        rows, by_platform, read = [], defaultdict(float), False
        for repo, conn in repos.values():
            runs = await reads.stored_runs(session, repo.id)
            read = read or repo.runs_until is not None
            recent = [r for r in runs if r.created >= now - timedelta(days=days)]
            for s in rules.stats(recent):
                mine = [r for r in recent if r.pipeline == s.pipeline]
                by_platform[conn.kind] += s.minutes
                rows.append({"repo": repo_ref(repo, conn), "pipeline": s.pipeline,
                             "weekly": weekly(mine, now), **stats_out(s)})  # fmt: skip
    rows.sort(key=lambda r: (r["success_rate"] is None, r["success_rate"] or 0, r["pipeline"]))
    return {"days": days, "read": read, "pipelines": rows,
            "minutes_by_platform": dict(by_platform),
            "not_read": [{"repo": repo_ref(*repos[g.repo_id]), "need": g.need}
                         for g in gaps if g.repo_id in repos]}  # fmt: skip


@router.get("/pipelines/detail")
async def pipeline(request: Request, repo_id: str, pipeline: str) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        repo = await session.get(Repo, repo_id)
        conn = await session.get(Connection, repo.connection_id) if repo else None
        if repo is None or conn is None:
            raise fail(404, "not_found", "This repo is not scanned.")
        runs = [r for r in await reads.stored_runs(session, repo.id) if r.pipeline == pipeline]
        found = list(await session.scalars(select(Finding).where(
            Finding.repo_id == repo.id, Finding.area == "runs", Finding.path == pipeline,
            Finding.status.in_(scanner.LIVE))))  # fmt: skip
    if not runs:
        raise fail(404, "not_found", "No runs of this pipeline were read.")
    latest = [{"id": r.id, "commit": r.commit, "branch": r.branch, "event": r.event,
               "status": r.status, "created": iso(r.created), "finished": iso(r.finished),
               "failed_jobs": [j.name for j in r.jobs if j.status == "failure"]}
              for r in runs[:RUN_LIMIT]]  # fmt: skip
    return {"repo": repo_ref(repo, conn), "pipeline": pipeline,
            "weekly": weekly(runs, state.clock()), **stats_out(rules.stats(runs)[0]),
            "latest": latest, "findings": [finding_out(f, repo) for f in found]}  # fmt: skip


def platform_of(gap: Gap, conns: dict, regs: dict) -> str:
    """Gaps of images and registries have no code platform: they name their own source."""
    if gap.connection_id in conns:
        return conns[gap.connection_id].kind
    if gap.connection_id in regs:
        return regs[gap.connection_id].kind
    return "cluster" if gap.connection_id.startswith(("cluster:", "posture:")) else "trivy"


@router.get("/not-checked")
async def not_checked(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        repos = await in_scope_repos(session)
        conns = {c.id: c for c in await session.scalars(select(Connection))}
        regs = {r.id: r for r in await session.scalars(select(RegistryConn))}
        out = []
        for g in await session.scalars(select(Gap).order_by(Gap.connection_id, Gap.field)):
            if g.repo_id is not None and g.repo_id not in repos:
                continue
            repo = repos[g.repo_id][0] if g.repo_id else None
            out.append({"connection_id": g.connection_id, "platform": platform_of(g, conns, regs),
                        "repo": None if repo is None else {"id": repo.id, "full_name": repo.full_name},
                        "org": g.org, "field": g.field, "need": g.need})  # fmt: skip
    return {"not_checked": out}
