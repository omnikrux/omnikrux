"""Discovery reads: the inventory by category and type, one type's rows with its typed columns,
coverage per service and region, the live scan progress, and the map. All from the local copy."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request
from sqlalchemy import case, func, select
from sqlalchemy.orm import defer

from omnikrux.infra import catalog, rules, search
from omnikrux.infra.codegen.base import slug
from omnikrux.infra.engine.tofu import key_of
from omnikrux.infra.grade import _score, letter, merged, resource_weights
from omnikrux.infra.models import (
    Account,
    Coverage,
    Drift,
    Environment,
    Resource,
    SplitMember,
    SplitState,
    utc,
)
from omnikrux.infra.routes import Session, View, fail, iso, ownership, view
from omnikrux.infra.sync import SYNC_EVERY

router = APIRouter()
GLOBAL = "global"  # the map column of resources with no region (IAM, Route 53, S3 listing)


def _accounts(v: View, account: str | None) -> set[str]:
    if account is None:
        return v.ids
    if account not in v.ids:
        raise fail(404, "unknown_account", "This cloud account was removed in Settings.")
    return {account}


def _where(ids: set[str], region: str | None):
    where = Resource.account_id.in_(ids)
    return where & (Resource.region == region) if region else where


async def _read_at(session: Session, v: View, ids: set[str], where) -> str | None:
    """When the oldest row in view was read. Rows kept from a failed or refused read keep that
    older time, so the screens warn instead of showing them as current."""
    oldest = await session.scalar(select(func.min(Resource.last_seen)).where(where))
    if oldest is not None:
        return iso(utc(oldest))
    times = [utc(v.rows[i].updated_at) for i in ids if i in v.rows and v.rows[i].updated_at]
    return iso(max(times)) if times else None


@router.get("/inventory")
async def inventory(
    request: Request,
    session: Session,
    account: Annotated[str | None, Query(max_length=200)] = None,
    region: Annotated[str | None, Query(max_length=100)] = None,
) -> dict:
    v = await view(request, session)
    ids = _accounts(v, account)
    where = _where(ids, region)
    problems = func.sum(case((Resource.looks != " ", 1), else_=0))
    bad = func.sum(case(*((Resource.looks.like(f"% {c} %"), 1) for c in rules.BAD), else_=0))
    by_type = (
        await session.execute(
            select(Resource.type, func.count(), problems, bad).where(where).group_by(Resource.type)
        )
    ).all()
    owned = dict(
        (await session.execute(
            select(Resource.ownership, func.count()).where(where).group_by(Resource.ownership)
        )).all()
    )  # fmt: skip
    # what the region filter leaves out because it has no region, or is global, per type
    left_out = {}
    if region:
        left_out = dict(
            (await session.execute(
                select(Resource.type, func.count())
                .where(
                    _where(ids, None)
                    & (Resource.region.is_(None) | (Resource.region == "global"))
                    & (Resource.region.is_(None) | (Resource.region != region))
                )
                .group_by(Resource.type)
            )).all()
        )  # fmt: skip
    categories: dict[str, list] = {name: [] for name in catalog.CATEGORIES}
    for type_, count, problems, bad in by_type:
        categories[catalog.category(type_)].append({
            "type": type_, "label": catalog.label(type_), "count": count, "problems": problems or 0,
            "bad": bad or 0, "warn": (problems or 0) - (bad or 0), "typed": type_ in catalog.COLUMNS,
        })  # fmt: skip
    return {
        "read_at": await _read_at(session, v, ids, where),
        "partial": v.gaps(ids),
        "scanning": any(i in v.syncer.running for i in ids),
        "left_out": left_out,
        "totals": {
            "resources": sum(c for _, c, *_ in by_type),
            "types": len(by_type),
            "ownership": {
                s: owned.get(s, 0) for s in ("codable", "cloud_made", "elsewhere", "omnikrux")
            },
        },
        "categories": [
            {"name": name, "types": sorted(types, key=lambda t: (-t["count"], t["label"].lower()))}
            for name, types in categories.items()
            if types
        ],
    }


def _cell(key: str, r: Resource, v: View, now: datetime):
    if key == "name":
        return r.name
    if key == "state":
        return r.state
    if key == "region":
        return r.region
    if key == "public" and r.type == "s3:bucket":  # S3 reads are billed: only on open
        if "public" not in r.facts:
            return "Not read yet, open the bucket"
        return {True: "Yes", False: "No"}.get(r.facts["public"], "Not known")
    if key == "native_id":
        return r.native_id
    if key == "account":
        return v.names.get(r.account_id, "")
    if key == "tags":
        return [f"{k}={v}" for k, v in r.tags.items()]
    if key == "created":
        return iso(r.created_at)
    if key == "age":
        return (now - utc(r.created_at)).days if r.created_at else None
    if key == "days_left":
        try:
            # calendar days in UTC, as the screens count them
            return (utc(datetime.fromisoformat(r.facts["expires"])).date() - now.date()).days
        except (KeyError, TypeError, ValueError):
            return None
    return r.cells.get(key)


def _order(sort: str, direction: str) -> list:
    """The chosen column, rows with no value last either way; name and id keep every page stable."""
    column = {"name": Resource.name, "state": Resource.state, "created": Resource.created_at,
              "ownership": Resource.ownership, "owner": func.lower(Resource.cells["owner"].as_string())}[sort]  # fmt: skip
    chosen = column.desc() if direction == "desc" else column.asc()
    return [column.is_(None), chosen, Resource.name, Resource.id]


@router.get("/inventory/{type_:path}")  # Azure types hold "/"
async def inventory_type(
    type_: str,
    request: Request,
    session: Session,
    account: Annotated[str | None, Query(max_length=200)] = None,
    region: Annotated[str | None, Query(max_length=100)] = None,
    q: Annotated[str, Query(max_length=500)] = "",
    cursor: Annotated[str | None, Query(max_length=20)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    sort: Annotated[Literal["name", "state", "created", "ownership", "owner"], Query()] = "name",
    dir: Annotated[Literal["asc", "desc"], Query()] = "asc",
) -> dict:
    v = await view(request, session)
    ids = _accounts(v, account)
    # shortcut: the cursor is a row offset, so a scan landing between two pages can shift a row;
    # switch to a (name, id) keyset if that shows up in use
    if cursor is not None and not cursor.isdigit():
        raise fail(422, "bad_cursor", "This page link is no longer valid. Start from the top.")
    start = int(cursor or 0)
    where = _where(ids, region) & (Resource.type == type_) & search.where(q, None, set(), set())
    total = await session.scalar(select(func.count()).where(where)) or 0
    rows = await session.scalars(
        select(Resource).where(where).order_by(*_order(sort, dir)).offset(start).limit(limit)
    )
    columns = catalog.columns(type_)
    now = v.now
    return {
        "type": type_,
        "label": catalog.label(type_),
        "category": catalog.category(type_),
        "read_at": await _read_at(session, v, ids, where),
        "columns": [{"key": k, "label": label} for k, label in columns],
        "rows": [
            {
                "id": r.id,
                "name": r.name,
                "native_id": r.native_id,
                "region": r.region,
                "account_id": r.account_id,
                "state": r.state,
                "tags": r.tags,
                "created_at": iso(r.created_at),
                "ownership": ownership(r),
                "looks": rules.look_list(r.looks),
                "cells": {k: _cell(k, r, v, now) for k, _ in columns},
            }
            for r in rows
        ],
        "total": total,
        "next": str(start + limit) if start + limit < total else None,
    }


@router.get("/coverage")
async def coverage(
    request: Request, session: Session, account: Annotated[str | None, Query(max_length=200)] = None
) -> dict:
    v = await view(request, session)
    ids = _accounts(v, account)
    rows = await session.scalars(
        select(Coverage)
        .where(Coverage.account_id.in_(ids))
        .order_by(Coverage.service, Coverage.region)
    )
    services: dict[str, list] = {i: [] for i in ids}
    for c in rows:
        services[c.account_id].append({
            "service": c.service, "region": c.region, "status": c.status, "count": c.count,
            "action": c.action, "message": c.message,
        })  # fmt: skip
    out = []
    for listed in v.listed:
        i = listed["id"]
        if i not in ids:
            continue
        row: Account | None = v.rows.get(i)
        tried = row.tried_at if row else None
        out.append({
            "id": i, "name": listed["name"], "read_at": iso(row.updated_at if row else None),
            "next_scan_at": iso(utc(tried) + SYNC_EVERY) if tried else None,
            "tried_at": iso(tried),
            "regions": row.regions if row else [], "services": services[i],
        })  # fmt: skip
    return {"accounts": out}


@router.get("/scan")
async def scan(
    request: Request, session: Session, account: Annotated[str | None, Query(max_length=200)] = None
) -> dict:
    v = await view(request, session)
    ids = _accounts(v, account)
    i = account or next((a["id"] for a in v.listed), None)
    live = v.syncer.scans.get(i) if i else None
    if live is not None:
        return {
            "running": live["running"], "started_at": iso(live["started_at"]),
            "finished_at": iso(live["finished_at"]), "steps": list(live["steps"].values()),
        }  # fmt: skip
    # after a restart: the last scan as coverage kept it
    row = v.rows.get(i) if i else None
    steps = await session.scalars(
        select(Coverage).where(Coverage.account_id.in_(ids & {i})).order_by(Coverage.id)
    )
    return {
        "running": False,
        "started_at": iso(row.tried_at if row else None),
        "finished_at": iso(row.updated_at if row else None),
        "steps": [
            {"service": c.service, "region": c.region,
             "status": "done" if c.status == "read" else c.status, "count": c.count}
            for c in steps
            if "/" not in c.service  # Azure's count per type, already in its subscription's read
        ],
    }  # fmt: skip


def graded(weights: dict[str, list], rids: list[str]) -> str | None:
    """The letter of these resources together, weighted like the Grade page's."""
    return letter(_score(merged(weights[rid] for rid in rids if rid in weights)))


async def drift_counts(session, ids) -> dict[str, int]:
    """Pending drift decisions per resource, of the last check of each environment (decisions
    shows the same rows). A resource gone from the cloud has no tile, so its row has none."""
    rows = list(await session.scalars(select(Drift).where(Drift.outcome == "pending")))
    envs = {e.id: e for e in await session.scalars(
        select(Environment).options(defer(Environment.state))
        .where(Environment.id.in_({r.environment_id for r in rows})))}  # fmt: skip
    rows = [
        r for r in rows if r.environment_id in envs and envs[r.environment_id].drift is not None
    ]
    if not rows:
        return {}
    blocks: dict[tuple[str, str], list[tuple[str, str]]] = {}  # (env, key): [(address, rid)]
    for rid, address, env in await session.execute(
        select(SplitMember.resource_id, SplitMember.address, SplitState.environment_id)
        .join(SplitState, SplitState.id == SplitMember.state_id)
        .where(SplitMember.account_id.in_(ids), SplitMember.address.is_not(None),
               SplitState.environment_id.in_(envs))
    ):  # fmt: skip
        blocks.setdefault((env, key_of(address)), []).append((address, rid))
    made = list(await session.execute(
        select(Resource.id, Resource.name, Resource.environment_id)
        .where(Resource.account_id.in_(ids), Resource.environment_id.in_(envs))
    ))  # fmt: skip
    counts: dict[str, int] = {}
    for row in rows:
        env = envs[row.environment_id]
        if env.code:  # written code: the member whose block the row is about
            found = [rid for address, rid in blocks.get((env.id, row.key), [])
                     if (row.field or "").startswith(address + ".")
                     or address.split(".")[0] == row.resource_type]  # fmt: skip
        else:
            adopted = {d["key"]: d.get("adopted_from") for d in env.definitions}
            # shortcut: a designed resource is found by the name codegen gives it, upgrade when a
            # resource keeps its definition key
            name = slug(f"{env.service}-{env.name}-{row.key}")
            found = [adopted[row.key]] if adopted.get(row.key) else [
                rid for rid, n, e in made if e == env.id and (n == name or n.startswith(name + "-"))
            ]  # fmt: skip
        for rid in found[:1]:
            counts[rid] = counts.get(rid, 0) + 1
    return counts


@router.get("/map")
async def map_(
    request: Request, session: Session, account: Annotated[str | None, Query(max_length=200)] = None
) -> dict:
    v = await view(request, session)
    ids = _accounts(v, account)
    where = Resource.account_id.in_(ids)
    rows = await session.scalars(select(Resource).where(where).order_by(Resource.name, Resource.id))
    fog: dict[str, list] = {"cloud_made": [], "elsewhere": [], "no_service": []}
    territories: dict[tuple, list] = {}
    regions: set[str] = set()
    weights, drifted = await resource_weights(session, ids), await drift_counts(session, ids)
    for r in rows:
        tile = {"id": r.id, "native_id": r.native_id, "name": r.name, "type": r.type,
                "kind": r.kind, "state": r.state, "ownership": ownership(r), "looks": rules.look_list(r.looks),
                "grade": graded(weights, [r.id]), "drift": drifted.get(r.id, 0)}  # fmt: skip
        place = r.region or GLOBAL
        regions.add(place)  # a region with only folded resources still gets its column
        if r.ownership in ("cloud_made", "elsewhere"):
            fog[r.ownership].append(tile)
        elif r.service is None:
            fog["no_service"].append(tile)
        else:
            territories.setdefault((r.service, r.environment, place), []).append(tile)
    return {
        "read_at": await _read_at(session, v, ids, where),
        "regions": sorted(regions, key=lambda x: (x == GLOBAL, x)),
        "territories": [
            {
                "service": s,
                "env": e,
                "region": region,
                "protected": rules.protected(e or ""),
                "grade": graded(weights, [t["id"] for t in tiles]),
                "drift": sum(t["drift"] for t in tiles),
                "tiles": tiles,
            }
            for (s, e, region), tiles in sorted(
                territories.items(), key=lambda t: (t[0][0], t[0][1] or "", t[0][2])
            )
        ],
        "fog": fog,
    }
