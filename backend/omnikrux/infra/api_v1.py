"""The versioned Cloud API, `/api/infra/v1`, for scripts and the omnikrux provider.

It runs the UI's own route functions behind the UI's own guard (`roles.check`), so a change
through the API is the same plan, apply, delete wait, audit, role and environment scope as a
click. Callers come through the hub with a service token or a signed-in session; there is no
internal caller, so no identity is 401. Plans and History rows written here say "through the
API"; the audit keeps the caller's own actor."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from fastapi.openapi.utils import get_openapi
from pydantic import BaseModel, Field
from sqlalchemy import event, inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.audit.store import actor_of
from omnikrux.infra import environments as env
from omnikrux.infra import routes
from omnikrux.infra.models import Environment, History, Plan
from omnikrux.infra.routes import GUARDS, fail, view

THROUGH_API = ", through the API"


async def db(request: Request, session: routes.Session) -> AsyncIterator[AsyncSession]:
    """The guard's own session, so its read filter holds here. New or re-acted Plan and History
    rows in it say they came through the API."""
    actor = actor_of(request)

    def mark(sync_session, _context, _instances) -> None:
        new = sync_session.new
        for row in [*new, *sync_session.dirty]:
            if not isinstance(row, Plan | History) or row.actor != actor:
                continue
            state = inspect(row).attrs
            # an apply sets the actor it may already hold, but always opens a new record
            applied = isinstance(row, Plan) and any(state.audit_id.history.added)
            if row in new or state.actor.history.has_changes() or applied:
                row.actor = actor + THROUGH_API

    event.listen(session.sync_session, "before_flush", mark)
    yield session


Session = Annotated[AsyncSession, Depends(db)]
router = APIRouter(prefix="/api/infra/v1", tags=["v1"], dependencies=GUARDS)


class AccountOut(BaseModel):
    id: str
    provider: str
    name: str
    state: str  # ok, syncing, failed or never
    updated_at: str | None
    current: bool  # synced within the last 45 minutes without an error
    error: dict | None
    regions: list[str]


class EnvironmentOut(BaseModel):
    id: str
    service: str
    name: str
    region: str | None
    protected: bool
    account_ids: list[str]
    definitions: list[dict]
    version: str  # send it back with a save to refuse one made from an older read
    status: str
    plan_id: str | None
    last_apply_at: str | None
    from_cloud: bool


class EnvironmentChange(BaseModel):
    protected: bool
    confirm_name: str | None = Field(default=None, max_length=100)


class DraftOut(BaseModel):
    code: dict
    problems: list[dict]
    version: str


class PlanOut(BaseModel):
    id: str
    environment_id: str
    status: str  # planning, ready, approval, waiting, applying, applied, failed or cancelled
    changes: list[dict]
    destructive: bool
    needs_name: bool  # applying needs confirm_name: a protected environment loses resources
    apply_at: str | None  # when a confirmed delete starts, after its wait
    error: dict | None
    created_at: str | None


def _confirmed(environment: Environment, given: str | None, what: str) -> None:
    if environment.protected and given != environment.name:
        raise fail(422, "confirm_name", f"Type {environment.name} to confirm: {what}.")


@router.get("/accounts", response_model=list[AccountOut])
async def accounts(request: Request, session: Session) -> list[dict]:
    v = await view(request, session)  # a scoped caller: only accounts holding what it sees
    out = []
    for listed in v.listed:
        row = v.rows.get(listed["id"])
        out.append(
            v.account(listed) | {"regions": [r["region"] for r in row.regions or []] if row else []}
        )
    return out


@router.get("/environments", response_model=list[EnvironmentOut])
async def list_environments(request: Request, session: Session) -> list[dict]:
    rows = await session.scalars(
        select(Environment).order_by(Environment.service, Environment.name)
    )
    gone = await env.gone_counts(session)
    return [await env.environment_out(request, session, row, gone) for row in rows]


@router.post("/environments", status_code=201, response_model=EnvironmentOut)
async def add_environment(body: env.NewEnvironment, request: Request, session: Session) -> dict:
    return await env.add_environment(body, request, session)


@router.get("/environments/{environment_id}", response_model=EnvironmentOut)
async def get_environment(environment_id: str, request: Request, session: Session) -> dict:
    environment = await env.environment_or_404(session, environment_id)
    return await env.environment_out(request, session, environment)


@router.patch("/environments/{environment_id}", response_model=EnvironmentOut)
async def change_environment(
    environment_id: str, body: EnvironmentChange, request: Request, session: Session
) -> dict:
    """Protection on, or off with the environment's name: off, a delete needs no name."""
    environment = await env.environment_or_404(session, environment_id)
    if not body.protected:
        _confirmed(environment, body.confirm_name, "this turns off its protection")
    patch = env.EnvironmentPatch(protected=body.protected)
    return await env.change_environment(environment_id, patch, request, session)


@router.put("/environments/{environment_id}/definitions", response_model=DraftOut)
async def put_definitions(
    environment_id: str, body: env.Definitions, request: Request, session: Session
) -> dict:
    """Saves the draft; nothing reaches a cloud until a plan of it is applied."""
    environment = await env.environment_or_404(session, environment_id)
    sent = [d.model_dump() for d in body.definitions]
    if env.comparable(sent) == env.comparable(environment.definitions):
        return await env.put_definitions(environment_id, body, request, session)
    record = await env.begin(request, "infra_environment_change", "environment",
                             env.label(environment), {"definitions": len(body.definitions)})  # fmt: skip
    try:
        out = await env.put_definitions(environment_id, body, request, session)
    except BaseException:
        await env.finish(request, record, False, "The definitions were not saved.")
        raise
    await env.finish(request, record, True)
    return out


@router.delete("/environments/{environment_id}", status_code=204)
async def remove_environment(
    environment_id: str,
    request: Request,
    session: Session,
    confirm_name: Annotated[str | None, Query(max_length=100)] = None,
) -> None:
    """Only an environment that holds nothing: plan and apply its empty definitions first."""
    environment = await env.environment_or_404(session, environment_id)
    _confirmed(environment, confirm_name, "this removes a protected environment")
    await env.remove_environment(environment_id, request, session)


@router.post("/environments/{environment_id}/plans", status_code=201, response_model=PlanOut)
async def plan_environment(environment_id: str, request: Request, session: Session) -> dict:
    return await env.plan_environment(environment_id, request, session)


@router.get("/plans/{plan_id}", response_model=PlanOut)
async def get_plan(plan_id: str, request: Request, session: Session) -> dict:
    return await env.get_plan(plan_id, request, session)


@router.post("/plans/{plan_id}/apply", response_model=PlanOut)
async def apply_plan(
    plan_id: str, request: Request, session: Session, body: env.Confirm | None = None
) -> dict:
    """Applies exactly this plan. A destructive one waits 10 minutes first, and on a protected
    environment needs `confirm_name`."""
    return await env.apply_plan(plan_id, body or env.Confirm(), request, session)


@router.post("/plans/{plan_id}/cancel", response_model=PlanOut)
async def cancel_plan(plan_id: str, request: Request, session: Session) -> dict:
    return await env.cancel_plan(plan_id, request, session)


@router.get("/openapi.json", include_in_schema=False)
async def openapi() -> dict:
    return get_openapi(title="OmniKrux Cloud API", version="1", routes=router.routes)
