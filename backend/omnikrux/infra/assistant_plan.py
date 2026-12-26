"""Dry-run plan steps for the assistant's Cloud changes (X170): read the accounts again, check for
drift, decide a drift item without touching the cloud, dismiss or reopen a grade finding, and start
a plan for an environment as it is.

Each step runs the checks of the write route it stands for, through the same functions, with the
same role (`roles.OPERATOR_WRITES`), and stores nothing, audits nothing and starts nothing. A
refusal the person can fix is a `blocked` sentence; a missing thing or a missing right is the
route's own error. The person applies through the write route. Nothing here (or in the pack) ever
applies, approves or cancels a plan in a cloud account."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from omnikrux.appkit_plan import answer as _answer
from omnikrux.cloud.http import CloudError
from omnikrux.infra import grade
from omnikrux.infra.decisions import (
    CANT_KEEP,
    IN_CODE,
    covers,
    decision_or_404,
    showing,
    split,
    taken_along,
)
from omnikrux.infra.environments import (
    APPLY_GOING,
    MISSING,
    RUN_GOING,
    account_providers,
    environment_or_404,
    label,
    problems_of,
)
from omnikrux.infra.models import Account, Drift, Environment, ExpectedRule, Plan, Repo
from omnikrux.infra.places import accounts_in
from omnikrux.infra.routes import GUARDS, RefreshIn, Session, fail, iso
from omnikrux.security.identity import require

# its own prefix, included by the app itself: the hub finds a plan step by its full path
router = APIRouter(prefix="/api/infra", dependencies=GUARDS)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _blocked(sentence: str) -> dict:
    return {"blocked": [sentence]}


# -- read the accounts again ------------------------------------------------------------------


@router.post("/refresh/plan")
async def plan_refresh(body: RefreshIn, request: Request, session: Session) -> dict:
    """What `POST /refresh` would start: a read of the accounts, which changes nothing in them."""
    state = request.app.state
    try:
        listed = await state.hub_cloud.accounts(fresh=True)
    except CloudError as exc:
        raise fail(503, "hub_down", exc.message) from None
    if body.account_id is not None:
        listed = [a for a in listed if a["id"] == body.account_id]
        if not listed:
            raise fail(404, "unknown_account", "This cloud account was removed in Settings.")
    free = [a for a in listed if a["id"] not in state.syncer.running]
    if not free:
        return _blocked("Every one of these accounts is being read right now. Wait for it.")
    rows = {r.id: r for r in await session.scalars(select(Account))}
    before = {
        a["name"]: f"read at {iso(rows[a['id']].updated_at)}"
        if a["id"] in rows and rows[a["id"]].updated_at
        else "never read"
        for a in free
    }
    names = ", ".join(a["name"] for a in free)
    return _answer(
        "cloud_refresh",
        f"Read {names} again",
        {"kind": "cloud_accounts", "names": [a["name"] for a in free]},
        before,
        {a["name"]: "being read again" for a in free},
        affects={"reads": len(free), "writes_to_the_cloud": False},
        warnings=[
            "This only reads the account. It changes nothing in the cloud and takes a few minutes.",
            *[
                f"{a['name']} is being read already and is left as it is."
                for a in listed
                if a not in free
            ],
        ],
    )


# -- check for drift --------------------------------------------------------------------------


@router.post("/drift/check/plan")
async def plan_drift_check(request: Request, session: Session) -> dict:
    """What `POST /drift/check` would start: every environment compared with the cloud, read only."""
    state = request.app.state
    if state.drift_round or state.drift_asked or state.runs.checks:
        return _blocked("A check is already running. Wait for it to finish.")
    count = await session.scalar(select(func.count()).select_from(Environment))
    return _answer(
        "cloud_drift_check",
        "Check every environment for drift",
        {"kind": "cloud_environments", "count": count},
        {"check": "not running"},
        {"check": "running"},
        affects={"environments_compared": count, "writes_to_the_cloud": False},
        warnings=[
            "The check only reads the clouds and compares them with Cloud. It changes nothing."
        ],
    )


# -- decide a drift item ----------------------------------------------------------------------


class DecisionIn(_Body):
    choice: Literal["accept", "expect"]  # never put_back: it plans a change to the cloud


@router.post("/drift/decisions/{decision_id}/plan")
async def plan_decision(
    decision_id: str, body: DecisionIn, request: Request, session: Session
) -> dict:
    """What `POST /drift/decisions/{id}` would decide. The cloud is left as it is either way."""
    row, environment = await decision_or_404(session, decision_id)
    if body.choice == "expect":
        require(request, "infra", "operator")
    if row.outcome != "pending" or not showing(environment):
        return _blocked("This change was decided already. Read the list again to see what is left.")
    where = f"{row.key} in {label(environment)}"
    what = f"{row.field} of {where}" if row.field else where
    target = {"kind": "drift_change", "name": what, "environment": label(environment)}
    before = {"decision": "pending"}
    if body.choice == "accept":
        if row.missing:
            return _blocked(MISSING)
        if row.extra or row.sensitive:
            return _blocked(IN_CODE if environment.code else CANT_KEEP)
        if environment.code and environment.id in request.app.state.runs.busy:
            return _blocked(RUN_GOING)
        together = [
            o.id
            for o in (
                await session.scalars(
                    select(Drift).where(
                        Drift.environment_id == environment.id,
                        Drift.key == row.key,
                        Drift.outcome == "pending",
                        Drift.id != row.id,
                    )
                )
            )
            if not (o.missing or o.extra or o.sensitive)
        ]
        others, _ = await taken_along(session, environment, row, together)
        linked = await session.scalar(
            select(func.count())
            .select_from(Repo)
            .where(Repo.account_id.in_(accounts_in(environment)))
        )
        return _answer(
            "cloud_drift_decision",
            f"Keep the cloud's value for {what}",
            target,
            before,
            {"decision": "accepted: the cloud's value is written into the definition or code"},
            apply={"choice": "accept", "together": together},
            affects={"also_taken_along": [o.field for o in others], "writes_to_the_cloud": False},
            warnings=[
                (
                    "This writes what the cloud has now into the environment's definition or code "
                    "and saves it. The cloud is not changed."
                ),
                *(
                    [f"It takes {len(others)} other change(s) of the same resource along."]
                    * bool(others)
                ),
                *(["It is also committed to the linked repo of this account."] * bool(linked)),
            ],
        )
    if row.field is None:
        return _blocked(
            "Only a changed field can be expected. Put the resource back or change the code."
        )
    rule = ExpectedRule(
        provider=row.provider, resource_type=row.resource_type, field=split(row.field)[1]
    )
    pending = await session.scalars(
        select(Drift).where(
            Drift.outcome == "pending",
            Drift.provider == row.provider,
            Drift.resource_type == row.resource_type,
        )
    )
    hidden = sum(covers(rule, d.field) for d in pending)
    name = f"{row.resource_type}.{rule.field}"
    return _answer(
        "cloud_drift_decision",
        f"Expect changes to {name}",
        target,
        before,
        {"decision": f"expected: {hidden} change(s) are hidden"},
        apply={"choice": "expect"},
        affects={"changes_hidden": hidden, "writes_to_the_cloud": False},
        warnings=[
            (
                f"This adds a rule: every change to {name} in every environment is hidden from "
                "the list. Nothing is changed in the cloud."
            )
        ],
    )


# -- grade findings ---------------------------------------------------------------------------


class DismissIn(_Body):
    reason: str = Field(min_length=1, max_length=500)
    until: date | None = None


def _finding_target(f, r) -> dict:
    rule = grade.RULES.get(f.rule)
    return {
        "kind": "grade_finding",
        "name": f"{rule.title if rule else f.rule}: {r.name}",
        "resource": r.name,
    }


@router.post("/grade/findings/{finding_id}/dismiss/plan")
async def plan_dismiss(
    finding_id: str, body: DismissIn, request: Request, session: Session
) -> dict:
    """What `POST /grade/findings/{id}/dismiss` would do."""
    f, r = await grade._finding(request, session, finding_id)
    if (shown := grade.shown_status(f, request.app.state.clock().date())) != "open":
        return _blocked(f"This finding is {shown}; only an open one can be dismissed.")
    target = _finding_target(f, r)
    reason = body.reason.strip()
    if not reason:
        return _blocked("Give a reason for dismissing it.")
    return _answer(
        "cloud_finding_dismiss",
        f"Dismiss {target['name']}",
        target,
        {"status": "open", "reason": None},
        {"status": "dismissed", "reason": reason, "until": body.until and body.until.isoformat()},
        apply={"reason": reason, "until": body.until and body.until.isoformat()},
        warnings=["A dismissed finding leaves the grade. It can be reopened."],
    )


@router.post("/grade/findings/{finding_id}/reopen/plan")
async def plan_reopen(finding_id: str, request: Request, session: Session) -> dict:
    """What `POST /grade/findings/{id}/reopen` would do."""
    f, r = await grade._finding(request, session, finding_id)
    if f.status != "dismissed":
        return _blocked(f"This finding is {f.status}; only a dismissed one can be reopened.")
    target = _finding_target(f, r)
    return _answer(
        "cloud_finding_reopen",
        f"Reopen {target['name']}",
        target,
        {"status": "dismissed", "reason": f.reason},
        {"status": "open", "reason": None},
    )


# -- start a plan -----------------------------------------------------------------------------


@router.post("/environments/{environment_id}/plans/plan")
async def plan_environment_plan(environment_id: str, request: Request, session: Session) -> dict:
    """What `POST /environments/{id}/plans` would start: a plan of the environment as it is.
    It is only a plan; applying it is Cloud's own page, by a person, never the assistant."""
    environment = await environment_or_404(session, environment_id)
    runs = request.app.state.runs
    if environment.id in runs.busy:
        applying = await session.scalar(
            select(Plan.id).where(Plan.environment_id == environment.id, Plan.status == "applying")
        )
        return _blocked(APPLY_GOING if applying else RUN_GOING)
    problems = problems_of(request, environment.definitions, await account_providers(session))
    if problems:
        first = problems[0]
        where = f"{first['key']}: " if first["key"] else ""
        return _blocked(f"Fix the definitions first. {where}{first['message']}")
    newest = await session.scalar(
        select(Plan.status)
        .where(Plan.environment_id == environment.id)
        .order_by(Plan.created_at.desc())
        .limit(1)
    )
    name = label(environment)
    return _answer(
        "cloud_plan_start",
        f"Plan {name} as it is",
        {"kind": "cloud_environment", "name": name, "protected": environment.protected},
        {"newest_plan": newest or "none"},
        {"newest_plan": "planning"},
        affects={"runs": "a plan, read only", "applies_anything": False},
        warnings=[
            (
                "This starts a plan: it reads the cloud and works out what would change. Nothing is "
                "applied. The plan then waits on this environment's page in Cloud, where a person "
                "reviews it and decides."
            ),
            "Any ready plan of this environment that is not applied is replaced by the new one.",
        ],
    )
