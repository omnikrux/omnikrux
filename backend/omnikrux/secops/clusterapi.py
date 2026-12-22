"""Clusters (S4d). Viewers read; editors turn a Kyverno policy on. Findings and fix PRs use the
shared /findings and /findings/{id}/fixes routes (area "clusters"); Not checked lists the parts
a scan could not read.

GET  /clusters                  each cluster's summary (tools, CIS per section, read time, why a
                                part was not read), the sources line, counts per topic
GET  /clusters/kyverno          the suggested policies: state per place, what would fail and the
                                defaults of the Turn on dialog
POST /clusters/kyverno/turn-on  open a PR that adds one policy file (the audit record first)"""

import re
import secrets
from collections import Counter
from typing import Annotated, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from omnikrux.audit.store import actor_of
from omnikrux.secops import clusters, scanner
from omnikrux.secops.fixes import platform_failed, repo_and_connection
from omnikrux.secops.models import (
    ClusterSummary,
    Finding,
    KyvernoPr,
    KyvernoResult,
    Repo,
    RepoObject,
    new_id,
)
from omnikrux.secops.platforms import PlatformError
from omnikrux.secops.router import DEPENDS, WRITE, audited, fail, iso

router = APIRouter(prefix="/api/secops", dependencies=DEPENDS)
FOLDER = re.compile(r"[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
NEEDS_17 = "It needs Kyverno 1.17 or later in the cluster that uses it."
PLACES = ("repo:", clusters.LIVE)


def _live(f: Finding) -> bool:
    return f.repo_id.startswith(clusters.LIVE)


def topic(f: Finding) -> str:
    return f.check_id.split(".")[1] if f.check_id.count(".") > 1 else "other"


@router.get("/clusters")
async def clusters_out(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        rows = list(await session.scalars(select(ClusterSummary).order_by(ClusterSummary.name)))
        open_ = [
            f
            for f in await session.scalars(
                select(Finding).where(Finding.area == "clusters", Finding.status == "open")
            )
        ]
        repos = len(set(await session.scalars(select(RepoObject.repo_id))))
    topics = Counter(topic(f) for f in open_)
    per = {r.cluster_id: Counter(topic(f) for f in open_ if f.repo_id == clusters.LIVE + r.cluster_id)
           for r in rows}  # fmt: skip
    out = [
        {
            "id": r.cluster_id, "name": r.name, "environment": r.environment,
            "read_at": iso(r.read_at), "installed": r.installed, "error": r.error,
            "cis": {
                "state": "read" if r.cis else "off" if r.installed else "not_read",
                "sections": [{"section": s, **c} for s, c in sorted(r.cis.items())],
            },
            "policies": r.policies, "notes": r.notes, "topics": dict(per[r.cluster_id]),
        }
        for r in rows
    ]  # fmt: skip
    bad = sum(1 for r in rows if r.error or not r.read_at)
    return {
        "partial": [{"name": r.name, "why": r.error} for r in rows if r.error],
        "clusters": out,
        "no_cluster": None if rows else "No cluster connected",
        "sources": {"clusters": len(rows), "repos": repos,
                    "line": f"Read {len(rows) - bad} of {len(rows)} cluster{'' if len(rows) == 1 else 's'} and "
                            f"{repos} repo{'' if repos == 1 else 's'} with Kubernetes files."},
        "topics": dict(topics),
    }  # fmt: skip


async def defaults(session, policy: str | None = None) -> dict:
    """What the Turn on dialog starts with: the repo holding Argo CD or Flux files (else the
    first one), where Kyverno policies already live (else kyverno/), the kind the clusters take
    and the mode (Enforce when nothing would fail anywhere)."""
    repos = {r.id: r for r in await session.scalars(select(Repo).where(Repo.listed))}
    objs = [o for o in await session.scalars(select(RepoObject)) if o.repo_id in repos]
    held = Counter(o.repo_id for o in objs if o.kind in clusters.GITOPS_KINDS)
    first = sorted(repos.values(), key=lambda r: r.full_name)
    repo = held.most_common(1)[0][0] if held else (first[0].id if first else None)
    mine = next((o for o in objs if o.repo_id == repo and o.kind in clusters.POLICY_KINDS), None)
    folder = mine.path.rpartition("/")[0] if mine and "/" in mine.path else "kyverno"
    seen = [r.installed for r in await session.scalars(select(ClusterSummary))]
    if any(i.get("kyverno_validating_policy") for i in seen):
        kind, note = "ValidatingPolicy", ""
    elif any(i.get("kyverno") for i in seen):
        kind, note = "ClusterPolicy", ""
    else:
        kind, note = "ValidatingPolicy", NEEDS_17
    asked = select(KyvernoResult.would_fail)
    if policy:
        asked = asked.where(KyvernoResult.policy == policy)
    failing = (await session.scalars(asked)).all()
    return {"repo_id": repo, "folder": folder or "kyverno", "kind": kind, "note": note,
            "mode": "Enforce" if failing and not any(failing) else "Audit",  # never run: Audit
            "repos": [{"id": r.id, "full_name": r.full_name} for r in first]}  # fmt: skip


@router.get("/clusters/kyverno")
async def kyverno_out(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        repos = {r.id: r for r in await session.scalars(select(Repo))}
        names = {c.cluster_id: c.name for c in await session.scalars(select(ClusterSummary))}
        summaries = list(await session.scalars(select(ClusterSummary)))
        results = list(await session.scalars(select(KyvernoResult)))
        objs = [o for o in await session.scalars(select(RepoObject))
                if o.kind in clusters.POLICY_KINDS and o.repo_id in repos]  # fmt: skip
        prs = list(await session.scalars(select(KyvernoPr).order_by(KyvernoPr.created_at.desc())))
        dialog = await defaults(session)
    out = []
    for name, info in clusters.policy_names().items():
        on = [{"place": "cluster", "label": s.name, "mode": p["mode"], "kind": p["kind"]}
              for s in summaries for p in s.policies if p["name"] == name]  # fmt: skip
        on += [{"place": "repo", "label": repos[o.repo_id].full_name, "mode": o.mode, "path": o.path,
                "kind": o.kind} for o in objs if o.name == name]  # fmt: skip
        pr = next((p for p in prs if p.policy == name and p.status in ("open", "merged")), None)
        state = ("on" if any(x["mode"] == "Enforce" for x in on) else "audit" if on
                 else "pr_" + pr.status if pr else "off")  # fmt: skip
        places = []
        for r in results:
            if r.policy != name:
                continue
            cid = r.place.removeprefix(clusters.LIVE) if r.place.startswith(clusters.LIVE) else None
            repo = repos.get(r.place.removeprefix("repo:")) if cid is None else None
            places.append({"kind": "cluster" if cid else "repo", "id": cid or r.place[5:],
                           "label": names.get(cid, cid) if cid else repo.full_name if repo else "",
                           "would_fail": r.would_fail, "failing": r.resources,
                           "checked_at": iso(r.checked_at)})  # fmt: skip
        out.append({"name": name, **info, "state": state, "where": on,
                    "would_fail": sum(p["would_fail"] for p in places), "places": places,
                    "pr": None if pr is None else {"number": pr.number, "url": pr.url,
                                                   "status": pr.status, "repo_id": pr.repo_id}})  # fmt: skip
    return {"policies": out, "defaults": dialog}


class TurnOnIn(BaseModel):
    policy: Annotated[str, Field(min_length=1, max_length=100)]
    repo_id: str | None = None
    folder: Annotated[str, Field(max_length=200)] | None = None
    mode: Literal["Enforce", "Audit"] | None = None
    kind: Literal["ValidatingPolicy", "ClusterPolicy"] | None = None


@router.post("/clusters/kyverno/turn-on", status_code=201, dependencies=WRITE)
async def turn_on(body: TurnOnIn, request: Request) -> dict:
    state = request.app.state
    if body.policy not in clusters.policy_names():
        raise fail(404, "not_found", "OmniKrux has no suggested policy of that name.")
    async with state.sessionmaker() as session:
        dialog = await defaults(session, body.policy)
        repo_id = body.repo_id or dialog["repo_id"]
        if repo_id is None:
            raise fail(409, "no_repo", "Connect a repo first: the policy is added to one by a PR.")
        row, conn = await repo_and_connection(session, repo_id)
        if not scanner.in_scope(conn, row.full_name):
            raise fail(404, "not_found", "This repo is no longer scanned.")
        folder = (body.folder if body.folder is not None else dialog["folder"]).strip().strip("/")
        if not FOLDER.fullmatch(folder) or {".", ".."} & set(folder.split("/")):
            raise fail(422, "folder_invalid", "Use a folder like kyverno or policies/kyverno.")
        mode, kind = body.mode or dialog["mode"], body.kind or dialog["kind"]
        there = await session.scalars(
            select(RepoObject.path).where(
                RepoObject.repo_id == row.id,
                RepoObject.name == body.policy,
                RepoObject.kind.in_(clusters.POLICY_KINDS),
            )
        )
        if there.first() is not None:
            raise fail(409, "already_there", "This repo already has a policy of that name.")
        going = select(KyvernoPr.id).where(
            KyvernoPr.policy == body.policy, KyvernoPr.repo_id == row.id, KyvernoPr.status == "open"
        )
        if (await session.scalars(going)).first() is not None:
            raise fail(409, "pr_open", "A pull request for this policy is already open.")
    path = f"{folder}/{body.policy}.yaml"
    platform = scanner.platform_for(state, conn)
    repo = scanner.platform_repo(row)
    try:
        if await platform.read(repo, path) is not None:
            raise fail(409, "already_there", f"{path} already exists in the repo.")
        if not await platform.can_write(repo):
            raise fail(403, "cannot_write",
                       "The connection's token cannot open pull requests in this repo.")  # fmt: skip
        branch = f"omnikrux/kyverno-{body.policy}-{secrets.token_hex(3)}"
        title = f"Security: turn on the Kyverno policy {body.policy}"
        info = clusters.policy_names()[body.policy]
        text = (f"**What:** adds the {kind} `{body.policy}` in {mode} mode.\n\n"
                f"**Why:** {info['why']}\n\n" + (NEEDS_17 + "\n\n" if kind == "ValidatingPolicy" and dialog["note"] else "")
                + "Security never installs Kyverno: this only adds the file.\n\nOpened from OmniKrux Security.")  # fmt: skip
        details = {
            "policy": body.policy,
            "kind": kind,
            "mode": mode,
            "branch": branch,
            "path": path,
        }

        async def work():
            return await platform.open_fix(repo, branch, title, text,
                                           {path: clusters.policy_text(body.policy, kind, mode)})  # fmt: skip

        pr = await audited(request, "secops_kyverno_turn_on", "repo", row.full_name, details, work)
    except PlatformError as exc:
        raise platform_failed(exc) from None
    finally:
        await platform.aclose()
    async with state.sessionmaker() as session:
        session.add(KyvernoPr(id=new_id("kpr"), policy=body.policy, repo_id=row.id, path=path,
                              kind=kind, mode=mode, number=pr.number, url=pr.url, status="open",
                              created_by=actor_of(request)))  # fmt: skip
        await session.commit()
    return {"policy": body.policy, "repo_id": row.id, "path": path, "kind": kind, "mode": mode,
            "pr": {"number": pr.number, "url": pr.url}}  # fmt: skip
