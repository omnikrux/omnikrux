"""The Clusters area (S4d): reads each connected cluster through the hub (objects, certificates,
access), runs S4c's checks on those and on the Kubernetes files of every repo, matches a live
object managed by Argo CD or Flux to its repo file so one problem is listed once, and dry runs
the suggested Kyverno policies against both. Nothing here needs a cluster: the repo part
works alone, and what a missing cluster would have said is "not checked", never a pass.

Live findings belong to the pseudo repo `cluster:<id>`; repo findings to their real repo. The
read never stores a Secret value, an env value or a last-applied annotation: the posture read
masks them before they get here, and findings keep only checks' own short evidence."""

from __future__ import annotations

import logging
import re
import shutil
import uuid
from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import delete, select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.secops import clusterfacts as cf
from omnikrux.secops import code, exposure
from omnikrux.secops.clusterfacts import WORKLOADS, Obj
from omnikrux.secops.models import (
    ClusterSummary,
    Connection,
    ExposureObj,
    Finding,
    Gap,
    KyvernoPr,
    KyvernoResult,
    Repo,
    RepoObject,
    new_id,
)
from omnikrux.secops.platforms import PlatformError
from omnikrux.secops.rules import clusters as rc
from omnikrux.secops.rules.base import Hit
from omnikrux.secops.tools import ToolError, kyverno

log = logging.getLogger(__name__)

LIVE = "cluster:"  # the pseudo repo id of a cluster's findings
GAP = "posture:"  # the connection id of a cluster's gaps (images keep "cluster:")
AREAS = frozenset({"clusters"})
PAGES = 200  # posture pages read from one cluster
SHOWN = 50  # failing resources kept per policy and place
CAP = 1500  # live workloads given to Kyverno (the CLI takes at most 2000 files)
SYSTEM = ("kube-system", "kube-public", "kube-node-lease")
POLICY_KINDS = ("ClusterPolicy", "Policy", "ValidatingPolicy")
GITOPS_KINDS = ("Application", "ApplicationSet", "AppProject", "Kustomization", "HelmRelease")
FAILED = "Kyverno policies were not checked: "


# ---------------------------------------------------------------- the suggested policies


@cache
def policy_names() -> dict[str, dict]:
    """The suggested policies by name: title and why, read from the files OmniKrux ships."""
    out = {}
    for f in sorted(kyverno.POLICIES.glob("*.yaml")):
        meta = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("metadata") or {}
        note = meta.get("annotations") or {}
        out[str(meta.get("name") or f.stem)] = {
            "file": f.name,
            "title": str(note.get("policies.kyverno.io/title", "")).replace(
                " in ValidatingPolicy", ""
            ),
            "why": " ".join(str(note.get("policies.kyverno.io/description", "")).split()),
            "severity": str(note.get("policies.kyverno.io/severity", "")),
        }
    return out


def policy_text(name: str, kind: str, mode: str) -> str:
    """The policy file for `kind`, switched to `mode` (the files ship in Audit)."""
    folder = kyverno.POLICIES if kind == "ValidatingPolicy" else kyverno.LEGACY_POLICIES
    text = (folder / policy_names()[name]["file"]).read_text(encoding="utf-8")
    if mode == "Enforce":
        text = re.sub(r"(validationActions:\s*(?:\[\s*|\n\s*-\s*))Audit", r"\1Deny", text)
        text = re.sub(r"(validationFailureAction:\s*)Audit", r"\1Enforce", text)
    return text


def policy_mode(o: Obj) -> str:
    """Enforce or Audit, for a Kyverno policy object (either kind)."""
    s = o.spec
    if o.kind == "ValidatingPolicy":
        return (
            "Enforce" if "Deny" in [str(a) for a in s.get("validationActions") or []] else "Audit"
        )
    found = [str(s.get("validationFailureAction") or "")]
    found += [
        str(((r or {}).get("validate") or {}).get("failureAction") or "")
        for r in s.get("rules") or []
    ]
    return "Enforce" if any(x.lower() == "enforce" for x in found) else "Audit"


async def _dry_run(state: Any, files: dict[str, str]) -> tuple[list | None, str | None]:
    """Run the suggested policies over `files` (a place's workloads), before any session is open
    (the CLI is slow and a session holds the one database writer). (results, None) when it ran,
    else (None, why not)."""
    if not files:
        return [], None
    folder = Path(state.data_dir) / "tmp" / uuid.uuid4().hex
    try:
        code._write(folder, files)
        got = await state.tools.dry_run(kyverno.POLICIES, folder)
    except ToolError as exc:
        return None, FAILED + exc.message
    except OSError:
        return None, FAILED + "the workload files could not be copied for the check."
    finally:
        shutil.rmtree(folder, ignore_errors=True)  # whatever happened, nothing stays
    return got, None


async def _store(state: Any, session, place: str, got: list | None, files: dict) -> None:
    """Keep what each policy would do. Not run (got None): the old results stay. No files: the
    old results go."""
    if got is None:
        return
    await session.execute(delete(KyvernoResult).where(KyvernoResult.place == place))
    if not files:
        return
    failing: dict[str, dict[tuple, dict]] = defaultdict(dict)
    for r in got:
        if r.result == "fail":
            failing[r.policy].setdefault(
                (r.resource_kind, r.namespace, r.name),
                {"kind": r.resource_kind, "namespace": r.namespace, "name": r.name,
                 "message": r.message[:300], "file": r.file if place.startswith("repo:") else None,
                 "line": r.line},
            )  # fmt: skip
    now = state.clock()
    for name in policy_names():
        bad = list(failing.get(name, {}).values())
        session.add(KyvernoResult(id=new_id("kyr"), policy=name, place=place, would_fail=len(bad),
                                  resources=bad[:SHOWN], checked_at=now))  # fmt: skip


# ---------------------------------------------------------------- the repo part


def _tag(h: Hit) -> Hit:
    """Name the object in the finding's place and evidence: two objects hit by one check in one
    file are two findings, and the store keeps them apart by evidence."""
    t = h.target or {}
    place = h.place or "/".join(x for x in (t.get("namespace"), t.get("kind"), t.get("name")) if x)
    ev = h.evidence if place in h.evidence else f"{place}: {h.evidence}".rstrip(": ")
    return replace(h, place=place, evidence=ev)


async def scan_repo(state: Any, row: Repo, files: dict[str, str], paths, scan_id: str, *,
                    complete: bool) -> int:  # fmt: skip
    """Cluster checks on the Kubernetes files a repo scan read; the new critical findings."""
    from omnikrux.secops import scanner  # the scanner imports this module

    k8s: dict[str, str] = {}
    objs: dict[str, list[Obj]] = {}
    skipped = 0
    unread: set[str] = set()  # not checked this time: its findings stay as they were
    for path, text in sorted(files.items()):
        if not path.endswith((".yaml", ".yml")):
            continue
        if cf.not_rendered(path, text) and "kyverno.io" not in text:
            skipped += 1
            unread.add(path)
            continue
        found = cf.from_yaml(row.id, path, text)
        if found:
            k8s[path], objs[path] = text, found
        else:
            unread.add(path)
    hits = [_tag(h) for h in rc.check_repo(row.id, k8s, state.clock())]
    workloads = {p: t for p, t in k8s.items() if any(o.kind in WORKLOADS for o in objs[p])}
    got, problem = await _dry_run(state, workloads)
    async with state.sessionmaker() as session:
        critical = await scanner.keep(state, session, scan_id, row.id, hits, k8s, frozenset(paths),
                                      complete=complete, areas=AREAS,
                                      hold=lambda f: f.path in unread)  # fmt: skip
        await session.execute(delete(RepoObject).where(RepoObject.repo_id == row.id))
        for path, found in objs.items():
            for o in found:
                session.add(RepoObject(id=new_id("obj"), repo_id=row.id, path=path, kind=o.kind,
                                       namespace=o.namespace, name=o.name,
                                       mode=policy_mode(o) if o.kind in POLICY_KINDS else ""))  # fmt: skip
        await _store(state, session, f"repo:{row.id}", got, workloads)
        if complete:  # what entry points are made of: replaced only after a complete read
            await exposure.keep_place(session, f"repo:{row.id}", exposure.rows_of(
                f"repo:{row.id}", [o for found in objs.values() for o in found]))  # fmt: skip
        await session.execute(delete(Gap).where(Gap.repo_id == row.id,
                                                Gap.field.in_(("not rendered", "kyverno"))))  # fmt: skip
        if skipped:
            # shortcut: Helm and Kustomize not rendered, render with helm template and kustomize build when a user asks
            session.add(Gap(id=new_id("gap"), connection_id=row.connection_id, repo_id=row.id,
                            field="not rendered",
                            need=f"{skipped} Helm template or Kustomize file{'' if skipped == 1 else 's'} "
                            "not checked: not rendered."))  # fmt: skip
        if problem:
            session.add(Gap(id=new_id("gap"), connection_id=row.connection_id, repo_id=row.id,
                            field="kyverno", need=problem))  # fmt: skip
        await session.commit()
    return critical


async def forget_repos(session, repo_ids) -> None:
    """A removed connection's repos take their objects, dry runs and Turn on PRs with them."""
    ids = list(await session.scalars(repo_ids))
    await session.execute(delete(RepoObject).where(RepoObject.repo_id.in_(ids)))
    await session.execute(
        delete(ExposureObj).where(ExposureObj.place.in_([f"repo:{i}" for i in ids]))
    )
    await session.execute(delete(KyvernoPr).where(KyvernoPr.repo_id.in_(ids)))
    await session.execute(
        delete(KyvernoResult).where(KyvernoResult.place.in_([f"repo:{i}" for i in ids]))
    )


# ---------------------------------------------------------------- the live part


@dataclass
class Read:
    """What one scan got of one cluster."""

    cluster: rc.ClusterRead
    ok: bool = True  # the objects were all read: a finding not hit again may close
    error: str | None = None
    notes: list[str] = field(default_factory=list)


async def _ask(state: Any, path: str) -> dict:
    try:
        got = await state.hub.call("GET", f"/internal/relay/kubernetes/{path}")
    except (HubUnreachable, HubAnswered):
        return {"error": "The Kubernetes app is not reachable."}
    return (
        got
        if isinstance(got, dict)
        else {"error": "The Kubernetes app gave an answer this can't read."}
    )


async def read_cluster(state: Any, cid: str, name: str, env: str) -> Read:
    objects: list[Obj] = []
    installed: dict = {}
    skipped: list[str] = []
    error, partial = None, False
    for page in range(PAGES):
        got = await _ask(state, f"posture/{cid}/{page}")
        if "error" in got:
            error = str(got["error"])
            break
        if page == 0:
            installed = {k: bool(v) for k, v in (got.get("installed") or {}).items()}
            skipped = [str(s.get("kind")) for s in got.get("skipped") or [] if isinstance(s, dict)]
        objects += cf.from_posture(got, cid)
        partial = partial or bool(got.get("truncated"))
        if not got.get("more"):
            break
    else:
        partial = True
    security = access = None
    if error is None:
        security, access = await _ask(state, f"security/{cid}"), await _ask(state, f"access/{cid}")
    c = rc.ClusterRead(cid, env, installed, objects, skipped, security, access)
    notes = [f"{name}: {x}" for x in rc.not_checked(c)] if error is None else []
    if error is not None:
        notes.append(f"{name}: not read. {error}")
    elif partial:
        notes.append(
            f"{name}: only part of the cluster's objects could be read, so not all were checked."
        )
    if error is None and installed and not installed.get("argocd") and not installed.get("flux"):
        notes.append(
            f"{name}: Argo CD and Flux are not installed, so GitOps checks of the cluster did not run."
        )
    return Read(c, ok=error is None and not partial, error=error, notes=notes)


def _norm_url(url: str) -> str:
    u = re.sub(r"^[a-z+]+://", "", str(url or "").strip().lower())
    u = re.sub(r"^[^@/]+@", "", u)  # git@host:org/repo and ssh://git@host/org/repo
    u = re.sub(r"^([^/:]+):(?!\d+/)", r"\1/", u)  # the scp form, not a port
    return re.sub(r"(\.git)?/*$", "", u)


def _source_of(o: Obj, apps: dict, kusts: dict, gits: dict) -> tuple[str, str] | None:
    """(repo url, path) of what manages `o` through Argo CD or Flux; None when not known.
    shortcut: Helm releases are not matched (their files are not rendered), add when they are."""
    inst = (
        o.labels.get("argocd.argoproj.io/instance")
        or str(o.annotations.get("argocd.argoproj.io/tracking-id", "")).partition(":")[0]
    )
    app = apps.get(inst) if inst else None
    if app is not None:
        s = app.spec.get("source") or (app.spec.get("sources") or [{}])[0] or {}
        if s.get("repoURL"):
            return str(s["repoURL"]), str(s.get("path") or "")
    kname = o.labels.get("kustomize.toolkit.fluxcd.io/name")
    if kname:
        k = kusts.get((o.labels.get("kustomize.toolkit.fluxcd.io/namespace", ""), kname))
        ref = (k.spec.get("sourceRef") or {}) if k else {}
        g = gits.get(
            (str(ref.get("namespace") or k.namespace if k else ""), str(ref.get("name", "")))
        )
        if k and g and g.spec.get("url"):
            return str(g.spec["url"]), str(k.spec.get("path") or "")
    return None


def _repo_for(src: tuple[str, str] | None, repos: dict, urls: dict) -> Repo | None:
    """The connected repo whose address is the source's."""
    return next((r for r in repos.values() if src and (urls.get(r.id) == _norm_url(src[0])
                 or _norm_url(src[0]).endswith("/" + r.full_name.lower()))), None)  # fmt: skip


async def _repo_finder(session, objs: list[Obj]):
    """o to the id of the connected repo that declares it (Argo CD or Flux), or None."""
    repos = {r.id: r for r in await session.scalars(select(Repo))}
    urls = {r.id: _norm_url(r.url) for r in repos.values() if r.url}
    apps = {o.name: o for o in objs if o.kind == "Application"}
    kusts = {(o.namespace, o.name): o for o in objs if o.kind == "Kustomization"}
    gits = {(o.namespace, o.name): o for o in objs if o.kind == "GitRepository"}

    def find(o: Obj) -> str | None:
        repo = _repo_for(_source_of(o, apps, kusts, gits), repos, urls)
        return repo.id if repo else None

    return find


def _under(path: str, base: str) -> bool:
    base = base.strip("./")
    return not base or path == base or path.startswith(base + "/")


async def _link(session, now, cid: str, hits: list[Hit], objs: list[Obj], ok: bool) -> list[Hit]:
    """Same problem once: a live hit whose object a connected repo declares, where the repo file
    has the same finding, goes onto that finding as a second place (the repo file is the fix
    target) and is dropped here. A match without that finding keeps its hit and says where the
    source is. shortcut: a repo scanned after this cluster shows both until the next scan."""
    repos = {r.id: r for r in await session.scalars(select(Repo))}
    robjs = list(await session.scalars(select(RepoObject)))
    on_repo = list(await session.scalars(select(Finding).where(
        Finding.area == "clusters", Finding.target_kind == "file", Finding.status.in_(("open", "accepted")))))  # fmt: skip
    for f in on_repo:  # this cluster's places are made again below (not after a partial read)
        if ok and "live" in f.target:
            f.target = {
                **f.target,
                "live": [x for x in f.target["live"] if x.get("cluster") != cid],
            }
    by = {(o.kind, o.namespace, o.name): o for o in objs}
    apps = {o.name: o for o in objs if o.kind == "Application"}
    kusts = {(o.namespace, o.name): o for o in objs if o.kind == "Kustomization"}
    gits = {(o.namespace, o.name): o for o in objs if o.kind == "GitRepository"}
    urls = {r.id: _norm_url(r.url) for r in repos.values() if r.url}
    keep, dropped = [], []
    for h in hits:
        t = h.target or {}
        live = by.get((t.get("kind"), t.get("namespace"), t.get("name")))
        src = _source_of(live, apps, kusts, gits) if live is not None else None
        repo = _repo_for(src, repos, urls)
        match = next((o for o in robjs if repo and o.repo_id == repo.id and o.kind == live.kind
                      and o.name == live.name and o.namespace in (live.namespace, "")
                      and _under(o.path, src[1])), None)  # fmt: skip
        if match is None:
            keep.append(h)
            continue
        twin = next((f for f in on_repo if f.repo_id == repo.id and f.check_id == h.check
                     and f.path == match.path and f.target.get("kind") == match.kind
                     and f.target.get("name") == match.name), None)  # fmt: skip
        where = {"repo": repo.full_name, "repo_id": repo.id, "path": match.path}
        if twin is None:
            keep.append(replace(h, target={**t, "managed": where}))
            continue
        twin.target = {**twin.target, "live": [*twin.target.get("live", []),
                                               {"cluster": cid, "place": h.place}]}  # fmt: skip
        dropped.append(h)
    for h in dropped:  # a live finding of the same problem from an earlier scan is replaced
        for f in await session.scalars(select(Finding).where(
                Finding.repo_id == LIVE + cid, Finding.check_id == h.check, Finding.place == h.place,
                Finding.status.in_(("open", "accepted")))):  # fmt: skip
            f.status, f.closed_at = "gone", now
            f.note = "The same problem is listed on the repo file that declares it."
    return keep


def _held(read: Read):
    c = read.cluster

    def held(f: Finding) -> bool:
        """Its input was not read this time: it stays as it was."""
        k = f.check_id
        return (
            not read.ok
            or f.target.get("kind") in c.skipped
            or (
                k.startswith("clusters.network.")
                and ("NetworkPolicy" in c.skipped or "Namespace" in c.skipped)
            )
            or (k.startswith("clusters.access.") and (c.access is None or "error" in c.access))
            or (k.startswith("clusters.secrets.") and (c.security is None or "error" in c.security))
            or (k.startswith("clusters.cis.") and not c.installed.get("trivy_compliance"))
        )

    return held


def _workload_file(o: Obj) -> str:
    return yaml.safe_dump({"apiVersion": o.api_version, "kind": o.kind,
                           "metadata": {"name": o.name, "namespace": o.namespace,
                                        "labels": o.labels}, "spec": o.spec})  # fmt: skip


async def _one(state: Any, scan_id: str, cid: str, name: str, env: str, gaps: list) -> int:
    from omnikrux.secops import scanner

    read = await read_cluster(state, cid, name, env)
    c = read.cluster
    hits = [_tag(h) for h in rc.check_live(c, state.clock())] if read.error is None else []
    live_files = {}
    for o in c.objects:
        if o.kind in WORKLOADS and o.namespace not in SYSTEM and len(live_files) < CAP:
            live_files[f"{o.kind}-{o.namespace}-{o.name}.yaml"] = _workload_file(o)
    if sum(1 for o in c.objects if o.kind in WORKLOADS and o.namespace not in SYSTEM) > CAP:
        read.notes.append(f"{name}: Kyverno checked the first {CAP} workloads only.")
    got, problem = await _dry_run(state, live_files) if read.ok else (None, None)
    async with state.sessionmaker() as session:
        hits = await _link(session, state.clock(), cid, hits, list(c.objects), read.ok)
        critical = await scanner.keep(state, session, scan_id, LIVE + cid, hits, {}, frozenset(),
                                      complete=True, areas=AREAS, hold=_held(read))  # fmt: skip
        await _store(state, session, LIVE + cid, got, live_files)
        if read.ok:
            await exposure.keep_place(session, LIVE + cid, exposure.rows_of(
                LIVE + cid, c.objects, await _repo_finder(session, list(c.objects))))  # fmt: skip
        await exposure.keep_source(session, LIVE + cid, name, read.ok,
                                   read.error or (None if read.ok else "Only part of its objects could be read."),
                                   state.clock())  # fmt: skip
        row = await session.get(ClusterSummary, cid) or ClusterSummary(
            cluster_id=cid, installed={}, cis={}, policies=[], notes=[]
        )
        session.add(row)
        row.name, row.environment, row.error = name, env, read.error
        if read.error is None:  # an unreadable cluster keeps what it last said, with the error
            row.read_at = state.clock()
            row.installed = c.installed
            row.cis = rc.cis_summary(c.objects) if c.installed.get("trivy_compliance") else {}
            row.policies = [{"name": o.name, "kind": o.kind, "namespace": o.namespace,
                             "mode": policy_mode(o)} for o in c.objects if o.kind in POLICY_KINDS]  # fmt: skip
        row.read_at = row.read_at or state.clock()
        notes = read.notes + ([problem] if problem else [])
        row.notes = notes
        await session.commit()
    gaps += [(GAP + cid, "clusters", n) for n in notes]
    return critical


async def run_live(state: Any, scan_id: str) -> int:
    """Read every connected cluster and keep what the checks say; the new critical findings. Part
    of the images scan, so a daily scan and Scan now both reach it."""
    gaps: list[tuple[str, str, str]] = []
    critical, ids = 0, None
    try:
        listing = await state.hub.call("GET", "/internal/clusters")
        if not isinstance(listing, list):
            raise HubAnswered(200, "unexpected answer")
        ids = []
        for c in listing:
            cid, name = str(c.get("id", "")), str(c.get("name") or c.get("id"))
            if not re.fullmatch(r"[A-Za-z0-9_-]+", cid):
                continue
            ids.append(cid)
            env = str(c.get("environment") or "")
            try:
                critical += await _one(
                    state,
                    scan_id,
                    cid,
                    name,
                    env if env in ("production", "development") else "",
                    gaps,
                )
            except Exception as exc:  # noqa: BLE001 (one cluster's trouble must not stop the scan)
                log.warning("Reading a cluster failed (%s)", type(exc).__name__)
                gaps.append(
                    (
                        GAP + cid,
                        "clusters",
                        f"{name}: the read failed unexpectedly, so it was not checked.",
                    )
                )
    except (HubUnreachable, HubAnswered):
        gaps.append(
            (
                GAP + "hub",
                "clusters",
                "OmniKrux did not answer the request for the cluster list, so clusters were not read. The next scan tries again.",
            )
        )
    async with state.sessionmaker() as session:
        if ids is not None:  # the hub answered: a cluster no longer listed is gone
            await _forget_clusters(state, session, ids)
        await session.execute(delete(Gap).where(Gap.connection_id.like(GAP + "%")))
        for conn_id, field_, need in gaps:
            session.add(Gap(id=new_id("gap"), connection_id=conn_id, field=field_, need=need))
        await session.commit()
    return critical


async def _forget_clusters(state: Any, session, ids: list[str]) -> None:
    keep = [LIVE + i for i in ids]
    for f in await session.scalars(select(Finding).where(Finding.repo_id.like(LIVE + "%"),
                                                         Finding.status.in_(("open", "accepted")))):  # fmt: skip
        if f.repo_id not in keep:
            f.status, f.closed_at = "gone", state.clock()
            f.note = "The cluster is no longer connected."
    await exposure.forget(session, keep, LIVE)
    await session.execute(delete(ClusterSummary).where(ClusterSummary.cluster_id.not_in(ids)))
    await session.execute(delete(KyvernoResult).where(
        KyvernoResult.place.like(LIVE + "%"), KyvernoResult.place.not_in(keep)))  # fmt: skip


# ---------------------------------------------------------------- Turn on pull requests


async def look_at_prs(state: Any) -> None:
    """Hourly, with the fix PRs: an open Turn on PR that merged or closed. Merged: its repo is
    scanned again, so the policy shows as On or Audit by itself."""
    from omnikrux.secops import scanner

    async with state.sessionmaker() as session:
        prs = list(await session.scalars(select(KyvernoPr).where(KyvernoPr.status == "open")))
    for pr in prs:
        async with state.sessionmaker() as session:
            row = await session.get(Repo, pr.repo_id)
            conn = await session.get(Connection, row.connection_id) if row else None
        if conn is None:
            continue
        platform = scanner.platform_for(state, conn)
        try:
            now_state = await platform.fix_state(scanner.platform_repo(row), pr.number)
        except PlatformError as exc:
            if exc.code != "not_found":
                continue
            now_state = "missing"
        finally:
            await platform.aclose()
        if now_state == "open":
            continue
        async with state.sessionmaker() as session:
            stored = await session.get(KyvernoPr, pr.id)
            if stored is not None:
                stored.status = "closed" if now_state == "missing" else now_state
                await session.commit()
        if now_state == "merged":
            await scanner.start(
                state, conn.id, "Security, after a policy PR merged", repo_id=row.id
            )
