"""Write the code: start a run for accepted states, follow and cancel it, answer the guided
questions, and adopt one resource through the same pipeline (`codify.py` does the work)."""

import uuid

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from omnikrux.audit.store import actor_of
from omnikrux.infra.codify import CHOICES
from omnikrux.infra.engine.runs import Busy
from omnikrux.infra.environments import RUN_GOING
from omnikrux.infra.models import (
    CodifyRun,
    Environment,
    Question,
    Resource,
    Secret,
    SplitMember,
    SplitState,
)
from omnikrux.infra.routes import Session, fail, iso

router = APIRouter()
TWO_STATES = "This resource fits more than one state. Pick its home."
LEFT_OUT = "Leave this resource out of the code"


class Start(BaseModel):
    state_ids: list[str] = Field(min_length=1, max_length=1000)


class Answer(BaseModel):
    choice: str = Field(max_length=100)
    secret_id: str | None = Field(default=None, max_length=100)
    reason: str | None = Field(default=None, max_length=500)


class AdoptOne(BaseModel):
    resource_id: str = Field(max_length=300)
    state_id: str = Field(max_length=100)


def run_out(row: CodifyRun) -> dict:
    return {
        "id": row.id, "status": row.status, "cancel": row.cancel, "states": row.states,
        "planned_at": iso(row.planned_at), "created_at": iso(row.created_at),
        "finished_at": iso(row.finished_at),
    }  # fmt: skip


async def _accepted(session, state_ids) -> list[SplitState]:
    states = []
    for state_id in dict.fromkeys(state_ids):
        found = await session.get(SplitState, state_id)
        if found is None:
            raise fail(404, "not_found", "This state is no longer in the split.")
        if found.environment_id is None:
            raise fail(409, "not_accepted", f"Accept {found.name} first.")
        environment = await session.get(Environment, found.environment_id)
        if environment is None:
            raise fail(404, "not_found", f"The environment of {found.name} is gone.")
        if environment.definitions:
            raise fail(409, "has_definitions", f"{found.name} is built from definitions in "
                       "Build, so its code isn't written from the cloud.")  # fmt: skip
        states.append(found)
    return states


async def _two_states(request: Request, session, account_ids: set[str]) -> None:
    """A question for each resource with no clear home, among the accepted states it could join."""
    homes: dict[str, list[SplitState]] = {}
    for s in await session.scalars(
        select(SplitState)
        .where(SplitState.account_id.in_(account_ids), SplitState.environment_id.is_not(None))
        .order_by(SplitState.name)
    ):
        homes.setdefault(s.account_id, []).append(s)
    asked = set(await session.scalars(
        select(Question.resource_id).where(Question.kind == "two_states", Question.answer.is_(None))
    ))  # fmt: skip
    for member in await session.scalars(
        select(SplitMember).where(
            SplitMember.state_id == "no_clear_home", SplitMember.account_id.in_(account_ids)
        )
    ):
        states = homes.get(member.account_id) or []
        if member.resource_id in asked or not states:
            continue
        named = [s.id for s in states if s.name in member.why]
        choices = [s.id for s in states] + ["leave_out"]
        session.add(Question(
            id=uuid.uuid4().hex, state_id="no_clear_home", resource_id=member.resource_id,
            kind="two_states", path=None, label="State", message=TWO_STATES, choices=choices,
            suggested=(named or choices)[0], created_at=request.app.state.clock(),
        ))  # fmt: skip


@router.post("/codify", status_code=202)
async def start(body: Start, request: Request, session: Session) -> dict:
    async with request.app.state.splitter.lock:
        states = await _accepted(session, body.state_ids)
        await _two_states(request, session, {s.account_id for s in states})
        await session.commit()
        try:
            row = await request.app.state.codify.begin(states, actor_of(request))
        except Busy:
            raise fail(409, "run_going", RUN_GOING) from None
    return run_out(row)


@router.get("/codify")
async def latest(session: Session) -> dict:
    row = await session.scalar(select(CodifyRun).order_by(CodifyRun.created_at.desc()).limit(1))
    return {"run": run_out(row) if row else None}


async def _run_or_404(session, run_id: str) -> CodifyRun:
    row = await session.get(CodifyRun, run_id)
    if row is None:
        raise fail(404, "not_found", "This run is gone.")
    return row


@router.get("/codify/{run_id}")
async def get_run(run_id: str, session: Session) -> dict:
    return run_out(await _run_or_404(session, run_id))


@router.post("/codify/{run_id}/cancel")
async def cancel(run_id: str, request: Request, session: Session) -> dict:
    """Stops after the step each state is on; what was done is kept."""
    row = await _run_or_404(session, run_id)
    if row.status == "running":
        row.cancel = True
        await session.commit()
        request.app.state.codify.cancel(run_id)
    return run_out(row)


async def _labels(session, questions) -> dict[str, str]:
    ids = {c for q in questions if q.kind == "two_states" for c in q.choices}
    names = dict((await session.execute(
        select(SplitState.id, SplitState.name).where(SplitState.id.in_(ids))
    )).all())  # fmt: skip
    return CHOICES | {"leave_out": LEFT_OUT} | names


NEEDS = {"secret": "secret", "ignore": "reason"}  # what a choice sends along with it


def question_out(q: Question, row: Resource | None, labels: dict, secrets: list) -> dict:
    return {
        "id": q.id, "state_id": q.state_id, "resource_id": q.resource_id,
        "name": row.name if row else None, "type": row.type if row else None,
        "kind": q.kind, "path": q.path, "label": q.label, "message": q.message,
        "choices": [{"id": c, "label": labels.get(c, c), "needs": NEEDS.get(c)}
                    for c in q.choices],
        "suggested": q.suggested, "created_at": iso(q.created_at),
        "secrets": secrets if "secret" in q.choices else [],
    }  # fmt: skip


@router.get("/questions")
async def questions(
    session: Session, state_id: str | None = Query(default=None, max_length=100)
) -> list[dict]:
    """The open questions, oldest first; answered ones are kept for the next runs."""
    query = (
        select(Question, Resource)
        .outerjoin(Resource, Resource.id == Question.resource_id)
        .where(Question.answer.is_(None))
        .order_by(Question.created_at, Question.id)
    )
    if state_id:
        query = query.where(Question.state_id == state_id)
    rows = (await session.execute(query)).all()
    labels = await _labels(session, [q for q, _ in rows])
    secrets = [
        {"id": i, "name": f"{service}/{name} {variable}"}
        for i, service, name, variable in await session.execute(
            select(Secret.id, Environment.service, Environment.name, Secret.variable)
            .join(Environment, Environment.id == Secret.environment_id)
            .order_by(Environment.service, Environment.name, Secret.variable)
        )
    ]
    return [question_out(q, row, labels, secrets) for q, row in rows]


@router.post("/questions/{question_id}")
async def answer(question_id: str, body: Answer, request: Request, session: Session) -> dict:
    """Saves the answer and writes that state's code again with it."""
    codify = request.app.state.codify
    async with request.app.state.splitter.lock:
        q = await session.get(Question, question_id)
        if q is None or q.answer is not None:
            raise fail(404, "not_found", "This question was answered or is gone.")
        if body.choice not in q.choices:
            raise fail(422, "invalid", "Pick one of the answers offered.")
        reason = (body.reason or "").strip() or None
        if body.choice == "secret" and (
            not body.secret_id or await session.get(Secret, body.secret_id) is None
        ):
            raise fail(422, "invalid", "Pick an OmniKrux secret.")
        if body.choice == "ignore" and not reason:
            raise fail(422, "invalid", "Say why this value stays out of the code.")
        member = await session.get(SplitMember, q.resource_id)
        if member is None:
            raise fail(404, "not_found", "This resource is no longer in the split.")
        state = await session.get(SplitState, member.state_id)
        q.answer = {"choice": body.choice, "secret_id": body.secret_id, "reason": reason}
        q.answered_at = request.app.state.clock()
        if body.choice == "leave_out" or q.kind == "two_states":
            member.state_id = "left_out" if body.choice == "leave_out" else body.choice
            member.status, member.why, member.sure = "not_yet", "Moved by you", True
            await session.execute(delete(Question).where(
                Question.resource_id == q.resource_id, Question.answer.is_(None)
            ))  # fmt: skip
            state = await session.get(SplitState, member.state_id)
        await session.flush()
        still = await session.scalar(select(Question.id).where(
            Question.resource_id == q.resource_id, Question.answer.is_(None)
        ).limit(1))  # fmt: skip
        if still is None and member.status == "needs_you":
            member.status = "not_yet"
        await session.commit()
        run = None
        if state is not None and state.environment_id and member.status == "not_yet":
            try:
                run = run_out(await codify.begin([state], actor_of(request)))
            except Busy:  # a run is going there: once it ends, the state is written again
                codify.again.add(state.id)
    return {"answered": question_id, "run": run}


@router.post("/codify/adopt", status_code=202)
async def adopt_one(body: AdoptOne, request: Request, session: Session) -> dict:
    """One resource joins an accepted state and that state's code is written again."""
    async with request.app.state.splitter.lock:
        [state] = await _accepted(session, [body.state_id])
        member = await session.get(SplitMember, body.resource_id)
        row = await session.get(Resource, body.resource_id)
        if member is None or row is None:
            raise fail(
                404, "not_found", "This resource isn't in the split. Scan and propose again."
            )
        if member.status != "not_yet" or row.ownership != "codable":
            raise fail(409, "in_code", "It is already in code in an environment and stays there.")
        if member.account_id != state.account_id:
            raise fail(422, "other_account", "A state holds one account's resources only.")
        if state.environment_id in request.app.state.runs.busy:
            raise fail(409, "run_going", RUN_GOING)
        member.state_id, member.why, member.sure = state.id, "Adopted by you", True
        await session.execute(delete(Question).where(
            Question.resource_id == member.resource_id, Question.answer.is_(None)
        ))  # fmt: skip
        await session.commit()
        try:
            run = await request.app.state.codify.begin([state], actor_of(request))
        except Busy:
            raise fail(409, "run_going", RUN_GOING) from None
    return run_out(run)
