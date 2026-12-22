"""Exposure and Fix first (S5c). Viewers read; Operators mark an entry point public on purpose
(a reason is required, the audit record first) and undo it.

GET    /fix-first              the few findings that matter most, ranked (see exposure.py)
GET    /exposure               entry points, the sources read and the exploit data's load time
POST   /exposure/{id}/public   {reason}: keep it listed, drop it out of ranks 2 and 3
DELETE /exposure/{id}/public   undo"""

from datetime import date

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from omnikrux.audit.store import actor_of
from omnikrux.secops import exploits, exposure, scanner
from omnikrux.secops.models import ExposurePublic, ExposureSource, Finding, Repo
from omnikrux.secops.router import DEPENDS, WRITE, audited, fail, finding_out, iso, names_hidden

router = APIRouter(prefix="/api/secops", dependencies=DEPENDS)
SHOWN = 7  # Fix first lists this many
OK_REPO = ("checked", "partly")
NOT_CHECKED = "This repo has not been read yet."


def _public(e: dict) -> dict:
    return {k: v for k, v in e.items() if not k.startswith("_")}


async def _open_findings(session, *where) -> list[Finding]:
    return list(await session.scalars(select(Finding).where(Finding.status == "open", *where)))


@router.get("/exposure")
async def exposure_out(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        entries = (await exposure.build(session))["entries"]
        ours = {}
        for f in await _open_findings(session):
            if f.area == "exposure":
                ours.setdefault(f.target.get("entry_id"), []).append(f.id)
        repos = [r for r in await session.scalars(select(Repo)) if r.listed]
        sources = list(await session.scalars(select(ExposureSource).order_by(ExposureSource.name)))
        data = await exploits.status(session)
    for e in entries:
        e["finding_ids"] = sorted({*e["finding_ids"], *ours.get(e["id"], [])})
    one = lambda s: {
        "id": s.place.split(":", 1)[1],
        "name": s.name,
        "read": s.read,
        "reason": s.reason,
    }
    partial = [{"name": r.full_name, "why": r.note or NOT_CHECKED} for r in repos
               if r.state not in OK_REPO]  # fmt: skip
    partial += [{"name": s.name, "why": s.reason or "Not read."} for s in sources if not s.read]
    return {
        "partial": partial,
        "sources": {
            "repos": {"read": sum(r.state in OK_REPO for r in repos),
                      "not_checked": [{"name": r.full_name, "reason": r.note or NOT_CHECKED}
                                      for r in repos if r.state not in OK_REPO]},
            "clusters": [one(s) for s in sources if s.place.startswith("cluster:")],
            "clouds": [one(s) for s in sources if s.place.startswith("cloud:")],
        },
        "exploit_data": data,
        "entry_points": [_public(e) for e in entries],
    }  # fmt: skip


class PublicIn(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


async def _entry_or_404(session, entry_id: str) -> dict:
    found = next(
        (e for e in (await exposure.build(session))["entries"] if e["id"] == entry_id), None
    )
    if found is None:
        raise fail(404, "not_found", "That entry point is not listed any more.")
    return found


@router.post("/exposure/{entry_id}/public", dependencies=WRITE)
async def mark_public(entry_id: str, body: PublicIn, request: Request) -> dict:
    state = request.app.state
    reason = body.reason.strip()
    if not reason:
        raise fail(422, "reason_needed", "Say why this is public on purpose.")
    async with state.sessionmaker() as session:
        entry = await _entry_or_404(session, entry_id)

    async def work() -> dict:
        async with state.sessionmaker() as session:
            row = await session.get(ExposurePublic, entry_id) or ExposurePublic(entry_id=entry_id)
            session.add(row)
            row.reason, row.by, row.at = reason, actor_of(request), state.clock()
            await session.commit()
            return {"reason": row.reason, "by": row.by, "at": iso(row.at)}

    return await audited(request, "secops_exposure_public", "entry point", entry["address"],
                         {"entry": entry_id, "reason": reason}, work)  # fmt: skip


@router.delete("/exposure/{entry_id}/public", status_code=204, dependencies=WRITE)
async def undo_public(entry_id: str, request: Request) -> None:
    state = request.app.state
    async with state.sessionmaker() as session:
        if await session.get(ExposurePublic, entry_id) is None:
            raise fail(404, "not_found", "That entry point is not marked public on purpose.")

    async def work() -> None:
        async with state.sessionmaker() as session:
            row = await session.get(ExposurePublic, entry_id)
            if row is not None:
                await session.delete(row)
                await session.commit()

    await audited(request, "secops_exposure_public_undo", "entry point", entry_id,
                  {"entry": entry_id}, work)  # fmt: skip


def _cloud_item(e: dict) -> dict:
    """Cloud's finding, listed here and fixed there: shaped like a finding of /findings."""
    c = e["_cloud"]
    return {"id": e["id"], "check": f"cloud.{c['rule']}", "area": "exposure", "system": "any",
            "severity": c["severity"], "title": c["title"], "repo": None,
            "target": {"kind": "cloud", "entry_id": e["id"], "address": e["address"],
                       "account": c.get("account")},
            "place": f"{c.get('account') or ''} {e['address']}".strip(), "path": "", "line": None,
            "status": "open", "owner": None, "due": None, "first_seen": None, "last_seen": None,
            "closed_at": None, "accept_reason": None, "accept_until": None, "accepted_by": None,
            "note": None, "fixable": False}  # fmt: skip


async def ranked(request: Request) -> tuple[list[dict], dict]:
    """Every finding that matters, best first (not cut)."""
    async with request.app.state.sessionmaker() as session:
        entries = {e["id"]: e for e in (await exposure.build(session))["entries"]}
        hot = await exposure.kev_images(session)
        found = await _open_findings(session)
        repos = {r.id: r for r in await session.scalars(select(Repo))}
        data = await exploits.status(session)
    hide = names_hidden(request)  # Viewers see how many, never the names
    covered, items = set(), []

    def add(rank, f, why, epss=None):
        items.append({**f, "rank": rank, "why": why, "epss": epss})

    for f in found:
        e = entries.get(f.target.get("entry_id")) if f.area == "exposure" else None
        if e is None:
            continue
        if f.target.get("kev"):
            covered.add(f.target.get("image"))
            add(
                1,
                finding_out(f, None, hide=hide),
                ["internet_facing", "known_exploited"],
                f.target.get("epss"),
            )
        elif e["public"] is None:
            add(
                2,
                finding_out(f, None, hide=hide),
                ["internet_facing", "epss"],
                f.target.get("epss"),
            )
    items += [{**_cloud_item(e), "rank": 3, "why": e["_why"], "epss": None}
              for e in entries.values() if e["rank"] == 3]  # fmt: skip
    maybe = {v["image"] for e in entries.values() if e["reach"] != "internet" for v in e["_vulns"] if v["kev"]}  # fmt: skip
    for f in found:
        key = f.repo_id.removeprefix("image:") if f.check_id == "img.vulnerable" else None
        if key in hot and key not in covered:
            why = ["may_be_reachable"] if key in maybe else []
            add(4, finding_out(f, None, hide=hide), [*why, "known_exploited"], hot[key]["epss"])
        elif f.area == "identity" and f.severity == "critical":
            add(5, finding_out(f, repos.get(f.repo_id), hide=hide), ["identity"])
    seen = {i["id"] for i in items}
    for f in found:
        if f.id not in seen:
            add(6, finding_out(f, repos.get(f.repo_id), hide=hide, reason=True), [])
    items.sort(key=lambda i: (i["rank"], -(i["epss"] or 0), scanner.SEVERITY_ORDER.get(i["severity"], 9),
                              i["due"] or date.max.isoformat()))  # fmt: skip
    return items, data


async def fix_first_plain(request: Request) -> dict:
    """The first SHOWN, one per finding: what the assistant reads."""
    items, data = await ranked(request)
    return {"items": items[:SHOWN], "exploit_data": data}


def _cluster_of(place: str) -> str | None:
    """The cluster of a place, for its two cluster shapes: `<cluster id>/<ns>/<kind>/<name>` and `<cluster>, <ns> / <resource>`. Images and Cloud have none."""
    if place.count("/") == 3 and ", " not in place and " " not in place:
        return place.split("/")[0]
    if ", " in place and " / " in place:
        return place.split(", ")[0]
    return None


def grouped(items: list[dict]) -> list[dict]:
    """Equal findings of one cluster or code repo (same check, title, severity and reasons) take one row; `members` lists every one."""
    rows: dict[tuple, dict] = {}
    for i in items:
        c = (
            _cluster_of(i["place"])
            if i.get("place") and i.get("check", "").startswith(("det.", "clusters."))
            else None
        )
        repo = (i.get("repo") or {}).get("full_name")
        if not c and repo and i.get("check", "").startswith(("code.", "docker.")):
            c = f"repo:{repo}"  # equal code rows of one repo, like equal rows of one cluster
        key = (i["check"], i["title"], i["severity"], tuple(i["why"]), c) if c else (i["id"],)
        if key in rows:
            rows[key]["members"].append(i)
        else:
            rows[key] = {**i, "members": [i]}
    return [
        r if len(r["members"]) > 1 else {k: v for k, v in r.items() if k != "members"}
        for r in rows.values()
    ]


@router.get("/fix-first")
async def fix_first(request: Request) -> dict:
    items, data = await ranked(request)
    return {"items": grouped(items)[:SHOWN], "exploit_data": data}
