"""Every route under /api/infra. Reads answer from the local copy; only a resource's detail
reads the cloud live. Errors are {code, message} in plain words."""

import asyncio
import logging
from collections import Counter, defaultdict
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.cloud.http import CloudError
from omnikrux.infra import rules, search, split
from omnikrux.infra.codegen import imported
from omnikrux.infra.models import (
    Account,
    Change,
    Detail,
    Environment,
    Properties,
    Resource,
    Snapshot,
    SplitMember,
    SplitState,
    utc,
)
from omnikrux.infra.providers.base import Stored
from omnikrux.infra.sync import failure
from omnikrux.security.identity import identity_of, scopes
from omnikrux.web_security import is_cross_origin

STALE = timedelta(minutes=45)
DETAIL_SECONDS = 30.0
LOOKS = tuple(rules.LOOK_TEXT)
NO_ENV = "none"  # the grid column of resources with no env tag; `env:none` finds them

log = logging.getLogger(__name__)


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


async def refuse_cross_origin(request: Request) -> None:
    """Reads too: another site's page must not read what runs in the user's clouds."""
    if is_cross_origin(request):
        raise fail(403, "cross_origin", "Cross-origin request refused")


async def db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


Session = Annotated[AsyncSession, Depends(db)]


async def check_role(request: Request, session: Session) -> None:
    from omnikrux.infra import roles  # it builds on modules that build on these routes

    await roles.check(request, session)


GUARDS = [Depends(refuse_cross_origin), Depends(check_role)]
router = APIRouter(prefix="/api/infra", dependencies=GUARDS)


def iso(moment: datetime | None) -> str | None:
    return utc(moment).isoformat() if moment is not None else None


class View:
    """The accounts as the hub lists them now, with what the app knows of each."""

    def __init__(self, listed: list[dict] | None, rows: dict[str, Account], state) -> None:
        self.now = state.clock()
        self.syncer = state.syncer
        if listed is None:  # the hub is away: show what was synced before
            listed = [{"id": r.id, "provider": r.provider, "name": r.name} for r in rows.values()]
        self.counts: dict[str, int] | None = None  # set when the caller sees only part
        self.listed = listed
        self.rows = rows
        self.ids = {a["id"] for a in listed}
        self.names = {a["id"]: a["name"] for a in listed}
        self.failing = {i for i in self.ids if rows.get(i) and rows[i].error}
        self.search_off = {
            i for i in self.ids if rows.get(i) and any(n["code"] == "search_off" for n in rows[i].notices)
        }  # fmt: skip
        self.current = {i for i in self.ids if self._current(rows.get(i))}

    def _current(self, row: Account | None) -> bool:
        if row is None or row.error or row.updated_at is None:
            return False
        return self.now - utc(row.updated_at) < STALE

    def account(self, listed: dict) -> dict:
        row = self.rows.get(listed["id"])
        syncing = listed["id"] in self.syncer.running
        updated = row.updated_at if row else None
        if syncing:
            state = "syncing"
        elif row is not None and row.error:
            state = "failed"
        else:
            state = "ok" if updated else "never"
        return {
            "id": listed["id"],
            "provider": listed["provider"],
            "name": listed["name"],
            "state": state,
            "phase": self.syncer.phases.get(listed["id"]) if syncing else None,
            "updated_at": iso(updated),
            "tried_at": iso(row.tried_at if row else None),
            "current": listed["id"] in self.current,
            "resources": (
                self.counts.get(listed["id"], 0)
                if self.counts is not None
                else row.resources
                if row
                else 0
            ),
            "scopes": row.scopes if row else 0,
            "error": row.error if row else None,
            "notices": row.notices if row else [],
            "problems": row.problems if row else [],
        }

    def gaps(self, ids: set[str] | None = None) -> list[dict]:
        """The accounts a cross-account answer could not read as current (X71 gap list)."""
        return [
            {
                "name": self.names[i][:80],
                "why": "The last read failed." if i in self.failing else "Not read recently.",
            }
            for i in sorted((self.ids if ids is None else ids) - self.current)
        ]

    def resource(self, r: Resource) -> dict:
        return {
            "id": r.id, "name": r.name, "kind": r.kind, "type": r.type, "provider": r.provider,
            "account_id": r.account_id, "account": self.names.get(r.account_id, ""),
            "scope": r.scope, "region": r.region, "state": r.state, "service": r.service,
            "native_id": r.native_id,
            "environment": r.environment, "tags": r.tags, "ips": r.ips,
            "current": r.account_id in self.current,
            "expires": r.facts.get("expires") if r.kind == "certificate" else None,
            "engine": r.cells.get("engine") if r.kind == "database" else None,
        }  # fmt: skip


async def view(request: Request, session: AsyncSession, *, fresh: bool = False) -> View:
    state = request.app.state
    try:
        listed = await state.hub_cloud.accounts(fresh=fresh)
    except CloudError:
        listed = None
    rows = {r.id: r for r in await session.scalars(select(Account))}
    out = View(listed, rows, state)
    if not scopes(identity_of(request), "infra").all:
        # only the accounts that hold something they see, with a count of that, not of all
        counted = await session.execute(
            select(Resource.account_id, func.count()).group_by(Resource.account_id)
        )
        counts = dict(counted.all())
        mine = counts.keys() | {
            a for e in await session.scalars(select(Environment)) for a in e.account_ids
        }
        out = View([a for a in out.listed if a["id"] in mine], rows, state)
        out.counts = counts
    return out


async def _attention(session: AsyncSession, v: View, mine) -> list[dict]:
    """What needs a look, riskiest first: exposure, expiry, failing syncs, waste, hygiene. Each
    row counts its things and names the worst one."""

    async def found(code: str) -> list:
        """(id, name, environment) of the resources with this look, worst first."""
        # facts only where used: most of a big estate can lack an owner tag
        extra = [Resource.facts] if code == "certs_expiring" else []
        rows = await session.execute(
            select(Resource.id, Resource.name, Resource.environment, *extra)
            .where(mine, search.look_condition(code, set(), set()))
        )  # fmt: skip
        return sorted(rows, key=lambda r: (not rules.protected(r.environment or ""), r.name))

    def row(code: str, count: int, worst: str | None, rid: str | None = None, **more) -> dict:
        text = rules.look_text(code, count)
        return {
            "code": code,
            "count": count,
            "text": text,
            "worst": worst,
            "resource_id": rid,
            "tone": "bad" if code == "open_admin_ports" else None,
        } | more

    out = []
    if ports := await found("open_admin_ports"):  # the riskiest: first, whatever else is wrong
        out.append(row("open_admin_ports", len(ports), ports[0].name, ports[0].id))
    if buckets := await found("public_buckets"):
        out.append(row("public_buckets", len(buckets), buckets[0].name, buckets[0].id))
    if certs := await found("certs_expiring"):
        soonest = min(certs, key=lambda r: utc(datetime.fromisoformat(r.facts["expires"])))
        out.append(row("certs_expiring", len(certs), soonest.name, soonest.id,
                       expires=soonest.facts["expires"]))  # fmt: skip
    if v.failing:
        names = sorted(v.names.get(a, "") for a in v.failing)
        out.append(row("accounts_failing", len(v.failing), names[0]))
    vms, disks = await found("stopped_vms"), await found("unattached_disks")
    snapshots = list(await session.scalars(
        select(Snapshot)
        .where(Snapshot.account_id.in_(v.ids), Snapshot.status.in_(("waiting", "removing")))
        .order_by(Snapshot.remove_after)
    ))  # fmt: skip
    if count := len(vms) + len(disks) + len(snapshots):
        parts = [rules.look_text(code, len(rows))
                 for code, rows in (("stopped_vms", vms), ("unattached_disks", disks)) if rows]  # fmt: skip
        if snapshots:
            one = len(snapshots) == 1
            parts.append(f"{len(snapshots)} final snapshot{'' if one else 's'} waiting for removal")
        first = (vms + disks)[:1]
        waste = row("waste", count, first[0].name if first else snapshots[0].name,
                    first[0].id if first else None, resources=len(vms) + len(disks),
                    snapshots=[{"name": s.name or s.source, "remove_after": iso(s.remove_after),
                                "environment_id": s.environment_id} for s in snapshots])  # fmt: skip
        out.append(waste | {"text": ", ".join(parts)})
    if unowned := await found("no_owner"):
        out.append(row("no_owner", len(unowned), unowned[0].name, unowned[0].id))
    return out


@router.get("/overview")
async def overview(request: Request, session: Session) -> dict:
    v = await view(request, session, fresh=True)  # a removed account is gone at once
    if request.app.state.sync_loop:  # a new account's first scan doesn't wait for the loop
        request.app.state.syncer.refresh([a for a in v.listed if a["id"] not in v.rows])
    mine = Resource.account_id.in_(v.ids)
    by_provider = dict(
        (await session.execute(select(Resource.provider, func.count()).where(mine)
                               .group_by(Resource.provider))).all()
    )  # fmt: skip
    cells = (
        await session.execute(
            select(Resource.service, Resource.environment, Resource.provider, Resource.account_id,
                   Resource.team, Resource.region, func.count())
            .where(mine, Resource.service.is_not(None))
            .group_by(Resource.service, Resource.environment, Resource.provider,
                      Resource.account_id, Resource.team, Resource.region)
        )
    ).all()  # fmt: skip
    services: dict[str, dict] = {}
    teams: dict[str, Counter] = defaultdict(Counter)
    environments: set[str] = set()
    for service, env, provider, account_id, team, region, count in cells:
        env = env or NO_ENV
        environments.add(env)
        cell = services.setdefault(service, {}).setdefault(
            env, {"resources": 0, "providers": set(), "regions": Counter(), "current": True}
        )
        cell["resources"] += count
        cell["providers"].add(provider)
        cell["regions"][region or "global"] += count
        cell["current"] = cell["current"] and account_id in v.current
        teams[service][team] += count
    grid_services = []
    for name in sorted(services):
        team, most = (teams[name].most_common(1) or [(None, 0)])[0]
        total = sum(teams[name].values())
        grid_services.append({
            "name": name,
            "team": team if team and most * 2 > total else None,
            "cells": {env: {**c, "providers": sorted(c["providers"]),
                            "regions": c["regions"].most_common()}
                      for env, c in services[name].items()},
        })  # fmt: skip
    loose = (
        await session.execute(
            select(func.count(), func.count(distinct(Resource.provider)))
            .where(mine, Resource.service.is_(None))
        )
    ).one()  # fmt: skip
    needs = await _attention(session, v, mine)
    changes = await session.scalars(
        select(Change).where(Change.account_id.in_(v.ids)).order_by(Change.id.desc()).limit(20)
    )
    latest = select(func.max(Change.at)).where(Change.account_id.in_(v.ids)).scalar_subquery()
    disappeared = await session.scalar(
        select(func.count()).where(
            Change.account_id.in_(v.ids), Change.at == latest, Change.change == "disappeared"
        )
    )
    return {
        "accounts": [v.account(a) for a in v.listed],
        "has_logins": bool(v.listed),
        "partial": v.gaps(),
        "totals": {
            "resources": sum(by_provider.values()),
            "services": len(services),
            "environments": len(environments - {NO_ENV}),
            "by_provider": by_provider,
        },
        "grid": {
            "environments": rules.env_order(environments),
            "protected": [e for e in environments if rules.protected(e)],
            "services": grid_services,
        },
        "not_grouped": {"resources": loose[0], "providers": loose[1]},
        "needs_look": needs,
        "code": await split_routes.code_counts(session, v),
        "disappeared": disappeared,
        "changes": [
            {
                "at": iso(c.at),
                "change": c.change,
                "resource_id": c.resource_id,
                "name": c.name,
                "kind": c.kind,
                "provider": c.provider,
                "account": v.names.get(c.account_id, ""),
                "before": c.before,
                "after": c.after,
            }
            for c in changes
        ],
    }


@router.get("/search")
async def find(
    request: Request,
    session: Session,
    q: Annotated[str, Query(max_length=500)] = "",
    look: str | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 200,
) -> dict:
    if look is not None and look not in LOOKS:
        raise fail(422, "unknown_look", "This needs-a-look list doesn't exist.")
    v = await view(request, session)
    where = search.where(q, look, v.failing, v.search_off) & Resource.account_id.in_(v.ids)
    total = await session.scalar(select(func.count()).where(where))
    rows = await session.scalars(
        select(Resource)
        .where(where)
        .order_by(Resource.service.is_(None), Resource.service, Resource.name)
        .limit(limit)
    )
    groups: list[dict] = []
    for r in rows:
        if not groups or groups[-1]["service"] != r.service:
            groups.append({"service": r.service, "resources": []})
        found = v.resource(r)
        if look == "open_admin_ports":
            ports = ", ".join(map(str, r.facts.get("open_ports", [])))
            found["reason"] = f"Open to the internet: port {ports}"
        groups[-1]["resources"].append(found)
    if look == "certs_expiring":  # soonest first, inside each group and between the groups

        def expiry(found: dict) -> datetime:
            return utc(datetime.fromisoformat(found["expires"]))

        for group in groups:
            group["resources"].sort(key=expiry)
        groups.sort(key=lambda group: expiry(group["resources"][0]))
    stale = [{"id": i, "name": v.names[i]} for i in sorted(v.ids - v.current)]
    return {"total": total, "groups": groups, "stale_accounts": stale, "partial": v.gaps()}


def detail_out(d: Detail | None, error: dict | None = None) -> dict | None:
    if d is None:
        return None if error is None else {
            "fields": [], "sections": [], "fetched_at": None, "error": error, "rich": True,
        }  # fmt: skip
    return {"fields": d.fields, "sections": d.sections, "fetched_at": iso(d.fetched_at),
            "error": error, "rich": d.rich}  # fmt: skip


def ownership(r: Resource) -> dict:
    return {"status": r.ownership, "reason": r.ownership_reason, "parent_id": r.parent_id,
            "environment_id": r.environment_id}  # fmt: skip


async def _resource(session: AsyncSession, v: View, resource_id: str) -> Resource:
    row = await session.get(Resource, resource_id)
    if row is None or row.account_id not in v.ids:
        raise fail(404, "not_found", "This resource is no longer in the local copy.")
    return row


async def _linked(session: AsyncSession, row: Resource, props: Properties | None) -> tuple:
    """The ids this resource's properties name, and the ids of those whose properties name it."""
    items = [
        split.Item(i, native, "", "", None, None, None)
        for i, native in await session.execute(
            select(Resource.id, Resource.native_id).where(Resource.account_id == row.account_id)
        )
    ]
    short = row.native_id.rsplit("/", 1)[-1]
    short = short if split._CLOUD_ID.fullmatch(short) else row.native_id
    docs = dict(
        (await session.execute(
            select(Properties.resource_id, Properties.doc)
            .where(Properties.account_id == row.account_id, Properties.resource_id != row.id,
                   cast(Properties.doc, String).contains(short, autoescape=True))
            .limit(200)
        )).all()
    )  # fmt: skip
    if props:
        docs[row.id] = props.doc
    links = split.links(items, docs)
    return links.get(row.id, set()), {i for i, named in links.items() if row.id in named} - {row.id}


@router.get("/resources/{resource_id}")
async def resource(resource_id: str, request: Request, session: Session) -> dict:
    v = await view(request, session)
    row = await _resource(session, v, resource_id)
    props = await session.get(Properties, resource_id)
    member = await session.get(SplitMember, resource_id)
    own = ownership(row)
    # A block in written code names its environment before the first apply puts it in the state.
    if own["environment_id"] is None and member and member.address:
        state = await session.get(SplitState, member.state_id)
        own["environment_id"] = state.environment_id if state else None
    near = select(Resource).where(Resource.account_id == row.account_id)
    parent = await session.get(Resource, row.parent_id) if row.parent_id else None
    children = await session.scalars(
        near.where(Resource.parent_id == row.id).order_by(Resource.name).limit(200)
    )
    family = [("parent", parent)] if parent else []
    family += [("child", child) for child in children]
    uses, used_by = await _linked(session, row, props)
    seen = {r.id for _, r in family}
    for relation, ids in (("uses", uses), ("used_by", used_by)):
        linked = (await session.scalars(
            near.where(Resource.id.in_(ids - seen)).order_by(Resource.name).limit(200)
        )).all()  # fmt: skip
        family += [(relation, r) for r in linked]
        seen |= {r.id for r in linked}  # one direction only: a volume both ways is "uses"
    related = [{"id": r.id, "name": r.name, "type": r.type, "relation": relation}
               for relation, r in family]  # fmt: skip
    return {
        "resource": v.resource(row) | {
            "created_at": iso(row.created_at),
            "first_seen": iso(row.first_seen), "last_seen": iso(row.last_seen),
            "ownership": own, "cells": row.cells,
            "looks": rules.look_list(row.looks), "related": related,
            "status": member.status if member else None,
            "state_id": member.state_id if member else None,
            # what "Edit as a plan" may offer: a type Write the code can write
            "writable": row.provider in split.SPLITTABLE and bool(imported.tf_type(row.type)),
            "exception_reason": member.exception_reason if member else None,
        },
        "detail": detail_out(await session.get(Detail, resource_id)),
        "properties": props.doc if props else None,
        "properties_read_at": iso(props.read_at) if props else None,
    }  # fmt: skip


async def read_detail(state, account: dict, row: Resource) -> tuple:
    """One resource read live: (what the cloud said, None) or (None, the error in words). No
    database use, so several can run at once."""
    stored = Stored(row.native_id, row.name, row.type, row.kind, row.scope, row.region)
    try:
        reader = state.readers[row.provider]
        return await asyncio.wait_for(
            reader.detail(state.syncer.ctx(account), stored), DETAIL_SECONDS
        ), None
    except CloudError as exc:
        return None, {"code": failure(exc, row.provider)["code"], "message": exc.message}
    except TimeoutError:
        return None, {"code": "timeout", "message": "The cloud didn't answer within 30 s."}
    except Exception as exc:  # noqa: BLE001 (said in words; logged by type, never the reply)
        log.error("Reading the detail of a %s resource failed: %s", row.provider,
                  type(exc).__name__)  # fmt: skip
        return None, {"code": "unreadable",
                      "message": "OmniKrux couldn't read this cloud's answer."}  # fmt: skip


async def save_detail(state, session: AsyncSession, row: Resource, found) -> Detail:
    """Keeps a live read (the caller commits)."""
    now = state.clock()
    saved = await session.get(Detail, row.id) or Detail(resource_id=row.id)
    saved.fields = [{"label": label, "value": value} for label, value in found.fields]
    saved.sections, saved.rich, saved.fetched_at = found.sections, found.rich, now
    session.add(saved)
    if found.facts:
        row.facts = {**row.facts, **found.facts}
        owner = {"owner": row.cells["owner"]} if row.cells.get("owner") else {}  # maybe inherited
        row.looks = rules.looks(row.kind, row.state, row.tags | owner, row.facts, now, row.type,
                                made=row.ownership == "cloud_made")  # fmt: skip
    return saved


@router.get("/resources/{resource_id}/detail")
async def live_detail(resource_id: str, request: Request, session: Session) -> dict:
    state = request.app.state
    v = await view(request, session)
    row = await _resource(session, v, resource_id)
    account = next(a for a in v.listed if a["id"] == row.account_id)
    found, error = await read_detail(state, account, row)
    if error:
        return detail_out(await session.get(Detail, resource_id), error)
    saved = await save_detail(state, session, row, found)
    await session.commit()
    return detail_out(saved)


class RefreshIn(BaseModel):
    account_id: str | None = Field(default=None, max_length=200)


@router.post("/refresh", status_code=202)
async def refresh(body: RefreshIn, request: Request) -> dict:
    state = request.app.state
    try:
        listed = await state.hub_cloud.accounts(fresh=True)
    except CloudError as exc:
        raise fail(503, "hub_down", exc.message) from None
    if body.account_id is not None:
        listed = [a for a in listed if a["id"] == body.account_id]
        if not listed:
            raise fail(404, "unknown_account", "This cloud account was removed in Settings.")
    started, running = state.syncer.refresh(listed)
    return {"started": started, "running": running}


from omnikrux.infra import (  # they build on the helpers above
    agents,
    assistant_pack,
    code_edit,
    codify_routes,
    cost_routes,
    decisions,
    drift,
    environments,
    grade,
    graph,
    inventory,
    places,
    replicate_routes,
    split_routes,
    templates_routes,
)
from omnikrux.infra.cost import spend_routes

router.include_router(assistant_pack.router)
router.include_router(environments.router)
router.include_router(agents.browser)
router.include_router(graph.router)
router.include_router(inventory.router)
router.include_router(split_routes.router)
router.include_router(codify_routes.router)
router.include_router(drift.router)
router.include_router(decisions.router)
router.include_router(grade.router)
router.include_router(code_edit.router)
router.include_router(places.router)
router.include_router(cost_routes.router)
router.include_router(spend_routes.router)
router.include_router(replicate_routes.router)
router.include_router(templates_routes.router)
