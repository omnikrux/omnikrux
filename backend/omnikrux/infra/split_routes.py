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
from omnikrux.infra.environments import begin, finish, name_field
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


def aws_ids(v: View) -> set[str]:
    return {a["id"] for a in v.listed if a["provider"] == "aws"}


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


async def _states_of_account(session, state, account: dict, taken: set) -> tuple:
    """Proposes one account's states: (kept state ids, new states, new members). Only reads.
    Accepted states and what the user left out stay as they are."""
    # shortcut: renames and moves in states not yet accepted are made again from the signals,
    # keep them across proposals if people lose review work to this
    rows = list(await session.scalars(
        select(Resource).where(Resource.account_id == account["id"],
                               Resource.ownership.in_(IN_PLAY))
    ))  # fmt: skip
    items = [split.Item(r.id, r.native_id, r.name, r.type, r.region, r.service, r.environment)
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
    kept = {s.id: s for s in existing if s.environment_id is not None}
    members = list(await session.scalars(
        select(SplitMember).where(SplitMember.account_id == account["id"])
    ))  # fmt: skip
    environments = {e.id: e for e in await session.scalars(select(Environment))}
    of_env = {s.environment_id: s for s in kept.values()}
    fixed: dict[str, tuple] = {}
    for m in members:
        if m.state_id == "left_out":
            fixed[m.resource_id] = split.LEFT_OUT
        elif m.state_id in kept:
            fixed[m.resource_id] = ("env", kept[m.state_id].environment_id)
    for r in rows:
        if r.id not in fixed and r.environment_id in environments:
            fixed[r.id] = ("env", r.environment_id)
    labels = {i: f"{e.service}-{e.name}" for i, e in environments.items()}
    parents = {r.id: r.parent_id for r in rows}

    def decide() -> dict:
        uses = split.links(items, docs)
        for rid, parent in parents.items():
            if parent in parents:  # a node group needs its cluster
                uses[rid].add(parent)
        return split.propose(items, uses, fixed, labels)

    placed = await asyncio.to_thread(decide)  # off the loop: thousands of documents

    known = {m.resource_id for m in members if m.state_id in kept}  # the rows that stay
    homes: dict[tuple, list[str]] = defaultdict(list)
    for rid, p in placed.items():
        homes[p.home].append(rid)
    regions: Counter = Counter()  # how many regions each service/env or foundation has
    for home in homes:
        if home[0] in ("service", "foundation"):
            regions[home[:-1]] += 1

    new_states, new_members = [], []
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
                    linked = sum(not placed[i].why.startswith("Tag ") for i in ids)
                    reasons += [f"{linked} follow links"] if linked else []
                else:
                    shared = any(placed[i].why.startswith("Shared") for i in ids)
                    reasons = ["shared by several states"] if shared else []
                    reasons += [f"{home[1]} resources"]
                    reasons += ["global"] if home[1] != "network" else []
                row.reasons = reasons + ([f"region {region}"] if region else [])
                row.name = _free_name(row, base[:90], account["name"], taken)
            taken.add(row.name)
            new_states.append(row)
            state_id = row.id
        for rid in ids:
            if home == split.LEFT_OUT or (rid in known and home[0] == "env"):
                continue  # kept rows stay as they are
            p = placed[rid]
            why = "Already in this environment" if home[0] == "env" else p.why
            new_members.append({
                "resource_id": rid, "account_id": account["id"], "state_id": state_id,
                "why": why, "sure": p.sure, "type": types[rid],
                "status": "in_code" if rid in owned else "not_yet",
            })  # fmt: skip

    return list(kept), new_states, new_members


async def _write(session, account_id: str, kept: list, new_states: list, new_members: list) -> None:
    await session.execute(
        delete(SplitMember).where(
            SplitMember.account_id == account_id,
            SplitMember.state_id.not_in([*kept, "left_out"]),
        )
    )
    await session.execute(
        delete(SplitState).where(
            SplitState.account_id == account_id, SplitState.environment_id.is_(None)
        )
    )
    session.add_all(new_states)
    if new_members:
        await session.execute(insert(SplitMember), new_members)


def _free_name(row: SplitState, base: str, account: str, taken: set) -> str:
    """No two states, and no state and another environment, share a name."""
    candidates = [base, f"{base}-{_slug(account)}"[:96]]
    number = 2
    while True:
        for name in candidates:
            row.name = name
            if name not in taken and "/".join(environment_name(row)) not in taken:
                return name
        candidates, number = [f"{base}-{number}"], number + 1


async def run(state, v: View) -> None:
    job: Job = state.splitter
    accounts = [a for a in v.listed if a["provider"] == "aws"]
    try:
        async with state.sessionmaker() as session:
            ids = {a["id"] for a in accounts}
            fingerprint = await _fingerprint(session, ids)
            read = [utc(v.rows[i].updated_at) for i in ids if i in v.rows and v.rows[i].updated_at]
            taken: set[str] = set()
            for env in await session.scalars(select(Environment)):
                taken |= {f"{env.service}/{env.name}"}
            for s in await session.scalars(
                select(SplitState).where(SplitState.environment_id.is_not(None))
            ):
                taken.add(s.name)
            decided = []
            for number, account in enumerate(accounts):
                job.progress = {"step": f"Splitting {account['name']}",
                                "done": number, "total": len(accounts)}  # fmt: skip
                found = await _states_of_account(session, state, account, taken)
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


async def _summary(request: Request, session) -> dict:
    job: Job = request.app.state.splitter
    v = await view(request, session)
    ids = aws_ids(v)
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
    count, unsure, regions = Counter(), Counter(), defaultdict(set)
    for state_id, region, sure, n in members:
        count[state_id] += n
        unsure[state_id] += 0 if sure else n
        regions[state_id].add(region or "global")
    states = await session.scalars(
        select(SplitState).where(SplitState.account_id.in_(ids)).order_by(SplitState.name)
    )
    out = []
    for s in states:
        if not count[s.id]:
            continue
        over = [f"over {split.CAP}: split by type"] if count[s.id] > split.CAP else []
        out.append({
            "id": s.id, "name": s.name, "kind": s.kind, "regions": sorted(regions[s.id]),
            "count": count[s.id], "sure": "less_sure" if unsure[s.id] * 5 > count[s.id] else "sure",
            "reasons": s.reasons + over, "accepted": s.environment_id is not None,
            "environment_id": s.environment_id, "account_id": s.account_id,
            "account": v.names.get(s.account_id, ""),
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
    ids = aws_ids(v)
    async with job.lock:
        if not job.running:
            if not any(v.rows.get(i) and v.rows[i].updated_at for i in ids):
                raise fail(409, "no_scan", "Scan an AWS account first.")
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
    ids = aws_ids(await view(request, session))
    if state_id not in BUCKETS:
        await _state_or_404(session, state_id)
    rows = await session.execute(
        select(SplitMember, Resource.name, Resource.type)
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
         "exception_reason": m.exception_reason}
        for m, name, type_ in rows
    ]  # fmt: skip


# ---------------------------------------------------------------- review


class Rename(BaseModel):
    name: str = name_field()


class Merge(BaseModel):
    state_ids: list[str] = Field(min_length=2, max_length=200)
    name: str = name_field()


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
        ids = aws_ids(await view(request, session))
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
        select(SplitState.id).where(SplitState.name == state.name, SplitState.id.not_in(but))
    )
    service, name = environment_name(state)
    env = await session.scalar(
        select(Environment.id).where(Environment.service == service, Environment.name == name)
    )
    if clash is not None or env is not None:
        raise fail(409, "name_taken", f"The name {state.name} is already used.")


@router.patch("/states/{state_id}")
async def rename(state_id: str, body: Rename, request: Request, session: Session) -> dict:
    async with _editing(request, session):
        found = await _open_state(session, state_id)
        found.name = body.name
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
        keep.name = body.name
        if any(s.kind == "service" for s in states):
            keep.kind = "service"
        keep.reasons = list(dict.fromkeys(r for s in states for r in s.reasons))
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
        for member, _ in rows:
            member.state_id, member.why, member.sure = body.to, "Moved by you", True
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
    """The AWS resources by where they stand on the way into code; the parts add up to total."""
    ids = aws_ids(v)
    # Needs you is exactly what the open questions hold back, so the bar and the list agree
    asked = (
        select(Question.id)
        .where(Question.resource_id == Resource.id, Question.answer.is_(None))
        .exists()
    )
    rows = await session.execute(
        select(Resource.ownership, SplitMember.status, asked, func.count())
        .outerjoin(SplitMember, SplitMember.resource_id == Resource.id)
        .where(Resource.account_id.in_(ids))
        .group_by(Resource.ownership, SplitMember.status, asked)
    )
    out = dict.fromkeys(
        ("in_code", "exceptions", "needs_you", "cloud_made", "elsewhere", "not_yet"), 0
    )
    for ownership, status, held, n in rows:
        if held:
            out["needs_you"] += n
        elif ownership in ("cloud_made", "elsewhere"):
            out[ownership] += n
        elif ownership == "omnikrux":
            out["in_code"] += n
        else:
            out[status if status in out and status != "needs_you" else "not_yet"] += n
    planned = await session.scalar(
        select(func.max(Plan.created_at))
        .join(Environment, Environment.id == Plan.environment_id)
        .where(Plan.status.in_(("ready", "applied")))
    )
    written = await session.scalar(select(func.max(CodifyRun.planned_at)))
    planned = max(filter(None, (utc(planned), utc(written))), default=None)
    return out | {"total": sum(out.values()), "planned_at": iso(planned)}


async def forget_accounts(session, ids: set[str]) -> None:
    for table in (SplitMember, SplitState):
        await session.execute(delete(table).where(table.account_id.in_(ids)))
    if await session.scalar(select(Account.id).limit(1)) is None:
        await session.execute(delete(Split))
