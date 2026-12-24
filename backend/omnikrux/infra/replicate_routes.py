"""Copy an environment, rebuild it, move it to another cloud. Each ends in a plan the user
reviews; the plan and apply pipeline is the one Build already has. Secrets are never copied:
the new environment's plan makes its own."""

import uuid

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from omnikrux.infra import replicate, rules
from omnikrux.infra.engine.runs import Busy
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.infra.environments import (
    CHANGED,
    KEY,
    account_providers,
    begin,
    definitions_version,
    environment_or_404,
    environment_out,
    finish,
    label,
    live_definition,
    make_plan,
    managed_ids,
    of_state,
    plan_out,
    problems_of,
    saving,
    state_of,
    unread_regions,
    vanished,
)
from omnikrux.infra.models import Account, Environment, Resource, SplitMember
from omnikrux.infra.routes import Session, fail, view
from omnikrux.security.identity import identity_of, require, scopes

router = APIRouter()


class Target(BaseModel):
    account_id: str = Field(min_length=1, max_length=200)
    region: str = Field(min_length=1, max_length=100)


class CopyBody(Target):
    service: str | None = Field(default=None, pattern=KEY, max_length=63)
    name: str = Field(pattern=KEY, max_length=63)
    overrides: dict[str, dict[str, str | int | float | bool]] = Field(default_factory=dict)


class RebuildBody(BaseModel):
    account_id: str | None = Field(default=None, max_length=200)
    region: str | None = Field(default=None, max_length=100)
    overrides: dict[str, dict[str, str | int | float | bool]] = Field(default_factory=dict)


async def target_of(request: Request, session, body: Target) -> dict:
    """The target account and region, checked before anything is made."""
    account = await session.get(Account, body.account_id)
    listed = await view(request, session, fresh=True)
    if account is None or body.account_id not in listed.ids:
        raise fail(404, "not_found", "This cloud account is gone.")
    name = listed.names.get(account.id, account.name)
    if account.error or body.account_id in listed.failing:
        raise fail(422, "account_failing",
                   f"The login of {name} is failing, so nothing can be planned there. "
                   "Fix it in Cloud settings.")  # fmt: skip
    try:
        await request.app.state.runs.writers({account.id: account.provider})
    except TofuFailed as exc:
        raise fail(422, "no_write_access", exc.message) from None
    regions = {r["region"] for r in account.regions or []}
    if regions and body.region not in regions:
        raise fail(422, "invalid", f"{name} has no region {body.region}.")
    return {"account_id": account.id, "provider": account.provider, "region": body.region}


async def source_of(request: Request, session, environment: Environment) -> tuple[list, list]:
    """Its definitions; a written environment's come from the resources it holds, and what has
    no neutral type is listed as not carried over."""
    if not environment.code:
        return environment.definitions, []
    rows = await session.execute(
        of_state(environment.id, SplitMember, Resource)
        .join(Resource, Resource.id == SplitMember.resource_id)
        .where(SplitMember.status.in_(("in_code", "exceptions", "needs_you")))
        .order_by(Resource.name, Resource.id)
    )
    found, left, seen = [], [], set()
    for _, row in rows:
        try:
            made = await live_definition(request, session, row)
        except ValueError as exc:
            left.append({"key": row.name, "what": row.type, "reason": str(exc)})
            continue
        if made["key"] in seen:
            made["key"] = f"{made['key']}-{len(seen)}"[:40]
        made["adopted_from"] = row.id  # its native settings belong to the original
        seen.add(made["key"])
        found.append(made)
    return found, left


def tidy(clone: replicate.Clone, left: list) -> dict:
    return {"fields": clone.fields, "not_carried": [*left, *clone.not_carried],
            "unresolved": [f"{f['key']}: {f['label']}" for f in clone.unresolved]}  # fmt: skip


async def prepared(environment_id: str, body: CopyBody, request: Request, session):
    environment = await environment_or_404(session, environment_id)
    service = body.service or environment.service
    taken = await session.scalar(
        select(Environment.id).where(Environment.service == service, Environment.name == body.name)
    )
    if taken is not None:
        raise fail(409, "name_taken", f"An environment named {body.name} already exists.")
    target = await target_of(request, session, body)
    definitions, left = await source_of(request, session, environment)
    if not definitions:
        raise fail(422, "empty", "There is nothing in this environment to copy.")
    try:
        made = replicate.convert(definitions, target, body.overrides)
    except ValueError as exc:
        raise fail(422, "invalid", str(exc)) from None
    return environment, service, target, made, left


@router.post("/environments/{environment_id}/copy/preview")
async def preview_copy(
    environment_id: str, body: CopyBody, request: Request, session: Session
) -> dict:
    """What a copy would be, before it makes anything."""
    environment, _, target, made, left = await prepared(environment_id, body, request, session)
    accounts = await account_providers(session)
    problems = [] if made.unresolved else problems_of(request, made.definitions, accounts)
    moving = {d["provider"] for d in environment.definitions or []} != {target["provider"]}
    return tidy(made, left) | {"problems": problems, "moving": moving and not environment.code}


@router.post("/environments/{environment_id}/copy", status_code=201)
async def copy_environment(
    environment_id: str, body: CopyBody, request: Request, session: Session
) -> dict:
    if not scopes(identity_of(request), "infra", "operator").all:
        require(request, "infra", "operator")  # a new environment belongs to the whole app
    source, service, target, made, left = await prepared(environment_id, body, request, session)
    if made.unresolved:
        first = made.unresolved[0]
        raise fail(422, "pick_needed",
                   f"Pick a value for {first['label']} of {first['key']}: "
                   "there is no equivalent to carry over.")  # fmt: skip
    return await create_from(request, session, service, body.name, target, made.definitions,
                             [*left, *made.not_carried],
                             {"copied_from": label(source)})  # fmt: skip


async def create_from(request, session, service, name, target, definitions, not_carried, details):
    """A new, unprotected-unless-prod environment from definitions, and its plan when nothing
    stops one. Shared by Copy and Use template."""
    record = await begin(request, "infra_environment_add", "environment",
                         f"{service}/{name}",
                         details | {"cloud": target["provider"],
                                    "region": target["region"]})  # fmt: skip
    environment = Environment(
        id=uuid.uuid4().hex,
        service=service,
        name=name,
        region=target["region"],
        protected=rules.protected(name),
        account_ids=[target["account_id"]],
        definitions=definitions,
        created_at=request.app.state.clock(),
    )
    session.add(environment)
    try:
        await session.commit()
    except IntegrityError:
        await finish(request, record, False, "The name was taken.")
        raise fail(409, "name_taken", f"An environment named {name} already exists.") from None
    await finish(request, record, True)
    plan, problems = None, problems_of(request, definitions, await account_providers(session))
    if not problems:
        try:
            plan = plan_out(await make_plan(request, session, environment), environment)
        except HTTPException as exc:  # the translator found something the check did not
            problems = [{"key": None, "field": None, "message": exc.detail["message"]}]
        except Busy:  # cannot happen for a new environment; the user can plan from Build
            pass
    return {"environment": await environment_out(request, session, environment),
            "plan": plan, "problems": problems, "not_carried": not_carried}  # fmt: skip


async def elsewhere(request, session, environment, body: RebuildBody):
    """The target and the converted definitions for a rebuild in another region or account."""
    provider = next((d["provider"] for d in environment.definitions), "")
    account_id = body.account_id or next(
        (d["account_id"] for d in environment.definitions if d["provider"] == provider), ""
    )
    own = {*environment.account_ids}
    own |= {d["account_id"] for d in [*environment.definitions, *(environment.applied or [])]}
    if body.account_id and body.account_id not in own:
        require(request, "infra", "operator")  # another account's login: the whole app's
    target = await target_of(
        request,
        session,
        Target(account_id=account_id, region=body.region or environment.region or "-"),
    )
    try:
        return target, replicate.convert(environment.definitions, target, body.overrides)
    except ValueError as exc:
        raise fail(422, "invalid", str(exc)) from None


@router.post("/environments/{environment_id}/rebuild/preview")
async def rebuild_preview(
    environment_id: str, body: RebuildBody, request: Request, session: Session
):
    environment = await environment_or_404(session, environment_id)
    if environment.code:
        raise fail(409, "in_code", "This environment's code was written from the cloud. "
                   "Plan it again to bring back what is gone.")  # fmt: skip
    _, made = await elsewhere(request, session, environment, body)
    return tidy(made, [])


async def still_there(session, environment: Environment) -> str:
    """Why a move cannot start: what runs, and the places the scan did not read."""
    unread = await unread_regions(session, environment)
    held = {(d["account_id"], d.get("region")) for d in environment.applied or []}
    regions = sorted({f"{r}: {why}" for (a, r), why in unread.items() if (a, r) in held})
    text = "Part of this environment still runs where it is. Use Copy to build it somewhere else."
    if regions:
        text = (
            "Some places were not read, so what is in them is not known to be gone ("
            + "; ".join(regions)
            + "). Fix the scan, or use Copy to build it somewhere else."
        )
    return text


def _moves(environment: Environment, body: RebuildBody) -> bool:
    return bool(body.region and body.region != environment.region) or bool(
        body.account_id and body.account_id not in environment.account_ids
    )


@router.post("/environments/{environment_id}/rebuild", status_code=201)
async def rebuild(
    environment_id: str, body: RebuildBody, request: Request, session: Session
) -> dict:
    """A plan of creates for what the environment's definitions describe. Same place: only
    what is gone from the cloud (the state is kept). Another region: everything, the state
    starts over, and what runs in the old place is left as it is."""
    environment = await environment_or_404(session, environment_id)
    if environment.code:
        raise fail(409, "in_code", "This environment's code was written from the cloud. "
                   "Plan it again to bring back what is gone.")  # fmt: skip
    runs = request.app.state.runs
    moving = _moves(environment, body)
    seen = definitions_version(environment.definitions)
    gone = await vanished(request, session, environment)
    if not gone:
        raise fail(409, "nothing_gone", "Nothing it made is gone from the cloud, so there is "
                   "nothing to rebuild.")  # fmt: skip
    everything = set(gone) == set(managed_ids(state_of(request, environment)))
    if moving and not everything:
        raise fail(409, "still_there", await still_there(session, environment))
    if moving:
        target, made = await elsewhere(request, session, environment, body)
        if made.unresolved:
            first = made.unresolved[0]
            raise fail(422, "pick_needed", f"Pick a value for {first['label']} of {first['key']}.")
    if everything:
        # Everything is gone: start from an empty state so the plan is creates only.
        try:
            runs.claim(environment.id)
        except Busy:
            raise fail(409, "run_going", "A change is running or waiting in this environment. "
                       "Wait for it or cancel it.") from None  # fmt: skip
        try:
            # checked again now that nothing else can run
            session.info.pop("native_index", None)  # a sync may have brought a row back
            if set(await vanished(request, session, environment)) != set(
                managed_ids(state_of(request, environment))
            ):
                raise fail(409, "still_there", "Something it made is back. Look again.")
            where = target["region"] if moving else environment.region
            record = await begin(request, "infra_environment_change", "environment",
                                 label(environment), {"rebuild": where})  # fmt: skip
            try:
                async with saving(environment.id):  # the look, the writes and the commit in one
                    await session.refresh(environment)
                    if moving and definitions_version(environment.definitions) != seen:
                        raise fail(409, "changed", CHANGED)
                    if moving:
                        environment.definitions = made.definitions
                        environment.account_ids = [target["account_id"]]
                        environment.region = target["region"]
                    environment.state, environment.applied = None, None
                    environment.last_apply_at = None
                    await session.commit()
            except BaseException:
                await finish(request, record, False, "It was not rebuilt.")
                raise
            await finish(request, record, True)
        finally:
            runs.release(environment.id)
    try:
        plan = await make_plan(request, session, environment)
    except Busy:
        raise fail(
            409,
            "run_going",
            "A change is running or waiting in this environment. Wait for it or cancel it.",
        ) from None
    return {"environment": await environment_out(request, session, environment),
            "plan": plan_out(plan, environment)}  # fmt: skip
