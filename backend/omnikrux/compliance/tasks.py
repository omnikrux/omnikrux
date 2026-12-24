"""One task, read and changed (X158). A person reads their own task even when they may not read
the other checks; everyone else with a role on Compliance reads any task. A stranger is told the
task does not exist."""

from datetime import date

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from omnikrux.audit.store import actor_of
from omnikrux.compliance import checks, library, scan
from omnikrux.compliance.isms import a_member, mine_task
from omnikrux.compliance.models import Task
from omnikrux.compliance.router import _guarded, _task, fail, one_writer, refuse_cross_origin
from omnikrux.security.identity import can, identity_of, require
from omnikrux.stamp import check, guard, stamp
from omnikrux.team import backfill, resolve

router = APIRouter(
    prefix="/api/compliance/tasks", dependencies=[Depends(refuse_cross_origin), Depends(a_member)]
)
TITLES = {c.id: c.title for c in library.CONTROLS}


def _version(t: Task) -> str:
    return stamp(t.owner_id, t.owner, t.due)


async def _find(request: Request, task_id: str, session) -> Task:
    who = identity_of(request)
    task = await session.get(Task, task_id)
    if task is not None:
        await backfill(request.app.state, session, [task], "tasks", all_rows=False)
    if task is None or not (can(who, "compliance", "viewer") or mine_task(task, who)):
        raise fail(404, "no_task", "There is no such task.")
    return task


@router.get("/{task_id}")
async def read_task(task_id: str, request: Request) -> dict:
    state = request.app.state
    async with state.sessionmaker() as session:
        task = await _find(request, task_id, session)
        last = await scan.latest(session)
    # what the latest scan says about the issue: gone from it once the check passes
    issue = next(
        (r for r in checks.shown(last.results if last else [], identity_of(request))
         if (r["check"], r["target"]) == (task.check_id, task.target)),
        None,
    )  # fmt: skip
    known = checks.BY_ID.get(task.check_id)
    controls = issue["controls"] if issue else list(known.controls if known else ())
    return {
        "task": _task(task) | {"version": _version(task)},
        "issue": issue and {k: issue[k] for k in ("status", "found", "fix", "attest")},
        "controls": [{"id": c, "title": TITLES.get(c, c)} for c in controls],
    }


class TaskEdit(BaseModel):
    owner_id: str | None = Field(default=None, max_length=64)
    due: date | None = None
    version: str | None = None  # what the form was opened from


@router.patch("/{task_id}", dependencies=[Depends(one_writer)])
async def edit_task(task_id: str, body: TaskEdit, request: Request) -> dict:
    require(request, "compliance", "operator")
    state = request.app.state
    async with guard(f"task:{task_id}"), state.sessionmaker() as session:
        task = await _find(request, task_id, session)
        if task.done_at is not None:
            raise fail(409, "task_done", "A finished task can't be changed.")
        check(body.version, _version(task))
        sent = body.model_fields_set
        if "due" in sent and body.due and body.due != task.due and body.due < state.clock().date():
            raise fail(422, "due_past", "The due date is in the past.")
        owner_id, owner = (
            (await resolve(state.hub, body.owner_id))
            if "owner_id" in sent
            else (task.owner_id, task.owner)
        )

        async def save() -> dict:
            task.owner_id, task.owner = owner_id, owner
            if "due" in sent:
                task.due = body.due
            await session.commit()
            return _task(task) | {"version": _version(task)}

        due = body.due if "due" in sent else task.due
        details = {"check": task.check_id, "owner": owner, "due": due and due.isoformat()}
        return await _guarded(
            scan.audited(state, actor_of(request), "compliance_task_edit", "task", task.title, details, save)
        )  # fmt: skip
