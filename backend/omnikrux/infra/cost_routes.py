"""What plans and environments cost each month at list prices. Read only and asked for apart from
them, so nothing that plans or applies waits on a price list."""

import asyncio

from fastapi import APIRouter, Request
from sqlalchemy import select

from omnikrux.infra import cost
from omnikrux.infra.codegen import live
from omnikrux.infra.cost.needs import ZONE_FEE
from omnikrux.infra.environments import (
    environment_or_404,
    live_definition,
    of_state,
    plan_or_404,
)
from omnikrux.infra.models import Detail, Environment, Resource, SplitMember
from omnikrux.infra.routes import read_detail, save_detail, view

router = APIRouter()
_HELD = ("in_code", "exceptions", "needs_you")
_NOT_PRICED = "type not priced yet"
_SIZED = ("vm", "disk", "database", "load_balancer", "kubernetes")


async def _accounts(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        return {a["id"]: a for a in (await view(request, session)).listed or []}


async def _written(request, session, accounts: dict, environment: Environment) -> list:
    """Each resource of code written from the cloud as (address, definition or None)."""
    members = (
        await session.execute(
            of_state(environment.id, SplitMember, Resource)
            .join(Resource, Resource.id == SplitMember.resource_id)
            .where(SplitMember.status.in_(_HELD))
            .order_by(SplitMember.address)
        )
    ).all()
    unread = [row for _, row in members if await session.get(Detail, row.id) is None]
    await _read_sizes(request.app.state, session, accounts, unread)
    out = []
    for member, row in members:
        address = member.address or row.name
        if row.provider in ("proxmox", "vsphere"):  # nothing is billed, the reason is the line
            out.append((address, {"provider": row.provider, "key": address, "region": row.region}))
            continue
        try:
            found = await live_definition(request, session, row)
        except ValueError:  # a type Build cannot edit
            found = None
        out.append((address, found and found | {"key": address}))
    return out


async def _read_sizes(state, session, accounts: dict, rows: list[Resource]) -> None:
    """A resource nobody opened has no size stored yet: read the ones that have a price."""
    now = state.clock()
    wanted = [
        row for row in rows
        if row.account_id in accounts
        # one the cloud wouldn't give isn't asked for again on every page load
        and not (row.id in state.size_misses and now - state.size_misses[row.id] < cost.KEPT)
        and live.TYPES.get(row.provider, {}).get(
            row.type.lower() if row.provider == "azure" else row.type
        ) in _SIZED
    ]  # fmt: skip
    limit = asyncio.Semaphore(8)

    async def read(row: Resource):
        async with limit:
            return await read_detail(state, accounts[row.account_id], row)

    for row, (found, _) in zip(wanted, await asyncio.gather(*map(read, wanted)), strict=True):
        if found is None:  # its line says the size is not known
            state.size_misses[row.id] = now
        else:
            await save_detail(state, session, row, found)
    await session.commit()


async def _held(request, session, accounts: dict, environment: Environment) -> list | None:
    """What the environment runs now; None when nothing was applied yet."""
    if environment.code:
        return await _written(request, session, accounts, environment)
    if environment.applied is None:
        return None
    return [(d["key"], d) for d in environment.applied]


async def _estimate(state, accounts: dict, held: list) -> tuple[list[dict], list]:
    lines, dates = await cost.estimate(state, accounts, [d for _, d in held if d])
    priced = iter(lines)
    return [next(priced) if d else cost.line(key, reason=_NOT_PRICED) for key, d in held], dates


def _total(lines: list[dict], dates: list) -> dict:
    priced = [x["monthly_usd"] for x in lines if x["monthly_usd"] is not None]
    left = [x for x in lines if x["reason"]]
    nothing = bool(left) and not priced
    return {
        "monthly_usd": None if nothing else sum(priced),
        "unpriced": len(left),
        "of": len(lines),
        "note": ZONE_FEE if any(x["note"] == ZONE_FEE for x in lines) else None,
        "reason": left[0]["reason"] if nothing else None,
        "link": left[0]["link"] if nothing else None,
        "usage_based": any(x["usage_based"] for x in lines),
        "listed_at": min(dates).isoformat() if dates else None,
    }


@router.get("/costs")
async def costs(request: Request) -> dict:
    """Every environment's monthly total, for the landing and the Build list."""
    state = request.app.state
    accounts = await _accounts(request)
    async with state.sessionmaker() as session:
        rows = list(await session.scalars(select(Environment)))
        held = [(row, await _held(request, session, accounts, row)) for row in rows]
    held = [(row, items) for row, items in held if items is not None]
    # one pass over all of them, so a price list that is down is waited for once
    lines, dates = await _estimate(state, accounts, [item for _, items in held for item in items])
    out, start = [], 0
    for row, items in held:
        own = lines[start : start + len(items)]
        start += len(items)
        out.append({"id": row.id, "service": row.service, "name": row.name} | _total(own, dates))
    return {"environments": out}


@router.get("/environments/{environment_id}/cost")
async def environment_cost(environment_id: str, request: Request) -> dict:
    state = request.app.state
    accounts = await _accounts(request)
    async with state.sessionmaker() as session:
        environment = await environment_or_404(session, environment_id)
        held = await _held(request, session, accounts, environment)
    if held is None:
        return {"cost": None}
    lines, dates = await _estimate(state, accounts, held)
    return {"cost": _total(lines, dates) | {"lines": lines}}


@router.get("/plans/{plan_id}/cost")
async def plan_cost(plan_id: str, request: Request) -> dict:
    """The monthly change of each resource the plan names. None once applied: what ran before
    is no longer known."""
    state = request.app.state
    accounts = await _accounts(request)
    async with state.sessionmaker() as session:
        plan, environment = await plan_or_404(session, plan_id)
        if plan.status in ("planning", "applying", "applied"):
            return {"cost": None}
        was = dict(await _held(request, session, accounts, environment) or [])
    will = {} if environment.code else {d["key"]: d for d in plan.definitions}
    before_of, after_of = [], []
    for change in plan.changes:
        key, action = change["key"], change["action"]
        if action in ("update", "replace", "delete") and key in was:
            before_of.append((key, was[key]))
        if action in ("create", "update", "replace"):
            after_of.append((key, will.get(key)))
    old, old_dates = await _estimate(state, accounts, before_of)
    new, new_dates = await _estimate(state, accounts, after_of)
    before = {key: line for (key, _), line in zip(before_of, old, strict=True)}
    after = {key: line for (key, _), line in zip(after_of, new, strict=True)}
    lines = [_changed(c, before.get(c["key"]), after.get(c["key"]), bool(environment.code))
             for c in plan.changes]  # fmt: skip
    return {"cost": _total(lines, old_dates + new_dates) | {"lines": lines}}


def _changed(change: dict, before: dict | None, after: dict | None, written: bool) -> dict:
    """The change one entry of a plan makes to the monthly cost."""
    key, action = change["key"], change["action"]
    if action in ("none", "import"):  # it runs already
        return cost.line(key, 0)
    if written and action != "delete":  # the plan holds no definition of the new resource
        return cost.line(key, reason="a change to written code is not priced yet")
    if action in ("update", "replace", "delete") and before is None:
        return cost.line(key, reason=_NOT_PRICED)
    sides = [side for side in (before, after) if side]
    # the new side says what the resource is billed for; a delete only has the old one
    shown = sides[-1]
    base = {name: shown[name] for name in ("usage_based", "unit", "note", "link")}
    if reason := next((side["reason"] for side in sides if side["reason"]), None):
        return cost.line(key, reason=reason, **base | {"usage_based": False})
    if all(side["monthly_usd"] is None for side in sides):  # billed by use only
        return cost.line(key, **base)
    total = (after["monthly_usd"] or 0) if after else 0.0
    total -= (before["monthly_usd"] or 0) if before else 0.0
    return cost.line(key, total, **base)
