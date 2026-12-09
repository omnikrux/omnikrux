"""Write the code: start a run for accepted states, follow and cancel it, answer the guided
questions, and adopt one resource through the same pipeline (`codify.py` does the work)."""

import uuid
from contextlib import suppress

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from omnikrux.audit.store import actor_of
from omnikrux.infra.codegen import imported
from omnikrux.infra.codify import CHOICES
from omnikrux.infra.engine.runs import Busy
from omnikrux.infra.environments import RUN_GOING, begin, finish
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
from omnikrux.infra.split_routes import MOVED, gone_by_environment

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


def _fits(why: str | None) -> list[str]:
    """The states the split found for a resource, likelier first ("Fits a and b; ...")."""
    # shortcut: read back from the why text, store the candidates if labels ever hold " and "
    if not (why or "").startswith("Fits "):
        return []
    return why.removeprefix("Fits ").split(";")[0].split(" and ")


async def _two_states(request: Request, session, account_ids: set[str]) -> None:
    """A question for each resource the split found two or more states for, among those of
    them that are accepted. No clear home without candidates is resolved in Split review."""
    labels: dict[tuple[str, str], list[str]] = {}  # (account, label) to accepted state ids
    for s, e in await session.execute(
        select(SplitState, Environment)
        .join(Environment, Environment.id == SplitState.environment_id)
        .where(SplitState.account_id.in_(account_ids))
        .order_by(SplitState.name)
    ):
        tagged = "-".join(x for x in (s.service, s.environment) if x)
        for name in {tagged, f"{e.service}-{e.name}", s.name}:
            labels.setdefault((s.account_id, name), []).append(s.id)
    names = dict((await session.execute(select(SplitState.id, SplitState.name))).all())
    open_ = {q.resource_id: q for q in await session.scalars(
        select(Question).where(Question.kind == "two_states", Question.answer.is_(None))
    )}  # fmt: skip
    for member in await session.scalars(
        select(SplitMember).where(SplitMember.account_id.in_(account_ids))
    ):
        # a type OmniKrux can't write needs no home
        homeless = member.state_id == "no_clear_home" and imported.tf_type(member.type)
        candidates = list(dict.fromkeys(
            i for name in (_fits(member.why) if homeless else [])
            for i in labels.get((member.account_id, name), [])
        ))  # fmt: skip
        choices = [*candidates, "leave_out"]
        message = f"{TWO_STATES} It has links to {' and '.join(names[i] for i in candidates)}."
        asked = open_.get(member.resource_id)
        stale = asked is not None and (asked.choices, asked.message) != (choices, message)
        if stale:  # out of date: asked again below
            await session.delete(asked)
            asked = None
        if asked is None and candidates:
            session.add(Question(
                id=uuid.uuid4().hex, state_id="no_clear_home", resource_id=member.resource_id,
                kind="two_states", path=None, label="State",
                message=message, choices=choices,
                suggested=choices[0], created_at=request.app.state.clock(),
            ))  # fmt: skip


@router.post("/codify", status_code=202)
async def start(body: Start, request: Request, session: Session) -> dict:
    async with request.app.state.splitter.lock:
        states = await _accepted(session, body.state_ids)
        record = await begin(request, "infra_codify", "codify", "Write the code",
                             {"states": len(states)})  # fmt: skip
        row = None
        try:
            await _two_states(request, session, {s.account_id for s in states})
            await session.commit()
            row = await request.app.state.codify.begin(states, actor_of(request))
        except Busy:
            raise fail(409, "run_going", RUN_GOING) from None
        finally:
            await finish(request, record, row is not None)
    return run_out(row)


@router.get("/codify")
async def latest(session: Session) -> dict:
    """The running run, else the newest, with every accepted state's latest result."""
    # shortcut: reads every run, keep one result per state if there are ever thousands
    runs = list(await session.scalars(select(CodifyRun).order_by(CodifyRun.created_at)))
    if not runs:
        return {"run": None}
    head = next((r for r in reversed(runs) if r.status == "running"), runs[-1])
    accepted = dict((await session.execute(
        select(SplitState.id, SplitState.environment_id)
        .where(SplitState.environment_id.is_not(None))
    )).all())  # fmt: skip
    results = {}
    for run in [*runs, head]:  # later wins; the order is that of first appearance
        for one in run.states:
            if accepted.get(one["state_id"]) == one["environment_id"]:
                results[one["state_id"]] = one
    counts = {
        (state_id, status): n
        for state_id, status, n in await session.execute(
            select(SplitMember.state_id, SplitMember.status, func.count())
            .join(Resource, Resource.id == SplitMember.resource_id)
            .group_by(SplitMember.state_id, SplitMember.status)
        )
    }
    gone = await gone_by_environment(session)
    states = [
        one
        | {k: counts.get((state_id, k), 0) for k in ("in_code", "exceptions", "needs_you")}
        | {"gone": gone.get(one["environment_id"], 0)}
        for state_id, one in results.items()
    ]
    planned = max(filter(None, (r.planned_at for r in runs)), default=None)
    return {"run": run_out(head) | {"states": states, "planned_at": iso(planned)}}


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
        record = await begin(request, "infra_codify_cancel", "codify", "Write the code", {})
        row.cancel = True
        await session.commit()
        request.app.state.codify.cancel(run_id)
        await finish(request, record, True)
    return run_out(row)


async def _labels(session, questions) -> dict[str, str]:
    ids = {c for q in questions if q.kind == "two_states" for c in q.choices}
    names = dict((await session.execute(
        select(SplitState.id, SplitState.name).where(SplitState.id.in_(ids))
    )).all())  # fmt: skip
    return CHOICES | {"leave_out": LEFT_OUT} | names


NEEDS = {"secret": "secret", "ignore": "reason"}  # what a choice sends along with it


def question_out(q: Question, row: Resource | None, labels: dict, secrets: list) -> dict:
    cluster = None
    if row and row.type == "eks:nodegroup" and "nodegroup/" in row.native_id:
        cluster = row.native_id.split("nodegroup/")[1].split("/")[0]
    return {
        "region": row.region if row else None, "cluster": cluster,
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
        row = await session.get(Resource, q.resource_id)
        choice = body.choice
        if q.kind == "two_states" and choice != "leave_out":
            choice = (await _labels(session, [q]))[choice]
        record = await begin(request, "infra_codify_answer", "resource",
                             row.name if row else q.resource_id, {"choice": choice})  # fmt: skip
        q.answer = {"choice": body.choice, "secret_id": body.secret_id, "reason": reason}
        q.answered_at = request.app.state.clock()
        if body.choice == "leave_out" or q.kind == "two_states":
            member.state_id = "left_out" if body.choice == "leave_out" else body.choice
            member.status, member.why, member.sure = "not_yet", MOVED, True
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
        await finish(request, record, True)
        run = None
        if state is not None and state.environment_id and member.status == "not_yet":
            if codify.active:
                codify.queue(state.id)
            else:
                with suppress(Busy):  # a run in Build holds it: Write the code does it later
                    run = run_out(await codify.begin([state], actor_of(request)))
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
        codify = request.app.state.codify
        queued = codify.active and any(
            e["state_id"] == state.id for e in codify.progress[codify.active]
        )
        if state.environment_id in request.app.state.runs.busy and not queued:
            raise fail(409, "run_going", RUN_GOING)
        member.state_id, member.why, member.sure = state.id, "Adopted by you", True
        await session.execute(delete(Question).where(
            Question.resource_id == member.resource_id, Question.answer.is_(None)
        ))  # fmt: skip
        await session.commit()
        if running := codify.active:
            codify.queue(state.id)  # before any await: the run could end during one
            run = await _run_or_404(session, running)
        else:
            try:
                run = await codify.begin([state], actor_of(request))
            except Busy:
                raise fail(409, "run_going", RUN_GOING) from None
    return run_out(run)
