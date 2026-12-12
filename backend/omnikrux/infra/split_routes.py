"""The split into states: the proposal job, its review and accept (which creates the
environments). Nothing here reads or changes a cloud; it works on the local copy."""

import asyncio
import hashlib
import logging
import re
import uuid
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError

from omnikrux.infra import catalog, rules, search, split
from omnikrux.infra.environments import begin, finish, remove_environment
from omnikrux.infra.models import (
    Account,
    CodifyRun,
    Environment,
    Group,
    Plan,
    Properties,
    Question,
    Resource,
    Split,
    SplitMember,
    SplitState,
    utc,
)
from omnikrux.infra.routes import Session, View, fail, iso, view

PAGE = 100
BUCKETS = ("no_clear_home", "left_out")
IN_PLAY = ("codable", "omnikrux")  # made by the cloud and owned elsewhere are never in a state
WRITTEN = ("in_code", "exceptions")
EDITED = "edited by you"  # the reason that keeps a state through the next proposal
MOVED = "Moved by you"
_FOLLOW = re.compile(r"\d+ follow links")

log = logging.getLogger(__name__)
router = APIRouter(prefix="/split")


class Job:
    """The one proposal run, and the lock that keeps two edits of the split apart."""

    def __init__(self) -> None:
        self.task: asyncio.Task | None = None
        self.progress: dict | None = None
        self.lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()


def splittable_ids(v: View) -> set[str]:
    return {a["id"] for a in v.listed if a["provider"] in split.SPLITTABLE}


async def _fingerprint(session, ids: set[str]) -> str:
    """Changes only when what can be in a state changes, so the 15 minute sync of an
    unchanged account does not put the proposal out of date."""
    rows = await session.execute(
        select(Resource.id)
        .where(Resource.account_id.in_(ids), Resource.ownership.in_(IN_PLAY))
        .order_by(Resource.id)
    )
    return hashlib.sha256(repr(rows.scalars().all()).encode()).hexdigest()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def environment_name(state: SplitState) -> tuple[str, str]:
    """The (service, environment) an accepted state becomes in Build."""
    name = state.name
    tagged = state.service and state.environment
    if tagged and name.startswith(f"{state.service}-{state.environment}"):
        return state.service, name[len(state.service) + 1 :]
    if name.startswith("foundation-"):
        return "foundation", name.removeprefix("foundation-")
    head, _, tail = name.rpartition("-")
    if head and (tail in rules.DEV_ORDER or rules.protected(tail)):
        return head, tail
    return name, "default"


# ---------------------------------------------------------------- the proposal


async def _states_of_account(session, state, account: dict, taken: set, several: bool) -> tuple:
    """Proposes one account's states: (kept state ids, new states, new members, replaced ids).
    Only reads. Accepted states, the states the user changed, and what the user left out or moved
    to No clear home stay as they are."""
    rows = list(await session.scalars(
        select(Resource).where(Resource.account_id == account["id"],
                               Resource.ownership.in_(IN_PLAY))
    ))  # fmt: skip
    items = [split.Item(r.id, r.native_id, r.name, r.type, r.region, r.service, r.environment,
                        (r.cells or {}).get("resource_group")
                        or (r.cells or {}).get("project")
                        or (r.cells or {}).get("compartment")
                        or (r.cells or {}).get("folder"))
             for r in rows]  # fmt: skip
    docs = dict(
        (await session.execute(
            select(Properties.resource_id, Properties.doc)
            .where(Properties.account_id == account["id"])
        )).all()
    )  # fmt: skip
    existing = list(await session.scalars(
        select(SplitState).where(SplitState.account_id == account["id"])
    ))  # fmt: skip
    members = list(await session.scalars(
        select(SplitMember).where(SplitMember.account_id == account["id"])
    ))  # fmt: skip
    environments = {e.id: e for e in await session.scalars(select(Environment))}
    here = {r.id: r for r in rows}
    alive = {m.state_id for m in members if m.resource_id in here}
    kept = {
        s.id: s
        for s in existing
        if s.environment_id is not None or (EDITED in s.reasons and s.id in alive)
    }
    of_env = {s.environment_id or s.id: s for s in kept.values()}
    yours = {s.id for s in kept.values() if s.environment_id is None}
    fixed: dict[str, tuple] = {}
    known: set[str] = set()  # the rows that stay as they are
    replaced: list[str] = []  # the user's rows Build has taken over meanwhile
    for m in members:
        moved = m.state_id == "no_clear_home" and m.why == MOVED
        if m.state_id == "left_out":
            fixed[m.resource_id] = split.LEFT_OUT
        elif moved or m.state_id in kept:
            row = here.get(m.resource_id)
            if (moved or m.state_id in yours) and row and row.environment_id in environments:
                replaced.append(m.resource_id)
                continue
            known.add(m.resource_id)
            if moved:
                fixed[m.resource_id] = split.NO_HOME
            else:
                s = kept[m.state_id]
                fixed[m.resource_id] = ("env", s.environment_id or s.id)
    for r in rows:
        if r.id not in fixed and r.environment_id in environments:
            fixed[r.id] = ("env", r.environment_id)
    labels = {i: f"{e.service}-{e.name}" for i, e in environments.items()}
    labels |= {i: kept[i].name for i in yours}
    foundations = {e.id for e in environments.values() if e.service == "foundation"} | {
        s.environment_id or s.id for s in kept.values() if s.kind == "foundation"
    }
    parents = {r.id: r.parent_id for r in rows}

    def decide() -> dict:
        uses = split.links(items, docs)
        for rid, parent in parents.items():
            if parent in parents:  # a node group needs its cluster
                uses[rid].add(parent)
        return split.propose(items, uses, fixed, labels, foundations, yours)

    placed = await asyncio.to_thread(decide)  # off the loop: thousands of documents

    homes: dict[tuple, list[str]] = defaultdict(list)
    for rid, p in placed.items():
        homes[p.home].append(rid)
    regions: Counter = Counter()  # how many regions each service/env or foundation has
    for home in homes:
        if home[0] in ("service", "foundation"):
            regions[home[:-1]] += 1

    new_states, new_members, placing = [], [], []
    final: dict[tuple, str] = {}  # each new state's home to its name, for the whys
    now = state.clock()
    owned = {r.id for r in rows if r.ownership == "omnikrux"}
    types = {r.id: r.type for r in rows}
    for home, ids in sorted(homes.items(), key=lambda h: (-len(h[1]), repr(h[0]))):
        if home == split.LEFT_OUT:
            state_id = "left_out"
        elif home == split.NO_HOME:
            state_id = "no_clear_home"
        elif home[0] == "env" and home[1] in of_env:
            state_id = of_env[home[1]].id
        else:
            row = SplitState(id=uuid.uuid4().hex, account_id=account["id"], created_at=now)
            if home[0] == "env":  # an environment Build already has: proposed as it is
                env = environments[home[1]]
                row.kind = "foundation" if env.service == "foundation" else "service"
                row.service, row.environment = env.service, env.name
                row.environment_id, row.name = env.id, f"{env.service}-{env.name}"
                row.reasons = [f"Already in environment {env.service}/{env.name}"]
            else:
                row.kind = home[0]
                base = split.label(home, labels)
                region = home[-1]
                if region and regions[home[:-1]] > 1:
                    base = f"{base}-{region}"
                if home[0] == "service":
                    row.service, row.environment = home[1], home[2]
                    reasons = [f"tag service={home[1]}"]
                    reasons += [f"tag env={home[2]}"] if home[2] else []
                    reasons += [  # the advice is the state panel's
                        f"more of {s.name} (accepted)"
                        for s in kept.values()
                        if s.environment_id and (s.service, s.environment) == (home[1], home[2])
                    ]
                else:
                    shared = any(placed[i].why.startswith("Shared") for i in ids)
                    reasons = ["shared by several states"] if shared else []
                    reasons += [f"{home[1]} resources"]
                    reasons += ["global"] if home[1] != "network" else []
                row.reasons = reasons + ([f"region {region}"] if region else [])
                row.name = _free_name(row, base[:90], account["name"], several, taken)
            taken.add(row.name.lower())
            new_states.append(row)
            final[home] = row.name
            state_id = row.id
        placing += [(rid, state_id, home) for rid in ids]

    def name_of(home: tuple) -> str:
        # a global member moved to its service's biggest region names the state it joined
        same = (n for h, n in final.items() if h[0] == "service" and h[:3] == home[:3])
        return final.get(home) or next(same, None) or split.label(home, labels)

    for rid, state_id, home in placing:
        if home == split.LEFT_OUT or rid in known:
            continue  # kept rows stay as they are
        p = placed[rid]
        built = home[0] == "env" and home[1] not in yours
        why = "Already in this environment" if built else p.said(name_of)
        new_members.append({
            "resource_id": rid, "account_id": account["id"], "state_id": state_id,
            "why": why, "sure": p.sure, "type": types[rid],
            "status": "in_code" if rid in owned else "not_yet",
        })  # fmt: skip

    return list(kept), new_states, new_members, replaced


async def _write(
    session, account_id: str, kept: list, new_states: list, new_members: list, replaced: list
) -> None:
    await session.execute(
        delete(SplitMember).where(
            SplitMember.account_id == account_id,
            SplitMember.state_id.not_in([*kept, "left_out"]),
            ~((SplitMember.state_id == "no_clear_home") & (SplitMember.why == MOVED)),
        )
    )
    if replaced:
        await session.execute(delete(SplitMember).where(SplitMember.resource_id.in_(replaced)))
    await session.execute(
        delete(SplitState).where(
            SplitState.account_id == account_id,
            SplitState.environment_id.is_(None),
            SplitState.id.not_in(kept),
        )
    )
    session.add_all(new_states)
    if new_members:
        await session.execute(insert(SplitMember), new_members)


def _free_name(row: SplitState, base: str, account: str, several: bool, taken: set) -> str:
    """No two states, and no state and another environment, share a name (whatever the case)."""
    candidates = [base, *([f"{base}-{_slug(account)}"[:96]] if several else [])]
    number = 2
    while True:
        for name in candidates:
            row.name = name
            if not {name.lower(), "/".join(environment_name(row)).lower()} & taken:
                return name
        candidates, number = [f"{base}-{number}"], number + 1


async def run(state, v: View) -> None:
    job: Job = state.splitter
    accounts = [a for a in v.listed if a["provider"] in split.SPLITTABLE]
    try:
        async with state.sessionmaker() as session:
            ids = {a["id"] for a in accounts}
            fingerprint = await _fingerprint(session, ids)
            read = [utc(v.rows[i].updated_at) for i in ids if i in v.rows and v.rows[i].updated_at]
            taken: set[str] = set()
            for env in await session.scalars(select(Environment)):
                taken.add(f"{env.service}/{env.name}".lower())
            for s in await session.scalars(select(SplitState)):
                if s.environment_id or EDITED in s.reasons:
                    taken |= {s.name.lower(), "/".join(environment_name(s)).lower()}
            decided = []
            for number, account in enumerate(accounts):
                job.progress = {"step": f"Splitting {account['name']}",
                                "done": number, "total": len(accounts)}  # fmt: skip
                found = await _states_of_account(session, state, account, taken, len(accounts) > 1)
                decided.append((account["id"], found))
            # written only now, so the database's one write lock is held briefly
            await session.commit()
            for account_id, found in decided:
                await _write(session, account_id, *found)
            row = await session.get(Split, 1)
            row.status, row.error = "ready", None
            row.made_at, row.scan_read_at = state.clock(), min(read, default=None)
            row.fingerprint = fingerprint
            await session.commit()
    except Exception:  # said in words; the old proposal stays
        log.exception("The split proposal failed")
        async with state.sessionmaker() as session:
            row = await session.get(Split, 1)
            row.status = "failed"
            row.error = {
                "code": "split_failed",
                "message": "The split could not be made. Try again.",
            }
            await session.commit()


# ---------------------------------------------------------------- reads


async def _gone(session, column, *where) -> dict[str, int]:
    """Members whose resource the last scan no longer found, counted by `column` of their state.
    An account not scanned yet says nothing about what is gone."""
    rows = await session.execute(
        select(column, func.count())
        .select_from(SplitMember)
        .join(SplitState, SplitState.id == SplitMember.state_id)
        .join(Account, Account.id == SplitMember.account_id)
        .outerjoin(Resource, Resource.id == SplitMember.resource_id)
        .where(Resource.id.is_(None), Account.updated_at.is_not(None),
               SplitState.environment_id.is_not(None), *where)
        .group_by(column)
    )  # fmt: skip
    return dict(rows.all())


async def gone_by_environment(session) -> dict[str, int]:
    """Environment id to how many resources its code holds that no longer exist."""
    return await _gone(session, SplitState.environment_id, SplitMember.status.in_(WRITTEN))


async def _summary(request: Request, session) -> dict:
    job: Job = request.app.state.splitter
    v = await view(request, session)
    ids = splittable_ids(v)
    row = await session.get(Split, 1)
    status = row.status if row else "none"
    error = row.error if row else None
    if status == "running" and not job.running:  # OmniKrux restarted in the middle
        status = "failed"
        error = {"code": "interrupted", "message": "The split was interrupted. Propose again."}
    stale = row and row.fingerprint and row.fingerprint != await _fingerprint(session, ids)
    if status != "running" and stale:
        status = "out_of_date"
    members = (
        await session.execute(
            select(SplitMember.state_id, Resource.region, SplitMember.sure, func.count())
            .join(Resource, Resource.id == SplitMember.resource_id)
            .where(SplitMember.account_id.in_(ids))
            .group_by(SplitMember.state_id, Resource.region, SplitMember.sure)
        )
    ).all()
    linked = Counter(dict((await session.execute(
        select(SplitMember.state_id, func.count())
        .where(SplitMember.account_id.in_(ids), ~SplitMember.why.startswith("Tag "),
               SplitMember.why != MOVED)
        .group_by(SplitMember.state_id)
    )).all()))  # fmt: skip
    count, unsure, regions = Counter(), Counter(), defaultdict(set)
    for state_id, region, sure, n in members:
        count[state_id] += n
        unsure[state_id] += 0 if sure else n
        regions[state_id].add(region or "global")
    states = await session.scalars(
        select(SplitState).where(SplitState.account_id.in_(ids)).order_by(SplitState.name)
    )
    gone = await _gone(session, SplitState.id)
    out = []
    for s in states:
        if not count[s.id] and s.environment_id is None:
            continue
        over = [f"over {split.CAP}: split by type"] if count[s.id] > split.CAP else []
        # counted from today's members, never stored: moves and splits change it (older
        # proposals stored one)
        reasons = [r for r in s.reasons if not _FOLLOW.fullmatch(r)]
        if s.kind == "service" and s.environment_id is None and linked[s.id]:
            tags = sum(r.startswith("tag ") for r in reasons)
            reasons[tags:tags] = [f"{linked[s.id]} follow links"]
        service, environment = environment_name(s)
        out.append({
            "id": s.id, "name": s.name, "kind": s.kind, "regions": sorted(regions[s.id]),
            "count": count[s.id], "sure": "less_sure" if unsure[s.id] * 5 > count[s.id] else "sure",
            "reasons": reasons + over, "accepted": s.environment_id is not None,
            "environment_name": f"{service}/{environment}",
            "environment_id": s.environment_id, "account_id": s.account_id,
            "account": v.names.get(s.account_id, ""), "gone": gone.get(s.id, 0),
        })  # fmt: skip
    return {
        "status": status,
        "scan_read_at": iso(row.scan_read_at) if row else None,
        "made_at": iso(row.made_at) if row else None,
        "states": out,
        "no_clear_home": count["no_clear_home"],
        "left_out": count["left_out"],
        "progress": job.progress if status == "running" else None,
        "error": error if status == "failed" else None,
    }


@router.get("")
async def get_split(request: Request, session: Session) -> dict:
    return await _summary(request, session)


@router.post("", status_code=202)
async def start_split(request: Request, session: Session) -> dict:
    state = request.app.state
    job: Job = state.splitter
    v = await view(request, session, fresh=True)
    ids = splittable_ids(v)
    async with job.lock:
        if not job.running:
            if not any(v.rows.get(i) and v.rows[i].updated_at for i in ids):
                raise fail(409, "no_scan", "Scan a supported cloud account first.")
            any_of_it = await session.scalar(
                select(Resource.id).where(Resource.account_id.in_(ids),
                                          Resource.ownership.in_(IN_PLAY)).limit(1)
            )  # fmt: skip
            if any_of_it is None:
                raise fail(409, "nothing_to_split",
                           "Everything found was made by the cloud or is owned by another tool.")  # fmt: skip
            row = await session.get(Split, 1) or Split(id=1)
            row.status = "running"
            session.add(row)
            await session.commit()
            job.progress = {"step": "Starting", "done": 0, "total": len(ids)}
            job.task = asyncio.create_task(run(state, v))
    return await _summary(request, session)


def _member_filter(state_id: str, ids: set[str], type_: str | None, q: str):
    where = (SplitMember.state_id == state_id) & SplitMember.account_id.in_(ids)
    if type_:
        where &= Resource.type == type_
    return where & search.where(q, None, set(), set()) if q else where


@router.get("/states/{state_id}/members")
async def members(
    state_id: str,
    request: Request,
    session: Session,
    q: str = Query(default="", max_length=500),
    type: str | None = Query(default=None, max_length=200),
    page: int = Query(default=1, ge=1, le=10_000),
) -> list[dict]:
    ids = splittable_ids(await view(request, session))
    if state_id not in BUCKETS:
        await _state_or_404(session, state_id)
    rows = await session.execute(
        select(SplitMember, Resource.name, Resource.type, Resource.native_id, Resource.region)
        .join(Resource, Resource.id == SplitMember.resource_id)
        .where(_member_filter(state_id, ids, type, q))
        .order_by(SplitMember.sure, Resource.type, Resource.name, Resource.id)
        .offset((page - 1) * PAGE)
        .limit(PAGE)
    )
    return [
        {"resource_id": m.resource_id, "name": name, "type": type_,
         "category": catalog.category(type_), "why": m.why,
         "sure": "sure" if m.sure else "less_sure", "status": m.status,
         "exception_reason": m.exception_reason, "native_id": native_id, "region": region}
        for m, name, type_, native_id, region in rows
    ]  # fmt: skip


# ---------------------------------------------------------------- review


def state_name():
    return Field(min_length=1, max_length=90, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$")


class Rename(BaseModel):
    name: str = state_name()


class Merge(BaseModel):
    state_ids: list[str] = Field(min_length=2, max_length=200)
    name: str = state_name()


class SplitBy(BaseModel):
    by: Literal["type"]


class GroupOf(BaseModel):
    """Everything the members list shows for this state with this filter."""

    state_id: str = Field(max_length=100)
    type: str | None = Field(default=None, max_length=200)
    q: str = Field(default="", max_length=500)


class Move(BaseModel):
    resource_ids: list[str] | None = Field(default=None, max_length=5000)
    group: GroupOf | None = None
    to: str = Field(max_length=100)
    new_name: str | None = Field(  # with to="new": a proposed state is made for them
        default=None, min_length=1, max_length=90, pattern=r"^[a-z0-9]+(-[a-z0-9]+)*$"
    )


class Accept(BaseModel):
    state_ids: list[str] | None = Field(default=None, max_length=1000)
    all: bool = False


@asynccontextmanager
async def _editing(request: Request, session):
    """One change at a time, never while proposing, never on a proposal the scan left behind."""
    job: Job = request.app.state.splitter
    async with job.lock:
        if job.running:
            raise fail(409, "split_running", "The split is being proposed. Wait for it to finish.")
        ids = splittable_ids(await view(request, session))
        row = await session.get(Split, 1)
        if row and row.fingerprint and row.fingerprint != await _fingerprint(session, ids):
            raise fail(409, "out_of_date", "A newer scan found changes. Propose again.")
        yield ids


async def _state_or_404(session, state_id: str) -> SplitState:
    found = await session.get(SplitState, state_id)
    if found is None:
        raise fail(404, "not_found", "This state is no longer in the split.")
    return found


async def _open_state(session, state_id: str) -> SplitState:
    found = await _state_or_404(session, state_id)
    if found.environment_id is not None:
        raise fail(409, "accepted", f"{found.name} is an environment now. Change it in Build.")
    return found


async def _name_free(session, state: SplitState, but: set[str]) -> None:
    """`state.name` must be no other state's, and no environment's."""
    clash = await session.scalar(
        select(SplitState.id).where(
            func.lower(SplitState.name) == state.name.lower(), SplitState.id.not_in(but)
        )
    )
    service, name = environment_name(state)
    env = await session.scalar(
        select(Environment.id).where(
            func.lower(Environment.service) == service.lower(),
            func.lower(Environment.name) == name.lower(),
        )
    )
    if clash is not None or env is not None:
        raise fail(409, "name_taken", f"The name {state.name} is already used.")


async def _renamed(session, account_id: str, names: dict[str, str]) -> None:
    """The members' whys name states by name: they follow a rename or merge."""
    names = {old: new for old, new in names.items() if old != new}
    if not names:
        return
    said = re.compile(r"(?<![\w=-])(" + "|".join(map(re.escape, names)) + r")(?![\w-])")
    for member in await session.scalars(
        select(SplitMember).where(SplitMember.account_id == account_id)
    ):
        if said.search(member.why or "") and not member.why.startswith("Part of network "):
            member.why = said.sub(lambda m: names[m.group(1)], member.why)


def _edited(state: SplitState) -> None:
    state.reasons = list(dict.fromkeys([*state.reasons, EDITED]))


@router.patch("/states/{state_id}")
async def rename(state_id: str, body: Rename, request: Request, session: Session) -> dict:
    async with _editing(request, session):
        found = await _open_state(session, state_id)
        await _renamed(session, found.account_id, {found.name: body.name})
        found.name = body.name
        _edited(found)
        with session.no_autoflush:
            await _name_free(session, found, {found.id})
        await session.commit()
        return await _summary(request, session)


@router.post("/merge")
async def merge(body: Merge, request: Request, session: Session) -> dict:
    async with _editing(request, session):
        wanted = list(dict.fromkeys(body.state_ids))
        states = [await _open_state(session, i) for i in wanted]
        if len(states) < 2:
            raise fail(422, "invalid", "Pick two states or more to merge.")
        if len({s.account_id for s in states}) > 1:
            raise fail(422, "other_account", "A state holds one account's resources only.")
        keep, rest = states[0], states[1:]
        await _renamed(session, keep.account_id, {s.name: body.name for s in states})
        keep.name = body.name
        if any(s.kind == "service" for s in states):
            keep.kind = "service"
        keep.reasons = list(dict.fromkeys(r for s in states for r in s.reasons))
        _edited(keep)
        with session.no_autoflush:
            await _name_free(session, keep, set(wanted))
        await session.execute(
            update(SplitMember)
            .where(SplitMember.state_id.in_([s.id for s in rest]))
            .values(state_id=keep.id)
        )
        for gone in rest:
            await session.delete(gone)
        await session.commit()
        return await _summary(request, session)


@router.post("/states/{state_id}/split")
async def split_state(state_id: str, body: SplitBy, request: Request, session: Session) -> dict:
    async with _editing(request, session):
        found = await _open_state(session, state_id)
        groups: dict[str, list[str]] = defaultdict(list)
        rows = await session.execute(
            select(SplitMember.resource_id, SplitMember.type)
            .where(SplitMember.state_id == state_id)
        )  # fmt: skip
        for resource_id, type_ in rows:
            groups[split.part(type_)].append(resource_id)
        if len(groups) < 2:
            raise fail(
                409, "one_type", "Everything here is of one category: there is nothing to split."
            )
        for part, ids in sorted(groups.items()):
            new = SplitState(
                id=uuid.uuid4().hex, account_id=found.account_id, kind=found.kind,
                service=found.service, environment=found.environment,
                name=f"{found.name[:90]}-{part}", reasons=[*found.reasons, f"{part} only"],
                created_at=request.app.state.clock(),
            )  # fmt: skip
            _edited(new)
            await _name_free(session, new, {found.id})
            session.add(new)
            await session.execute(
                update(SplitMember).where(SplitMember.resource_id.in_(ids)).values(state_id=new.id)
            )
        await session.delete(found)
        await session.commit()
        return await _summary(request, session)


@router.post("/move")
async def move(body: Move, request: Request, session: Session) -> dict:
    if (body.resource_ids is None) == (body.group is None):
        raise fail(422, "invalid", "Say which resources to move, or which group.")
    async with _editing(request, session) as ids:
        if body.to == "new":
            if body.new_name is None:
                raise fail(422, "invalid", "Give the new state a name.")
            target = None
        else:
            target = None if body.to in BUCKETS else await _state_or_404(session, body.to)
        if body.group is not None:
            g = body.group
            where = _member_filter(g.state_id, ids, g.type, g.q)
        else:
            where = SplitMember.resource_id.in_(body.resource_ids) & SplitMember.account_id.in_(ids)
        rows = (
            await session.execute(
                select(SplitMember, Resource.ownership)
                .join(Resource, Resource.id == SplitMember.resource_id)
                .where(where)
            )
        ).all()
        if not rows or (body.resource_ids and len(rows) < len(set(body.resource_ids))):
            raise fail(404, "not_found", "Some of these resources are no longer in the split.")
        accepted = set(await session.scalars(
            select(SplitState.id).where(SplitState.environment_id.is_not(None))
        ))  # fmt: skip
        if body.to in accepted or any(m.state_id in accepted for m, _ in rows):
            raise fail(409, "accepted", "That state is an environment now. Change it in Build.")
        for member, ownership in rows:
            if ownership == "omnikrux" or member.status != "not_yet":
                raise fail(
                    409, "in_code", "It is already in code in an environment and stays there."
                )
            if target is not None and member.account_id != target.account_id:
                raise fail(422, "other_account", "A state holds one account's resources only.")
        if body.to == "new":
            if len({m.account_id for m, _ in rows}) > 1:
                raise fail(422, "other_account", "A state holds one account's resources only.")
            old = await session.get(SplitState, rows[0][0].state_id)
            target = SplitState(
                id=uuid.uuid4().hex, account_id=rows[0][0].account_id, kind="service",
                name=body.new_name, reasons=[], created_at=request.app.state.clock(),
                service=old.service if old else None,
                environment=old.environment if old else None,
            )  # fmt: skip
            with session.no_autoflush:
                await _name_free(session, target, set())
            session.add(target)
            body.to = target.id
        for member, _ in rows:
            member.state_id, member.why, member.sure = body.to, MOVED, True
        if target is not None:
            _edited(target)
        # the user picked its home: a "which state" question about it is answered
        await session.execute(delete(Question).where(
            Question.resource_id.in_([m.resource_id for m, _ in rows]),
            Question.answer.is_(None),
        ))  # fmt: skip
        await session.flush()
        await session.execute(
            delete(SplitState).where(
                SplitState.environment_id.is_(None),
                SplitState.id.not_in(select(SplitMember.state_id)),
            )
        )
        await session.commit()
        return await _summary(request, session)


@router.post("/states/{state_id}/undo")
async def undo_accept(state_id: str, request: Request, session: Session) -> dict:
    """An accepted state goes back to proposed: Build's Remove environment, which refuses once
    anything was applied."""
    async with _editing(request, session):
        found = await _state_or_404(session, state_id)
        if found.environment_id is None:
            raise fail(409, "not_accepted", f"{found.name} is not accepted.")
        environment = await session.get(Environment, found.environment_id)
        if environment is not None and (environment.code or environment.last_apply_at):
            raise fail(409, "applied", f"{found.name} has code or was applied. Remove it in Build.")
        await remove_environment(found.environment_id, request, session)
        return await _summary(request, session)


@router.post("/accept")
async def accept(body: Accept, request: Request, session: Session) -> dict:
    """Each accepted state becomes an environment in Build, with no definitions yet."""
    if body.all == bool(body.state_ids):
        raise fail(422, "invalid", "Say which states to accept, or all of them.")
    async with _editing(request, session) as ids:
        open_ = select(SplitState).where(
            SplitState.account_id.in_(ids), SplitState.environment_id.is_(None)
        )
        if body.all:
            states = list(await session.scalars(open_.order_by(SplitState.name)))
        else:
            found = [await _state_or_404(session, i) for i in dict.fromkeys(body.state_ids)]
            states = [s for s in found if s.environment_id is None]
        planned = {}  # (service, name) to the state; every name is checked before anything is made
        for s in states:
            await _name_free(session, s, {s.id})
            key = environment_name(s)
            if key in planned:
                raise fail(409, "name_taken", f"Two states would both be {'/'.join(key)}.")
            planned[key] = s
        records = []
        try:
            for service, name in planned:  # all recorded first: no audit, nothing changes
                records.append(await begin(request, "infra_environment_add", "environment",
                                           f"{service}/{name}", {"from": "split"}))  # fmt: skip
            for (service, name), s in planned.items():
                places = (
                    await session.execute(
                        select(Resource.region, Resource.environment)
                        .join(SplitMember, SplitMember.resource_id == Resource.id)
                        .where(SplitMember.state_id == s.id)
                        .distinct()
                    )
                ).all()
                regions = {r for r, _ in places if r}
                # prod resources keep their protection whatever the state was renamed to
                protected = rules.protected(name) or any(
                    rules.protected(e or "") for _, e in places
                )
                environment = Environment(
                    id=uuid.uuid4().hex, service=service, name=name,
                    region=regions.pop() if len(regions) == 1 else None,
                    protected=protected, account_ids=[s.account_id], definitions=[],
                    created_at=request.app.state.clock(),
                )  # fmt: skip
                tags = (s.service, s.environment or "")  # the group's key, whatever the name
                group = await session.get(Group, tags) if s.service else None
                if group is not None and group.status == "suggested":
                    group.status = "adopted"  # Build stops suggesting what is now a state
                    environment.adopted_from = {"service": tags[0], "environment": tags[1]}
                session.add(environment)
                s.environment_id = environment.id
            await session.commit()
        except IntegrityError:
            await session.rollback()
            for record in records:
                await finish(request, record, False, "A name was taken.")
            raise fail(409, "name_taken", "One of these names was just taken.") from None
        except BaseException:
            for record in records:
                await finish(request, record, False, "The states were not accepted.")
            raise
        for record in records:
            await finish(request, record, True)
        return await _summary(request, session)


# ---------------------------------------------------------------- the home bar


async def code_counts(session, v: View) -> dict:
    """The resources by where they stand on the way into code; the parts add up to total."""
    ids = splittable_ids(v)
    # Needs you is exactly what the open questions hold back, so the bar and the list agree
    asked = (
        select(Question.id)
        .where(Question.resource_id == Resource.id, Question.answer.is_(None))
        .exists()
    )
    left = func.coalesce(SplitMember.state_id == "left_out", False)
    rows = await session.execute(
        select(Resource.ownership, SplitMember.status, asked, left, func.count())
        .outerjoin(SplitMember, SplitMember.resource_id == Resource.id)
        .where(Resource.account_id.in_(ids))
        .group_by(Resource.ownership, SplitMember.status, asked, left)
    )
    out = dict.fromkeys(
        ("in_code", "exceptions", "needs_you", "cloud_made", "elsewhere", "left_out", "not_yet"),
        0,
    )
    for ownership, status, held, left_out, n in rows:
        if held:
            out["needs_you"] += n
        elif ownership in ("cloud_made", "elsewhere"):
            out[ownership] += n
        elif ownership == "omnikrux":
            out["in_code"] += n
        elif left_out:
            out["left_out"] += n
        else:
            out[status if status in out and status != "needs_you" else "not_yet"] += n
    planned = await session.scalar(
        select(func.max(Plan.created_at))
        .join(Environment, Environment.id == Plan.environment_id)
        .where(Plan.status.in_(("ready", "applied")))
    )
    written = await session.scalar(select(func.max(CodifyRun.planned_at)))
    planned = max(filter(None, (utc(planned), utc(written))), default=None)
    states = {}
    for name, *where in (
        ("states_to_review", SplitState.environment_id.is_(None)),
        ("states_to_write", SplitState.environment_id.is_not(None),
         SplitMember.status == "not_yet"),
    ):  # fmt: skip
        states[name] = await session.scalar(
            select(func.count(SplitMember.state_id.distinct()))
            .join(SplitState, SplitState.id == SplitMember.state_id)
            .join(Resource, Resource.id == SplitMember.resource_id)
            .where(SplitMember.account_id.in_(ids), *where)
        )
    return out | states | {"total": sum(out.values()), "planned_at": iso(planned)}


async def forget_accounts(session, ids: set[str]) -> None:
    """Accepted states and their members stay: they are environments with code, and rejoin when
    the same account is added again."""
    accepted = select(SplitState.id).where(SplitState.environment_id.is_not(None))
    await session.execute(
        delete(SplitMember).where(
            SplitMember.account_id.in_(ids), SplitMember.state_id.not_in(accepted)
        )
    )
    await session.execute(
        delete(SplitState).where(
            SplitState.account_id.in_(ids), SplitState.environment_id.is_(None)
        )
    )
    if await session.scalar(select(Account.id).limit(1)) is None:
        await session.execute(delete(Split))
