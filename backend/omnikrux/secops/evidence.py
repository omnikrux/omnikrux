"""What Compliance reads from Security (S8): counts per area, never a finding's text, a path, a
name or a secret. Only the hub's relay reaches it, and only for Compliance."""

import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.secops.detections.rules import RULES
from omnikrux.secops.exposureapi import SHOWN, _open_findings, ranked
from omnikrux.secops.models import (
    ClusterSummary,
    Connection,
    Detection,
    DetectionRule,
    DetectionState,
    ExposureSource,
    Finding,
    Fix,
    IdentityPlace,
    Image,
    Repo,
    SiemDestination,
    SiemLink,
    SiemState,
    utc,
)
from omnikrux.secops.router import finding_out, iso, names_hidden
from omnikrux.secops.scanner import SEVERITY_ORDER, in_scope
from omnikrux.security.identity import can, identity_of

internal = APIRouter(prefix="/internal")
AREAS = ("cicd", "dockerfile", "platform", "identity", "runs", "images", "code", "clusters",
         "exposure", "siem", "detections")  # fmt: skip
REPO_AREAS = {"cicd", "dockerfile", "platform", "runs", "code"}  # read with a repository
STALE = timedelta(days=7)
SECRET_CHECKS = (
    "code.secret",
    "docker.secret-in-env",
)  # a secret kept in a file or in an image, not a setting or a log line


async def last_scans(session) -> dict[str, object]:
    """When each area was last read; an area that has no such time is left out."""
    repos = await session.scalar(select(func.max(Repo.checked_at)))
    siem = await session.get(SiemState, "read")
    got = {
        "images": await session.scalar(select(func.max(Image.scanned_at))),
        "clusters": await session.scalar(select(func.max(ClusterSummary.read_at))),
        "exposure": await session.scalar(select(func.max(ExposureSource.read_at))),
        "identity": await session.scalar(select(func.max(IdentityPlace.read_at))),
        "siem": siem and siem.updated_at,
    } | dict.fromkeys(REPO_AREAS, repos)
    reads = [
        datetime.fromisoformat(d["last_read_at"])
        for d in await session.scalars(
            select(DetectionState.data).where(DetectionState.key.like("src:%"))
        )
        if d.get("last_read_at")
    ]
    got["detections"] = max(reads, key=utc) if reads else None  # the newest source read
    return {k: v for k, v in got.items() if v}


def late(f: Finding, now) -> bool:
    return bool(f.due and f.due < now.date())


def area_row(name: str, found: list[Finding], scanned, now) -> dict:
    live = [f for f in found if f.status == "open"]
    return {
        "area": name,
        "open": {s: sum(f.severity == s for f in live) for s in SEVERITY_ORDER},
        "overdue": sum(late(f, now) for f in live),
        "overdue_critical": sum(f.severity == "critical" and late(f, now) for f in live),
        "oldest_open_days": max((now - utc(f.first_seen)).days for f in live) if live else None,
        "last_scan_at": iso(scanned),
    }


async def siem_part(session) -> dict | None:
    sends = list(await session.scalars(select(SiemDestination).where(SiemDestination.enabled)))
    link = await session.get(SiemLink, "wazuh")
    linked = link is not None and link.mode in (
        "linked",
        "found",
        "installed",
    )  # not while it is still installing
    if not sends and not linked:
        return None
    sent = [d.last_sent_at for d in sends if d.last_sent_at]
    return {"sending": bool(sends), "destinations": len(sends), "wazuh_linked": linked,
            "last_sent_at": iso(max(sent)) if sent else None}  # fmt: skip


async def detections_part(session, now) -> dict | None:
    sources = list(await session.scalars(
        select(DetectionState.key).where(DetectionState.key.like("src:%"))))  # fmt: skip
    if not sources and not await session.scalar(select(func.count()).select_from(Detection)):
        return None
    off = set(await session.scalars(select(DetectionRule.id).where(~DetectionRule.enabled)))
    week = await session.execute(
        select(Detection.severity, func.count())
        .where(Detection.time >= now - STALE, Detection.severity.in_(("critical", "high")))
        .group_by(Detection.severity)
    )
    seen = dict(week.all())
    left = await session.scalar(
        select(func.count())
        .select_from(Detection)
        .where(
            Detection.state == "new",
            Detection.severity == "critical",
            Detection.created_at < now - STALE,
        )
    )
    return {"rules_on": len(RULES.keys() - off), "rules_total": len(RULES),
            "last_7_days": {"critical": seen.get("critical", 0), "high": seen.get("high", 0)},
            "critical_new_over_7_days": left,
            "falco_clusters": sum(k.startswith("src:falco:") for k in sources)}  # fmt: skip


async def unread_part(session) -> dict[str, int]:
    """How many sources of each kind were not read, so a count of none is not taken as clean."""
    detection = await session.scalars(
        select(DetectionState.data).where(DetectionState.key.like("src:%"))
    )

    async def count(table, *where) -> int:
        return await session.scalar(select(func.count()).select_from(table).where(*where))

    # the rule the gap list uses: an excluded or archived repo is never read, so it is not "unread"
    conns = {c.id: c for c in await session.scalars(select(Connection))}
    pending = await session.scalars(
        select(Repo).where(Repo.listed, Repo.state != "checked", ~Repo.archived)
    )
    return {
        "repos": sum(
            (c := conns.get(r.connection_id)) is None or in_scope(c, r.full_name) for r in pending
        ),
        "clusters": await count(ClusterSummary, ClusterSummary.error.is_not(None)),
        "identity": await count(IdentityPlace, ~IdentityPlace.read),
        "exposure": await count(ExposureSource, ~ExposureSource.read),
        "detections": sum(d.get("state") == "error" for d in detection),
    }


@internal.get("/evidence")
async def evidence(request: Request) -> dict:
    """Open findings by area and severity, with the scan, SIEM and detection setup, for the
    Compliance checks through the hub relay (the relay lets only Compliance ask)."""
    state = request.app.state
    now = state.clock()
    async with state.sessionmaker() as session:
        every = list(
            await session.scalars(
                select(Finding).where(
                    Finding.area.in_(AREAS), Finding.status.in_(("open", "accepted"))
                )
            )
        )
        by_area = {a: [f for f in every if f.area == a] for a in AREAS}
        scanned = await last_scans(session)
        accepted = [f for f in every if f.status == "accepted"]

        async def count(table, *where) -> int:
            return await session.scalar(select(func.count()).select_from(table).where(*where))

        fresh = {c for (c,) in await session.execute(
            select(Repo.connection_id).where(Repo.checked_at >= now.replace(tzinfo=None) - STALE))}  # fmt: skip
        return {
            "generated_at": iso(now),
            "areas": [
                area_row(a, by_area[a], scanned.get(a), now)
                for a in AREAS
                if by_area[a] or a in scanned
            ],
            "connections": await count(Connection),
            "connections_stale": len(set(await session.scalars(select(Connection.id))) - fresh),
            "scanned_repos": await count(Repo, Repo.state.in_(("checked", "partly"))),
            "accepted": len(accepted),
            "accepted_without_reason": sum(not (f.accept_reason or "").strip() for f in accepted),
            "secrets_open": sum(f.status == "open" and f.check_id in SECRET_CHECKS for f in every),
            "fix_prs_open": await count(Fix, Fix.status == "open"),
            "siem": await siem_part(session),
            "detections": await detections_part(session, now),
            "unread": await unread_part(session),
        }


_HUB_SEVERITY = {"critical": "critical", "high": "critical", "medium": "warning"}


def _place(names: dict[str, str], text: str | None) -> str | None:
    """A live finding's place starts with its cluster id; people read the cluster's name, as
    Security shows it."""
    head, sep, rest = (text or "").partition("/")
    return (f"{names.get(head, head)}{sep}{rest}"[:300]) or None


async def _cluster_names(session: AsyncSession) -> dict[str, str]:
    query = select(ClusterSummary.cluster_id, ClusterSummary.name)
    return dict((await session.execute(query)).all())


def _who_has(f: dict, person: str | None, hidden: bool) -> dict:
    """Who has a finding, for Today: a name only to who may see it, and nothing rather than
    "nobody" when it is given to someone the reader may not name."""
    if f["target"]["kind"] == "cloud":  # an exposure entry is nobody's to take
        return {}
    owner_id = f["owner_id"]
    if owner_id and (not hidden or owner_id == person):
        name = (f["owner"] or "Unnamed person")[:200]
        return {"can_own": True, "owner": {"id": owner_id, "name": name}}
    return {} if owner_id or f["owner"] else {"can_own": True}


@internal.get("/hub/attention")
async def hub_attention(request: Request) -> dict:
    """The hub's Today view (X71): the person's Fix first list and every other open critical finding,
    for a person who may open Security."""
    if not can(identity_of(request), "secops", "viewer"):
        return {"items": [], "partial": []}
    async with request.app.state.sessionmaker() as session:
        names = await _cluster_names(session)
    asked = request.query_params.get("owners")
    person, hidden = identity_of(request).person, names_hidden(request)

    items = [
        {
            **(_who_has(f, person, hidden) if asked else {}),
            "id": f"finding:{f['id']}",
            "severity": _HUB_SEVERITY.get(f["severity"], "info"),
            "label": "Finding",
            "title": f["title"][:200],
            "detail": _place(names, f["place"]),
            # a Cloud entry is no finding of its own: it opens in the exposure page
            "link": "#/secops/exposure"
            if f["target"]["kind"] == "cloud"
            else f"#/secops/finding/{f['id']}",
            "at": f["first_seen"],
        }
        for n, f in enumerate((await ranked(request))[0])
        # Today counts criticals: all of them, not only those Fix first has room for
        if n < SHOWN or f["severity"] == "critical"
    ]
    # cut in Fix first order, so the most urgent stays; then put in time order
    total, items = len(items), items[:50]
    rank = ("critical", "warning", "info")
    items.sort(
        key=lambda i: (
            rank.index(i["severity"]),
            -(datetime.fromisoformat(i["at"]).timestamp() if i["at"] else 0),
        )
    )
    partial = (
        [{"name": "Security", "why": f"Only the first 50 of {total} are shown."}]
        if total > 50
        else []
    )
    return {"items": items, "partial": partial}


def _about(f: Finding, q) -> bool:
    """Whether an open finding is about the asked object. A live finding's repo is
    `cluster:<id>` and its place `<namespace>/<Kind>/<name>`."""
    kind = q.get("kind")
    if kind == "repository":
        return False  # matched on the repo row, not here
    if kind == "cloud_resource":
        # shortcut: the resource id is looked for in the finding's place and target text, upgrade
        # when exposure findings carry the provider's resource id as a field.
        word = re.escape(q.get("resource", "\0"))  # whole ids only: "i-1" is not "i-12"
        return (
            f.area == "exposure"
            and re.search(rf"(?<![\w-]){word}(?![\w-])", f"{f.place} {f.target}") is not None
        )
    if f.repo_id != f"cluster:{q.get('cluster')}":
        return False
    if kind == "namespace":
        return f.place.startswith(f"{q.get('namespace')}/")
    if kind == "workload":
        return f.place.startswith(f"{q.get('namespace')}/") and f.place.endswith(
            f"/{q.get('name')}"
        )
    return kind == "cluster"


@internal.get("/hub/related")
async def hub_related(request: Request) -> dict:
    """The open findings about one cluster, namespace, workload, cloud resource or repository."""
    if not can(identity_of(request), "secops", "viewer"):
        return {"items": [], "partial": []}
    q = request.query_params
    if q.get("kind") not in ("cluster", "namespace", "workload", "cloud_resource", "repository"):
        return {"items": [], "partial": []}
    hide = names_hidden(request)
    kind = q["kind"]
    if kind == "cloud_resource" and not q.get("resource"):
        return {"items": [], "partial": []}
    async with request.app.state.sessionmaker() as session:
        names = await _cluster_names(session)
        repos = {r.id: r for r in await session.scalars(select(Repo))}
        if kind == "repository":
            where = [Finding.repo_id.in_([i for i, r in repos.items() if r.url == q.get("url")])]
        elif kind == "cloud_resource":
            where = [Finding.area == "exposure"]
        else:  # a live finding's repo is `cluster:<id>`, its place starts with the namespace
            where = [Finding.repo_id == f"cluster:{q.get('cluster')}"]
            if kind != "cluster":
                where.append(Finding.place.startswith(f"{q.get('namespace')}/", autoescape=True))
        found = [
            f for f in await _open_findings(session, *where) if kind == "repository" or _about(f, q)
        ]
    found.sort(key=lambda f: SEVERITY_ORDER.get(f.severity, 9))
    items = []
    for f in found[:50]:
        out = finding_out(f, repos.get(f.repo_id), hide=hide)
        items.append(
            {
                "id": f"finding:{f.id}",
                "title": out["title"][:200],
                "detail": _place(names, out["place"]),
                "link": "#/secops/exposure"
                if f.target_kind == "cloud"
                else f"#/secops/finding/{f.id}",
                "severity": _HUB_SEVERITY.get(f.severity, "info"),
                "group": "Findings",
            }
        )
    return {"items": items, "partial": []}
