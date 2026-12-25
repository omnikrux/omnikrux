"""Every route under /api/secops, except the fix PRs (`fixes.py`).

Viewers read everything. Operators start scans, set owners, accept findings and open fix PRs.
Admins add, change and remove connections and turn checks off or on.

GET    /connections                    the connections, no token, with their latest scan
POST   /connections                    add one {kind, name, base_url?, token, mode, chosen, excluded};
                                       its first scan starts at once
PATCH  /connections/{id}               change any of those fields (a new token replaces the old)
DELETE /connections/{id}               remove it with its repos, findings, fixes and scans
GET    /connections/{id}/repos         every repo its token listed, in scope or not (to tick Chosen)
POST   /scans {connection_id?, repo_id?}  scan one repo, one connection or all; the running one if going
GET    /scans/{id}                     a scan's progress
GET    /repos                          the repos in scope, with state and score (null: not checked)
GET    /pipelines, /pipelines/detail, /not-checked   run history and parts not checked (pipelines.py)
GET    /findings?status=&repo_id=&area=&severity=   worst first; status defaults to open
GET    /findings/{id}                  one finding with its edits, steps and latest fix PR
PATCH  /findings/{id} {owner_id, due}  set or clear the owner (a person's id) and the due date
POST   /findings/{id}/accept {reason, until}   accepted until that day (at most a year)
POST   /findings/{id}/reopen           ends an acceptance
GET    /checks                         every check, with where it is turned off
POST   /checks/off {check, repo_id?}   turn a check off for one repo, or for all
DELETE /checks/off/{id}                turn it back on (the next scan finds its hits again)

Every change writes its audit record first; no audit, no change (503)."""

import json
from datetime import date, timedelta
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr
from sqlalchemy import func, select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.audit.store import Action, AppAuditEntry, AuditUnavailable, actor_of, no_audit_message
from omnikrux.secops import reads, rules, scanner
from omnikrux.secops.detections.store import HIDDEN_FIELDS
from omnikrux.secops.models import (
    CheckOff,
    Connection,
    Detection,
    Finding,
    Fix,
    Gap,
    IdentityPlace,
    RegistryConn,
    Repo,
    Scan,
    new_id,
    utc,
)
from omnikrux.secops.rules.base import mask
from omnikrux.security.identity import can, identity_of, role_check
from omnikrux.stamp import check, guard, stamp
from omnikrux.team import resolve
from omnikrux.web_security import is_cross_origin

ACCEPT_DAYS = 365
GAPS_SHOWN = 30
LIST_LIMIT = 2000  # shortcut: findings lists stop here, paging when a company has more
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


async def refuse_cross_origin(request: Request) -> None:
    """Reads too: another site's page must not read the company's findings."""
    if is_cross_origin(request):
        raise fail(403, "cross_origin", "Cross-origin request refused")


ROLES = role_check(
    "secops",
    admin=frozenset({"/api/secops/connections", "/api/secops/connections/{connection_id}",
                     "/api/secops/checks/off", "/api/secops/checks/off/{off_id}",
                     "/api/secops/checks/off/plan", "/api/secops/checks/off/{off_id}/plan",
                     "/api/secops/detections/rules/{rule_id}/plan",
                     "/api/secops/registries", "/api/secops/registries/{registry_id}",
                     "/api/secops/settings/signing",
                     "/api/secops/siem/link", "/api/secops/siem/link/test",
                     "/api/secops/siem/link/found",
                     "/api/secops/siem/install/check", "/api/secops/siem/install/plan",
                     "/api/secops/siem/agents/plan", "/api/secops/siem/agents/nodes/plan",
                     "/api/secops/siem/sources/{source_id}/plan"}),
)  # fmt: skip
DEPENDS = [Depends(refuse_cross_origin), Depends(ROLES)]
router = APIRouter(prefix="/api/secops", dependencies=DEPENDS)


async def one_writer(request: Request):
    """Every change checks, then writes: one at a time, so two clicks never make two."""
    async with request.app.state.writing:
        yield


WRITE = [Depends(one_writer)]


async def audited(request: Request, action: Action, kind: str, name: str, details: dict, work):
    """Write "started", do `work`, finish the record; 503 and nothing done when it can't be
    written."""
    state = request.app.state
    entry = AppAuditEntry(actor_of(request), "secops", action, kind, name, details)
    try:
        record = await state.audit.begin_app(entry)
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None
    try:
        result = await work()
    except Exception:
        await state.audit.finish(record, "failed", "The change could not be saved.")
        raise
    await state.audit.finish(record, "succeeded")
    return result


def iso(moment) -> str | None:
    return (
        None if moment is None else (utc(moment) if hasattr(moment, "hour") else moment).isoformat()
    )


# --- connections ---------------------------------------------------------------------------

Name = Annotated[str, Field(min_length=1, max_length=300)]
Names = Annotated[list[Name], Field(max_length=5000)]


def checked_url(kind: str, base_url: str | None) -> str | None:
    """HTTPS, or plain HTTP to this machine only: the token goes in every request's header."""
    if not base_url:
        if kind == "azure":
            raise fail(422, "base_url_needed",
                       "Azure DevOps needs the organization address, like https://dev.azure.com/acme.")  # fmt: skip
        return None
    try:
        parts = urlsplit(base_url)
        host = parts.hostname
        parts.port  # noqa: B018 (raises ValueError for a port out of range)
    except ValueError:
        host = None
    plain = parts.scheme == "http" and host in LOOPBACK if host else False
    if (
        not host
        or (parts.scheme != "https" and not plain)
        or parts.username
        or parts.query
        or parts.fragment
    ):
        raise fail(422, "base_url_invalid",
                   "Give the address as https://host (plain http only for this machine).")  # fmt: skip
    return base_url.rstrip("/")


class ConnectionIn(BaseModel):
    kind: Literal["github", "gitlab", "azure"]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    base_url: Annotated[str, Field(max_length=300)] | None = None
    token: Annotated[SecretStr, Field(min_length=1, max_length=4000)]
    mode: Literal["all", "chosen"] = "all"
    chosen: Names = []
    excluded: Names = []


class ConnectionChange(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    base_url: Annotated[str, Field(max_length=300)] | None = None
    token: Annotated[SecretStr, Field(min_length=1, max_length=4000)] | None = None
    mode: Literal["all", "chosen"] | None = None
    chosen: Names | None = None
    excluded: Names | None = None
    version: str | None = None  # the lists this save started from (X150c)


def scope_stamp(rec) -> str:
    """Mode, chosen and excluded only: public names, nothing secret."""
    return stamp(rec.mode, sorted(rec.chosen or []), sorted(rec.excluded or []))


def scan_out(scan: Scan | None) -> dict | None:
    if scan is None:
        return None
    return {"id": scan.id, "connection_id": scan.connection_id, "repo_id": scan.repo_id,
            "state": scan.state, "started_at": iso(scan.started_at), "started_by": scan.started_by,
            "finished_at": iso(scan.finished_at), "resume_at": iso(scan.resume_at),
            "repos_total": scan.repos_total, "repos_done": scan.repos_done,
            "new_findings": scan.new_findings, "error": scan.error}  # fmt: skip


async def connection_out(session, conn: Connection) -> dict:
    latest = (await session.scalars(
        select(Scan).where(Scan.connection_id == conn.id).order_by(Scan.started_at.desc()).limit(1)
    )).first()  # fmt: skip
    return {"id": conn.id, "kind": conn.kind, "name": conn.name, "base_url": conn.base_url,
            "mode": conn.mode, "chosen": conn.chosen, "excluded": conn.excluded,
            "version": scope_stamp(conn),
            "created_at": iso(conn.created_at), "created_by": conn.created_by,
            "token_set": True, "scan": scan_out(latest)}  # fmt: skip


async def connection_or_404(session, connection_id: str) -> Connection:
    conn = await session.get(Connection, connection_id)
    if conn is None:
        raise fail(404, "not_found", "This connection no longer exists.")
    return conn


@router.get("/connections")
async def connections(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        rows = await session.scalars(select(Connection).order_by(Connection.created_at))
        return {"connections": [await connection_out(session, c) for c in rows]}


@router.post("/connections", status_code=201, dependencies=WRITE)
async def add_connection(body: ConnectionIn, request: Request) -> dict:
    state = request.app.state
    conn = Connection(
        id=new_id("conn"), kind=body.kind, name=body.name.strip(),
        base_url=checked_url(body.kind, body.base_url),
        token=state.box.encrypt(body.token.get_secret_value().strip().encode()),
        mode=body.mode, chosen=body.chosen, excluded=body.excluded, created_by=actor_of(request),
    )  # fmt: skip
    details = {"kind": conn.kind, "base_url": conn.base_url, "mode": conn.mode}

    async def work():
        async with state.sessionmaker() as session:
            session.add(conn)
            await session.commit()

    await audited(request, "secops_connection_add", "connection", conn.name, details, work)
    await scanner.start(state, conn.id, actor_of(request))
    async with state.sessionmaker() as session:
        return await connection_out(session, await session.get(Connection, conn.id))


@router.patch("/connections/{connection_id}", dependencies=WRITE)
async def change_connection(connection_id: str, body: ConnectionChange, request: Request) -> dict:
    state = request.app.state
    async with guard(f"connection:{connection_id}"), state.sessionmaker() as session:
        conn = await connection_or_404(session, connection_id)
        changed = body.model_dump(exclude_unset=True)
        if changed.keys() & {"mode", "chosen", "excluded"}:
            check(body.version, scope_stamp(conn))
        if "base_url" in changed:
            new_url = checked_url(conn.kind, body.base_url)
            if (
                new_url != conn.base_url and body.token is None
            ):  # else the token goes to the new host
                raise fail(422, "token_needed", "A new address needs the token again.")
            conn.base_url = new_url
        for field in ("name", "mode", "chosen", "excluded"):
            if changed.get(field) is not None:
                setattr(conn, field, changed[field].strip() if field == "name" else changed[field])
        if body.token is not None:
            conn.token = state.box.encrypt(body.token.get_secret_value().strip().encode())
        details = {"fields": sorted(changed.keys() - {"version"})}  # never the token itself

        async def work():
            await session.commit()

        await audited(request, "secops_connection_change", "connection", conn.name, details, work)
        return await connection_out(session, conn)


@router.delete("/connections/{connection_id}", status_code=204, dependencies=WRITE)
async def remove_connection(connection_id: str, request: Request) -> None:
    state = request.app.state
    async with state.sessionmaker() as session:
        conn = await connection_or_404(session, connection_id)
        going = await scanner.running_scan(session, connection_id)

        async def work():
            if going is not None and (task := state.scans.get(going.id)) is not None:
                task.cancel()
            await scanner.forget(session, connection_id)
            await session.delete(conn)
            await session.commit()

        await audited(request, "secops_connection_remove", "connection", conn.name,
                      {"kind": conn.kind}, work)  # fmt: skip


@router.get("/connections/{connection_id}/repos")
async def connection_repos(connection_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        conn = await connection_or_404(session, connection_id)
        rows = await session.scalars(
            select(Repo).where(Repo.connection_id == conn.id).order_by(Repo.full_name)
        )
        return {"repos": [await repo_out(session, r, conn) for r in rows]}


# --- scans and repos -----------------------------------------------------------------------


class ScanIn(BaseModel):
    connection_id: Annotated[str, Field(max_length=100)] | None = None
    repo_id: Annotated[str, Field(max_length=100)] | None = None  # one repo of that connection


async def has_clusters(state) -> bool:
    """Whether the hub knows a cluster. An unreachable hub counts as yes: the images scan then
    says so as not checked."""
    try:
        return bool(await state.hub.call("GET", "/internal/clusters"))
    except (HubUnreachable, HubAnswered):
        return True


async def something_to_scan(state) -> bool:
    """Whether Scan now has anything to read: what it accepts, and what turns the button on."""
    async with state.sessionmaker() as session:
        for model in (Connection, RegistryConn):
            if await session.scalar(select(model.id).limit(1)) is not None:
                return True
    return await has_clusters(state) or await has_cloud(state)


@router.get("/scans")
async def scans(request: Request) -> dict:
    """Whether there is something to scan, and the latest scan of clusters, images and clouds."""
    state = request.app.state
    async with state.sessionmaker() as session:
        live = await session.scalar(
            select(Scan)
            .where(Scan.connection_id == scanner.IMAGES)
            .order_by(Scan.started_at.desc())
            .limit(1)
        )
    return {"can_scan": await something_to_scan(state), "live": scan_out(live)}


@router.post("/scans", status_code=202)
async def scan(body: ScanIn, request: Request) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        if body.repo_id is not None:
            row = await session.get(Repo, body.repo_id)
            if row is None or body.connection_id not in (None, row.connection_id):
                raise fail(404, "not_found", "This repo is not in Security.")
            scan = await scanner.start(state, row.connection_id, actor_of(request), row.id)
            return {"scans": [scan_out(scan)]}
        if body.connection_id is not None:
            ids = [(await connection_or_404(session, body.connection_id)).id]
        else:
            ids = list(await session.scalars(select(Connection.id)))
    if body.connection_id is None:
        if not await something_to_scan(state):
            raise fail(
                409,
                "no_connection",
                "Connect GitHub, GitLab or Azure DevOps, add a registry, or join a cluster first.",
            )
        ids.append(scanner.IMAGES)  # the images of clusters and registries too
    started = [await scanner.start(state, i, actor_of(request)) for i in ids]
    return {"scans": [scan_out(s) for s in started]}


@router.get("/scans/{scan_id}")
async def scan_state(scan_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        found = await session.get(Scan, scan_id)
        if found is None:
            raise fail(404, "not_found", "This scan no longer exists.")
        return scan_out(found)


async def repo_out(session, row: Repo, conn: Connection) -> dict:
    # nothing read means no score and no counts: an empty repo is not a clean one
    checked = row.state in ("checked", "partly") and row.files_read > 0
    nothing = (
        ("nothing" if row.state == "checked" else "unreadable") if row.files_read == 0 else None
    )
    found = list(await session.scalars(select(Finding).where(Finding.repo_id == row.id)))
    open_by = {s: sum(f.status == "open" and f.severity == s for f in found)
               for s in scanner.SEVERITY_ORDER}  # fmt: skip
    return {"id": row.id, "connection_id": row.connection_id, "full_name": row.full_name,
            "url": row.url, "default_branch": row.default_branch, "public": row.public,
            "archived": row.archived, "listed": row.listed,
            "in_scope": scanner.in_scope(conn, row.full_name), "state": row.state,
            "note": row.note, "files_read": row.files_read, "checked_at": iso(row.checked_at),
            "score": scanner.score(found) if checked else None,
            "open": open_by if checked else None,
            "unread": None if checked else ("never" if row.state == "not_checked" else nothing or "unreadable")}  # fmt: skip


@router.get("/repos")
async def repos(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        conns = {c.id: c for c in await session.scalars(select(Connection))}
        rows = await session.scalars(select(Repo).where(Repo.listed).order_by(Repo.full_name))
        return {"repos": [await repo_out(session, r, conns[r.connection_id])
                          for r in rows if scanner.in_scope(conns[r.connection_id], r.full_name)]}  # fmt: skip


# --- findings ------------------------------------------------------------------------------


def masked_edits(edits: list | None) -> list:
    """Secrets next to a fixed line stay out of what a Viewer reads, as in the evidence."""
    return [{k: mask(v) if k in ("old", "new") and isinstance(v, str) else v for k, v in e.items()}
            for e in edits or []]  # fmt: skip


def fix_out(fix: Fix | None) -> dict | None:
    if fix is None:
        return None
    return {"id": fix.id, "finding_id": fix.finding_id, "status": fix.status,
            "branch": fix.branch, "title": fix.title, "diff": mask(fix.diff or ""),
            "can_write": fix.can_write, "number": fix.number, "url": fix.url,
            "error": fix.error, "created_at": iso(fix.created_at), "created_by": fix.created_by,
            "opened_at": iso(fix.opened_at), "opened_by": fix.opened_by}  # fmt: skip


def names_hidden(request: Request) -> bool:
    """Identity findings name people to Security operators and up; below that the API leaves the
    names and emails out, so the screen has nothing to hide."""
    return not can(identity_of(request), "secops", "operator")


NAME_KEYS = (
    "owner",
    "owner_id",
    "owner_by",
    "accepted_by",
    "created_by",
    "started_by",
    "opened_by",
    "by",
)


def strip_names(node):
    """Every name leaves an answer for a Viewer: the dict that had one says so instead."""
    if isinstance(node, list):
        for item in node:
            strip_names(item)
    elif isinstance(node, dict):
        if any(node.get(k) for k in NAME_KEYS):
            node["names_hidden"] = True
        for k, v in node.items():
            if k in NAME_KEYS:
                node[k] = None
            else:
                strip_names(v)
    return node


async def hide_names_for_viewers(request: Request, call_next):
    """One place for every answer of the app: below Operator no owner, accepter or starter leaves
    the server. A Viewer's screen shows "Hidden for Viewers" where `names_hidden` is set."""
    response = await call_next(request)
    if (
        not request.url.path.startswith("/api/secops/")
        or not 200 <= response.status_code < 300
        or "json" not in response.headers.get("content-type", "")
        or "content-disposition" in response.headers  # a file download stays byte for byte
        or not names_hidden(request)
    ):
        return response  # fmt: skip
    body = b"".join([chunk async for chunk in response.body_iterator])
    headers = {
        k: v
        for k, v in response.headers.items()
        if k.lower() not in ("content-length", "content-type")
    }
    return Response(json.dumps(strip_names(json.loads(body))), response.status_code, headers,
                    "application/json")  # fmt: skip


async def has_cloud(state) -> bool:
    """Whether the Cloud app reports an account. Not reachable counts as no."""
    try:
        got = await state.hub.call("GET", "/internal/relay/infra/identity")
    except (HubUnreachable, HubAnswered):
        return False
    return isinstance(got, dict) and bool(got.get("accounts"))


def finding_out(
    f: Finding,
    repo: Repo | None,
    fix: Fix | None = None,
    full: bool = False,
    hide: bool = False,
    reason: bool = False,
) -> dict:
    out = {"id": f.id, "check": f.check_id, "area": f.area, "system": f.system,
           "severity": f.severity, "title": f.title,
           "repo": None if repo is None else {"id": repo.id, "full_name": repo.full_name,
                                              "url": repo.url,
                                              "default_branch": repo.default_branch},
           "target": {"kind": f.target_kind, **{k: v for k, v in f.target.items() if k != "lh"}}, "place": f.place, "path": f.path, "line": f.line,
           "status": f.status, "owner": f.owner, "owner_id": f.owner_id, "owner_by": f.owner_by,
           "due": iso(f.due), "first_seen": iso(f.first_seen), "last_seen": iso(f.last_seen),
           "closed_at": iso(f.closed_at), "accept_reason": f.accept_reason,
           "accept_until": iso(f.accept_until), "accepted_by": f.accepted_by, "note": f.note,
           "fixable": bool(f.edits)}  # fmt: skip
    if reason:
        out["reason"] = f.why  # scrubbed below with the rest
    if full:
        out |= {"why": f.why, "evidence": f.evidence, "steps": f.steps, "edits": masked_edits(f.edits),
                "fix": fix_out(fix)}  # fmt: skip
    if hide and (f.area == "identity" or f.check_id in rules.identity.NAMING):
        for key in (
            "title",
            "place",
            "path",
            "note",
            "why",
            "reason",
            "steps",
            "evidence",
            "owner",
        ):
            if key in out:
                out[key] = out[key] and rules.identity.scrub(out[key])
        if "evidence" in out:
            out["evidence"] = rules.identity.hide_names(f.evidence)
        out["target"] = {k: (rules.identity.scrub(v) if isinstance(v, str) else v)
                         for k, v in out["target"].items()}  # fmt: skip
    return out


async def gap_list(session) -> list[dict]:
    """The X71 gap list: each part a scan could not read, once per source and right needed."""
    conns = {c.id: c for c in await session.scalars(select(Connection))}
    names = {i: c.name for i, c in conns.items()}
    names |= {r.id: r.name for r in await session.scalars(select(RegistryConn))}
    # a repo no longer in scope is never scanned again: its old gap is not a gap (as /not-checked)
    scoped = {r.id for r in await session.scalars(select(Repo).where(Repo.listed))
              if scanner.in_scope(conns[r.connection_id], r.full_name)}  # fmt: skip
    seen = {(names.get(g.connection_id, g.connection_id), f"{g.field}: {g.need}")
            for g in await session.scalars(select(Gap))
            if g.repo_id is None or g.repo_id in scoped}  # fmt: skip
    return [{"name": n, "why": w} for n, w in sorted(seen)][:GAPS_SHOWN]


@router.get("/findings")
async def findings(
    request: Request,
    status: Literal["open", "accepted", "fixed", "gone", "all"] = "open",
    repo_id: str | None = None,
    area: Literal[
        "cicd",
        "dockerfile",
        "platform",
        "identity",
        "runs",
        "images",
        "code",
        "clusters",
        "exposure",
        "siem",
        "detections",
    ]
    | None = None,
    severity: Literal["critical", "high", "medium", "low"] | None = None,
) -> dict:
    query = select(Finding)
    if status != "all":
        query = query.where(Finding.status == status)
    if repo_id is not None:
        query = query.where(Finding.repo_id == repo_id)
    if area is not None:
        query = query.where(Finding.area == area)
    if severity is not None:
        query = query.where(Finding.severity == severity)
    async with request.app.state.sessionmaker() as session:
        found = list(await session.scalars(query))
        repos_by = {r.id: r for r in await session.scalars(select(Repo))}
        partial = await gap_list(session)
    found.sort(key=lambda f: (scanner.SEVERITY_ORDER.get(f.severity, 9), f.due or date.max,
                              f.first_seen))  # fmt: skip
    hide = names_hidden(request)
    return {"findings": [finding_out(f, repos_by.get(f.repo_id), hide=hide) for f in found[:LIST_LIMIT]],
            "truncated": len(found) > LIST_LIMIT, "partial": partial}  # fmt: skip


async def finding_or_404(session, finding_id: str) -> Finding:
    found = await session.get(Finding, finding_id)
    if found is None:
        raise fail(404, "not_found", "This finding no longer exists.")
    return found


async def latest_fix(session, finding_id: str) -> Fix | None:
    query = select(Fix).where(Fix.finding_id == finding_id).order_by(Fix.created_at.desc())
    return (await session.scalars(query.limit(1))).first()


async def found_of(session, f: Finding, hide: bool, evidence: str) -> dict:
    """What was found, always in words: a detection's real event as named fields (the ones a
    Viewer may not read are marked as hidden, not dropped), else the check's own evidence."""
    d = (
        await session.get(Detection, f.target.get("detection_id"))
        if f.target.get("detection_id")
        else None
    )
    if d is not None:
        rows = [{"name": k, "value": None if hide and k in HIDDEN_FIELDS else str(v),
                 "masked": hide and k in HIDDEN_FIELDS or v == "[hidden]"}
                for k, v in d.fields.items()]  # fmt: skip
        if rows:
            return {"kind": "event", "fields": rows, "time": iso(d.time), "rule": d.rule_id}
    if evidence.strip():
        return {"kind": "text", "text": evidence}
    return {
        "kind": "none",
        "text": "This check keeps no more detail than the title and place above.",
    }


async def full_finding(session, f: Finding, hide: bool = False) -> dict:
    fix = await latest_fix(session, f.id)
    out = finding_out(f, await session.get(Repo, f.repo_id), fix, True, hide)
    return out | {"found": await found_of(session, f, hide, out["evidence"])}


@router.get("/identity")
async def identity(request: Request) -> dict:
    """Identity findings by topic. Viewers get counts and topics, with names and emails left out
    here, not hidden by the screen."""
    hide = names_hidden(request)
    async with request.app.state.sessionmaker() as session:
        see = rules.identity.scrub if hide else str  # a provider's reason may name a person
        places = [{"kind": p.kind, "id": p.id, "name": p.name, "read": p.read,
                   "read_at": iso(p.read_at), "reason": p.reason and see(p.reason),
                   "not_checked": [n | {"reason": see(n.get("reason", ""))} for n in p.not_checked]}
                  for p in await session.scalars(select(IdentityPlace).order_by(IdentityPlace.name))]  # fmt: skip
        conns = {c.id: c for c in await session.scalars(select(Connection))}
        gaps = list(await session.scalars(select(Gap).where(Gap.org.is_not(None))))
        for c in sorted(conns.values(), key=lambda c: c.name):
            mine = [{"check": g.field, "reason": g.need} for g in gaps if g.connection_id == c.id]
            places.append({"kind": "azure_devops" if c.kind == "azure" else c.kind, "id": c.id, "name": c.name,
                           "read": not any(g.org == reads.ALL_ORGS and g.connection_id == c.id for g in gaps),
                           "read_at": None, "reason": None, "not_checked": mine})  # fmt: skip
        found = list(await session.scalars(select(Finding).where(
            Finding.area == "identity", Finding.status == "open")))  # fmt: skip
        found.sort(key=lambda f: (scanner.SEVERITY_ORDER.get(f.severity, 9), f.first_seen))
        topics = dict.fromkeys(rules.identity.TOPICS, 0)
        # which places could not judge a topic: a count of 0 there means "not checked", not none
        unchecked = {t: [] for t in topics}
        for p in places:
            need = {str(n.get("check")) for n in p["not_checked"]}
            held = (rules.identity.held_by(p["not_checked"]) if p["id"] not in conns
                    else reads.unread(reads.ORG_FIELDS, need))  # fmt: skip
            for t, checks in rules.identity.TOPICS.items():
                if not p["read"] or held & set(checks):
                    unchecked[t].append(p["id"])
        out = []
        for f in found:
            topic = rules.identity.TOPIC_OF.get(f.check_id)
            if topic is None:
                continue
            topics[topic] += rules.identity.count_items(f.evidence)
            place_id = (
                f.repo_id.split(":")[1] if f.repo_id.startswith(reads.ORG_PREFIX) else f.repo_id
            )
            out.append(
                finding_out(f, None, None, True, hide) | {"topic": topic, "place_id": place_id}
            )
    return {"places": places, "topics": topics, "unchecked": unchecked,
            "findings": out[:LIST_LIMIT], "names_hidden": hide}  # fmt: skip


@router.get("/findings/{finding_id}")
async def finding(finding_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        found = await finding_or_404(session, finding_id)
        return await full_finding(session, found, names_hidden(request))


class OwnerIn(BaseModel):
    """What is sent is what changes: no `owner_id` leaves the owner, `null` clears it."""

    owner_id: Annotated[str, Field(max_length=64)] | None = None
    due: date | None = None


@router.patch("/findings/{finding_id}", dependencies=WRITE)
async def set_owner(finding_id: str, body: OwnerIn, request: Request) -> dict:
    state, sent = request.app.state, body.model_fields_set
    async with state.sessionmaker() as session:
        f = await finding_or_404(session, finding_id)
        if "owner_id" in sent:
            owner_id, owner = await resolve(state.hub, body.owner_id)
        else:
            owner_id, owner = f.owner_id, f.owner
        if "due" in sent and body.due and body.due != f.due and body.due < state.clock().date():
            raise fail(422, "due_past", "The due date is in the past.")

        async def work():
            if "owner_id" in sent:
                f.owner_id, f.owner = owner_id, owner
                f.owner_by = identity_of(request).person if owner_id else None
            if "due" in sent:
                f.due = body.due
            await session.commit()

        await audited(request, "secops_owner_set", "finding", f.title,
                      {"finding": f.id, "was": f.owner, "owner": owner, "due": iso(body.due if "due" in sent else f.due)}, work)  # fmt: skip
        return await full_finding(session, f)


class AcceptIn(BaseModel):
    reason: Annotated[str, Field(min_length=1, max_length=2000)]
    until: date


@router.post("/findings/{finding_id}/accept", dependencies=WRITE)
async def accept(finding_id: str, body: AcceptIn, request: Request) -> dict:
    state = request.app.state
    today = state.clock().date()
    if not today < body.until <= today + timedelta(days=ACCEPT_DAYS):
        raise fail(422, "until_invalid", "Pick an end date after today and at most a year away.")
    if not body.reason.strip():
        raise fail(422, "reason_needed", "Say why this is accepted.")
    async with state.sessionmaker() as session:
        f = await finding_or_404(session, finding_id)
        if f.status != "open":
            raise fail(409, "not_open", "Only an open finding can be accepted.")
        f.status, f.accept_reason, f.accept_until = "accepted", body.reason.strip(), body.until
        f.accepted_by = actor_of(request)
        details = {"finding": f.id, "check": f.check_id, "until": body.until.isoformat(),
                   "reason": f.accept_reason}  # fmt: skip

        async def work():
            await session.commit()

        await audited(request, "secops_accept", "finding", f.title, details, work)
        return await full_finding(session, f)


@router.post("/findings/{finding_id}/reopen", dependencies=WRITE)
async def reopen(finding_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        f = await finding_or_404(session, finding_id)
        if f.status != "accepted":
            raise fail(409, "not_accepted", "This finding is not accepted.")
        f.status, f.accept_until, f.note = "open", None, "The acceptance was ended."

        async def work():
            await session.commit()

        await audited(request, "secops_accept_end", "finding", f.title, {"finding": f.id}, work)
        return await full_finding(session, f)


# --- checks --------------------------------------------------------------------------------


@router.get("/checks")
async def checks(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        offs = list(await session.scalars(select(CheckOff)))
    return {"checks": [{"id": c.id, "area": c.area, "system": c.system, "title": c.title,
                        "severity": c.severity,
                        "off": [{"id": o.id, "repo_id": o.repo_id, "by": o.created_by,
                                 "at": iso(o.created_at)} for o in offs if o.check_id == c.id]}
                       for c in rules.CHECKS.values()]}  # fmt: skip


class OffIn(BaseModel):
    check: Annotated[str, Field(min_length=1, max_length=200)]
    repo_id: Annotated[str, Field(max_length=100)] | None = None


@router.post("/checks/off", status_code=201, dependencies=WRITE)
async def turn_off(body: OffIn, request: Request) -> dict:
    if body.check not in rules.CHECKS:
        raise fail(404, "not_found", "There is no such check.")
    state = request.app.state
    async with state.sessionmaker() as session:
        repo = None
        if body.repo_id is not None and (repo := await session.get(Repo, body.repo_id)) is None:
            raise fail(404, "not_found", "This repo is not known.")
        same = select(func.count()).select_from(CheckOff).where(CheckOff.check_id == body.check)
        same = same.where(
            CheckOff.repo_id.is_(None) if repo is None else CheckOff.repo_id == repo.id
        )
        if await session.scalar(same):
            raise fail(409, "already_off", "This check is already off there.")
        off = CheckOff(id=new_id("off"), check_id=body.check, repo_id=body.repo_id,
                       created_by=actor_of(request))  # fmt: skip
        session.add(off)
        live = select(Finding).where(
            Finding.check_id == body.check, Finding.status.in_(scanner.LIVE)
        )
        if repo is not None:
            live = live.where(Finding.repo_id == repo.id)
        for f in await session.scalars(live):
            f.status, f.closed_at, f.note = "gone", state.clock(), "The check was turned off."
        name = body.check if repo is None else f"{body.check} in {repo.full_name}"

        async def work():
            await session.commit()

        await audited(request, "secops_check_off", "check", name,
                      {"check": body.check, "repo": repo and repo.full_name}, work)  # fmt: skip
        return {"id": off.id, "check": off.check_id, "repo_id": off.repo_id}


@router.delete("/checks/off/{off_id}", status_code=204, dependencies=WRITE)
async def turn_on(off_id: str, request: Request) -> None:
    async with request.app.state.sessionmaker() as session:
        off = await session.get(CheckOff, off_id)
        if off is None:
            raise fail(404, "not_found", "This check is not off.")
        repo = off.repo_id and await session.get(Repo, off.repo_id)

        async def work():
            await session.delete(off)
            await session.commit()

        await audited(request, "secops_check_on", "check", off.check_id,
                      {"check": off.check_id, "repo": repo.full_name if repo else None}, work)  # fmt: skip


__all__ = ["fail", "router"]
