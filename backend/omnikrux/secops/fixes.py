"""Fix PRs, plan then apply (the same shape as Cloud's plan and apply, built here).

POST /findings/{id}/fixes   plan: read each file at the commit the last scan saw, make the edits,
                            show the exact diff; nothing is sent to the platform
GET  /fixes/{id}            a plan or an opened PR
POST /fixes/{id}/apply      open the PR from that plan: the audit record first, then the
                            platform; a new branch and a PR, never a push to the default branch

Operators may do both; no second OmniKrux approver (the PR's own review is the gate)."""

import difflib
import secrets
from dataclasses import replace

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select

from omnikrux.audit.store import AppAuditEntry, AuditUnavailable, actor_of, no_audit_message
from omnikrux.secops import code, rules, scanner
from omnikrux.secops.models import Connection, Finding, Fix, Repo, new_id
from omnikrux.secops.platforms import PlatformError
from omnikrux.secops.router import DEPENDS, WRITE, fail, finding_or_404, fix_out

router = APIRouter(prefix="/api/secops", dependencies=DEPENDS)
OPEN = ("opening", "open")


def platform_failed(exc: PlatformError) -> HTTPException:
    status = 429 if exc.code == "rate_limited" else 409 if exc.code == "conflict" else 502
    return fail(status, f"platform_{exc.code}", scanner.platform_message(exc))


def branch_for(check: str) -> str:
    return f"omnikrux/fix-{check.replace('.', '-')}-{secrets.token_hex(3)}"


def body_for(finding: Finding) -> str:
    where = (
        (finding.path or finding.place)
        if finding.line is None
        else f"{finding.path}, line {finding.line}"
    )
    return (f"**What:** {finding.title}\n\n**Why:** {finding.why}\n\n**Where:** `{where}`\n\n"
            "Opened from OmniKrux Security.")  # fmt: skip


def diff_of(path: str, old: str | None, new: str) -> str:
    lines = difflib.unified_diff(
        (old or "").splitlines(keepends=True), new.splitlines(keepends=True),
        "/dev/null" if old is None else f"a/{path}", f"b/{path}",
    )  # fmt: skip
    return "".join(line if line.endswith("\n") else line + "\n" for line in lines)


async def repo_and_connection(session, repo_id: str) -> tuple[Repo, Connection]:
    row = await session.get(Repo, repo_id)
    conn = row and await session.get(Connection, row.connection_id)
    if conn is None:
        raise fail(404, "not_found", "This repo is no longer scanned.")
    return row, conn


@router.post("/findings/{finding_id}/fixes", status_code=201, dependencies=WRITE)
async def plan(finding_id: str, request: Request) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        finding = await finding_or_404(session, finding_id)
        if finding.status != "open" or not finding.edits:
            raise fail(409, "not_fixable", "Only an open finding with a known fix gets a fix PR.")
        if finding.check_id == "code.dependency":
            # Edits are saved at scan time: one worked out by an older rule could lower a version.
            t = finding.target
            listed = [v["fixed"] or "" for v in t.get("vulns") or []]
            if code.fix_version(t.get("installed", ""), listed) != t.get("fixed"):
                raise fail(409, "scan_again", "This fix is out of date. Scan again, then try.")
        going = select(Fix.id).where(Fix.finding_id == finding.id, Fix.status.in_(OPEN))
        if (await session.scalars(going)).first():
            raise fail(409, "fix_open", "A fix PR is already open for this finding.")
        row, conn = await repo_and_connection(
            session, finding.target.get("fix_repo") or finding.repo_id
        )
    platform = scanner.platform_for(state, conn)
    repo = scanner.platform_repo(row)
    files, diffs = {}, []
    try:
        for path in dict.fromkeys(e["path"] for e in finding.edits):
            edits = tuple(rules.Edit(**e) for e in finding.edits if e["path"] == path)
            old = await platform.read(repo, path)
            if old is None and not all(e.old == "" for e in edits):
                raise fail(409, "scan_again", f"{path} could not be read. Scan again, then try.")
            try:
                files[path] = rules.apply_edits(old or "", edits)
            except rules.EditFailed:
                raise fail(409, "scan_again",
                           f"{path} changed since the last scan. Scan again, then try.") from None  # fmt: skip
            diffs.append(diff_of(path, old, files[path]))
        can_write = await platform.can_write(repo)
    except PlatformError as exc:
        raise platform_failed(exc) from None
    finally:
        await platform.aclose()
    fix = Fix(id=new_id("fix"), finding_id=finding.id, repo_id=row.id, head=row.head,
              branch=branch_for(finding.check_id), title=f"Security fix: {finding.title}",
              body=body_for(finding), files=files, diff="".join(diffs), can_write=can_write,
              status="planned", created_by=actor_of(request))  # fmt: skip
    async with state.sessionmaker() as session:
        session.add(fix)
        await session.commit()
    return fix_out(fix)


@router.get("/fixes/{fix_id}")
async def one_fix(fix_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        return fix_out(await fix_or_404(session, fix_id))


async def fix_or_404(session, fix_id: str) -> Fix:
    fix = await session.get(Fix, fix_id)
    if fix is None:
        raise fail(404, "not_found", "This fix PR plan no longer exists.")
    return fix


@router.post("/fixes/{fix_id}/apply", dependencies=WRITE)
async def apply(fix_id: str, request: Request) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        fix = await fix_or_404(session, fix_id)
        if fix.status != "planned":
            raise fail(409, "not_planned", "This plan was already used. Plan the fix again.")
        if not fix.can_write:
            raise fail(403, "cannot_write",
                       "The connection's token cannot open pull requests in this repo.")  # fmt: skip
        finding = await session.get(Finding, fix.finding_id)
        if finding is None or finding.status != "open":
            raise fail(409, "not_open", "The finding is no longer open.")
        other = select(Fix.id).where(
            Fix.finding_id == finding.id, Fix.status.in_(OPEN), Fix.id != fix.id
        )
        if (await session.scalars(other)).first() is not None:
            raise fail(409, "fix_open", "A fix PR for this finding is already open.")
        row, conn = await repo_and_connection(session, fix.repo_id)
        fix.status = "opening"
        await session.commit()
        details = {"finding": finding.id, "check": finding.check_id, "branch": fix.branch,
                   "files": sorted(fix.files)}  # fmt: skip
        entry = AppAuditEntry(actor_of(request), "secops", "secops_fix_open", "repo",
                              row.full_name, details)  # fmt: skip
        try:
            record = await state.audit.begin_app(entry)
        except AuditUnavailable as exc:
            fix.status = "planned"
            await session.commit()
            raise fail(503, "audit_unavailable", no_audit_message(exc)) from None
        repo = replace(scanner.platform_repo(row), head=fix.head)  # the commit the plan read
        platform = None
        try:
            platform = scanner.platform_for(state, conn)
            pr = await platform.open_fix(repo, fix.branch, fix.title, fix.body, fix.files)
        except Exception as exc:  # any failure must leave the plan "failed", never "opening"
            fix.status = "failed"
            fix.error = (
                scanner.platform_message(exc)
                if isinstance(exc, PlatformError)
                else f"The pull request could not be opened. Check the platform for branch {fix.branch}."
            )
            await session.commit()
            await state.audit.finish(record, "failed", fix.error)
            if isinstance(exc, PlatformError):
                raise platform_failed(exc) from None
            raise
        finally:
            if platform is not None:
                await platform.aclose()
        fix.status, fix.number, fix.url = "open", pr.number, pr.url
        fix.opened_at, fix.opened_by = state.clock(), actor_of(request)
        finding.note = None
        await session.commit()
        await state.audit.finish(record, "succeeded")
        return fix_out(fix)
