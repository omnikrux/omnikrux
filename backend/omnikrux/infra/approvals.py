"""Compliance mode's second approver for Cloud: with the hub switch on, an apply in a protected
environment by a signed-in person becomes a request on its plan row (status `approval`, the
`approval` column) until a second person with Operator there approves, rejects or it expires.
The routes are with apply and cancel in `environments`; the rules and records are here."""

import asyncio
import logging
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Literal

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from omnikrux.audit.store import SYSTEM_ACTOR, AppAuditEntry, AuditUnavailable, no_audit_message
from omnikrux.infra.engine.runs import Busy
from omnikrux.infra.models import Environment, Plan
from omnikrux.security import compliance
from omnikrux.security.identity import Identity, can, identity_of

log = logging.getLogger(__name__)

REQUEST_TTL = timedelta(hours=24)
SWEEP_SECONDS = 60
WAITING = "Waiting for a second person."
BREAK_GLASS = "break-glass, no second person"
DECIDED = "This request has already been decided."
EXPIRED = "This request expired. Ask again."
ONLY_PEOPLE = "Only a person can approve or reject a production change."
NOT_YOUR_OWN = "A second person must decide: you asked for this change."
ONLY_REQUESTER = "Only the person who asked can withdraw this request."
NO_ACCESS = "The requester no longer has access."
HIDDEN = ("requested_by_id", "requested_as")  # who asked, for the checks only
# The plans a change to the environment makes stale: a request waiting for its second person too.
STALE = ("ready", "approval")
BUSY = "A change is running in this environment. Try again when it ends."


def fail(
    status: int, code: str, message: str
) -> HTTPException:  # as `routes.fail`, which imports us
    return HTTPException(status_code=status, detail={"code": code, "message": message})


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str | None = Field(default=None, max_length=500)


async def mode(request: Request, environment: Environment) -> Literal["wait", "break_glass"] | None:
    """None: apply at once as always. The switch is read from the hub each time (503 when it
    can't answer); a caller without an identity (an internal call) never waits."""
    identity = identity_of(request)
    if (
        identity is None
        or not environment.protected
        or not await compliance.is_on(request.app.state)
    ):
        return None
    return "break_glass" if identity.method == "break_glass" else "wait"


async def asks(request: Request, plan: Plan, environment: Environment) -> bool:
    """Whether applying this ready plan would ask a second person, for the review's wording. A hub
    that can't answer says no here; the apply itself then refuses."""
    if plan.status != "ready" or not environment.protected:
        return False
    try:
        return await mode(request, environment) == "wait"
    except HTTPException:  # the hub can't answer: the apply decides
        return False


def approval_out(
    plan: Plan, environment: Environment | None, identity: Identity | None
) -> dict | None:
    if plan.approval is None:
        return None
    mine = identity is not None and identity.person == plan.approval["requested_by_id"]
    return {
        **{k: v for k, v in plan.approval.items() if k not in HIDDEN},
        "break_glass": plan.approval.get("break_glass", False),
        "mine": mine,
        "can_decide": plan.status == "approval" and may_decide(identity, plan, environment),
    }


def may_decide(identity: Identity | None, plan: Plan, environment: Environment | None) -> bool:
    return (
        identity is not None
        and identity.kind == "user"
        and identity.person != plan.approval["requested_by_id"]
        and identity.actor != plan.actor
        and can(identity, "infra", _needs(environment), environment=environment and environment.id)
    )


def _needs(environment: Environment | None) -> str:
    """The role a change there takes: a state bucket is a state backend (`roles`)."""
    from omnikrux.infra.places import STATE_SERVICE  # here: places imports this module

    return "admin" if environment and environment.service == STATE_SERVICE else "operator"


def decider(
    request: Request, plan: Plan, environment: Environment | None, now: datetime
) -> Identity:
    """The caller, allowed to decide this request now; else 409 (decided, expired) or 403. The
    role on the environment was checked before the route (`roles.OPERATOR_WRITES`)."""
    still_open(plan, now)
    identity = identity_of(request)
    if identity is None or identity.kind != "user":
        raise fail(403, "forbidden", ONLY_PEOPLE)
    if not may_decide(identity, plan, environment):
        raise fail(403, "forbidden", NOT_YOUR_OWN)
    return identity


def requester(plan: Plan) -> Identity | None:
    """Who asked, for the hub to answer with their grants now (a token as itself); None for a
    token's request kept before `requested_as` was: its token id is unknown and token names
    are not unique, so it can't be checked and is never approved."""
    approval = plan.approval
    asked = approval.get("requested_as")
    if asked is None:
        if plan.actor.startswith("token "):
            return None
        asked = {"kind": "user", "id": approval["requested_by_id"], "method": "sso"}
    return Identity(
        asked["kind"], asked["id"], approval["requested_by"], plan.actor, asked["method"]
    )


async def requester_may(state, plan: Plan, environment: Environment) -> bool:
    """The check the requester passed when they asked (their role there), with their grants as
    the hub has them now; 503 when it can't answer."""
    if (asked := requester(plan)) is None:
        return False
    now = await state.person_now(asked)
    return now is not None and can(now, "infra", _needs(environment), environment=environment.id)


def sign_in(who: Identity) -> dict:
    """Said in a decision's records when it came from a break-glass sign-in."""
    return {"approver_sign_in": "break_glass"} if who.method == "break_glass" else {}


def still_open(plan: Plan, now: datetime) -> None:
    if plan.status != "approval" or plan.approval is None:
        raise fail(409, "decided", DECIDED)
    if now >= datetime.fromisoformat(plan.approval["expires_at"]):
        raise fail(409, "expired", EXPIRED)


@contextmanager
def held(runs, environment_id: str):
    """One decision at a time per environment: the same lock an apply takes."""
    try:
        runs.claim(environment_id)
    except Busy:
        raise fail(409, "run_going", BUSY) from None
    try:
        yield
    finally:
        runs.release(environment_id)


async def record(
    state,
    actor: str,
    action,
    name: str,
    details: dict,
    message: str | None = None,
    kind: str = "environment",
):
    """A closed record of a step that is itself the change (a request, a decision); 503 when the
    hub can't write it, and then nothing changes."""
    try:
        rid = await state.audit.begin_app(
            AppAuditEntry(actor, "infra", action, kind, name, details)
        )
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None
    await state.audit.finish(rid, "succeeded", message)


def ask(state, plan: Plan, identity: Identity, requester_reason: str | None) -> None:
    """Makes the plan a request (the caller has written its `change_request` record).
    `requester_reason`: the compliance reason given with the apply, for the approver and the
    apply's record."""
    now = state.clock()
    plan.status = "approval"
    plan.approval = {
        "requested_by": identity.name,
        "requested_by_id": identity.person,  # a token's request is its maker's
        "requested_as": {"kind": identity.kind, "id": identity.id, "method": identity.method},
        "requester_reason": requester_reason,
        "requested_at": now.isoformat(),
        "expires_at": (now + REQUEST_TTL).isoformat(),
        "decision": None,
        "decided_by": None,
        "reason": None,
    }


def decide(
    plan: Plan, decision: str, by: str, reason: str | None, break_glass: bool = False
) -> None:
    plan.approval = plan.approval | {
        "decision": decision,
        "decided_by": by,
        "reason": reason,
        "break_glass": break_glass,
    }
    if decision != "approved":
        plan.status, plan.planfile = "cancelled", None


def review(plan: Plan, decision: str, reason: str | None, by: Identity | None = None) -> dict:
    return {
        "request": plan.id,
        "requester": plan.actor,
        "decision": decision,
        "reason": reason,
        **(sign_in(by) if by else {}),
    }


def reason_of(body: Decision) -> str | None:
    return (body.reason or "").strip() or None


async def expire(state) -> None:
    """Ends the requests past their day: the record first, so a hub that can't write it leaves
    the request for the next sweep."""
    now = state.clock()
    async with state.sessionmaker() as session:
        plans = (await session.scalars(select(Plan).where(Plan.status == "approval"))).all()
        for plan in plans:
            if now < datetime.fromisoformat(plan.approval["expires_at"]):
                continue
            environment = await session.get(Environment, plan.environment_id)
            try:
                state.runs.claim(plan.environment_id)
            except Busy:
                continue
            try:
                await session.refresh(plan)  # it may have been decided before the lock was held
                if plan.status != "approval":
                    continue
                name = f"{environment.service}/{environment.name}"
                await record(
                    state, SYSTEM_ACTOR, "change_review", name, review(plan, "expired", None)
                )
                decide(plan, "expired", "OmniKrux", None)
                await session.commit()
            except Exception:
                log.exception("A change request could not expire; trying again later")
                await session.rollback()
            finally:
                state.runs.release(plan.environment_id)


async def loop(state) -> None:
    while True:
        try:
            await expire(state)
        except Exception:
            log.exception("The change request sweep failed; trying again later")
        await asyncio.sleep(SWEEP_SECONDS)
