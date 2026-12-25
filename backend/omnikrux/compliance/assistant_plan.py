"""Dry-run plan steps for the assistant's changes to Compliance (X171): a scan, tasks, accepted
risks, records and policy drafts.

Each step runs the checks of the write route it stands for, through the same functions, and
stores nothing, audits nothing and sends nothing. What cannot be done comes back as `blocked`,
every problem named at once. The person applies through the write route. Never offered: attesting,
reminding (it sends messages), publishing a policy, reviews, evidence, deleting, audit periods
(they set how long records are kept) and anything about who may do what."""

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from omnikrux import team
from omnikrux.appkit_plan import answer
from omnikrux.compliance import isms, library, scan, tasks
from omnikrux.compliance.models import Policy, Record, Risk, Task
from omnikrux.compliance.router import RISK_DAYS, TaskIn, _issue, _task, fail
from omnikrux.compliance.router import router as base
from omnikrux.security.identity import require
from omnikrux.stamp import check, stamp

router = APIRouter(prefix="/api/compliance", dependencies=base.dependencies)
TITLES = {c.id: c.title for c in library.CONTROLS}
BY_HAND = {"audit-period"}


def _blocked(*sentences: str) -> dict:
    return {"blocked": list(sentences)}


async def _try(problems: list[str], work) -> Any:
    """The result of `work`, or None with the write route's own sentence added to `problems`."""
    try:
        return await work
    except HTTPException as exc:
        detail = exc.detail
        problems.append(detail["message"] if isinstance(detail, dict) else str(detail))
        return None


async def _call(fn, *args):
    return fn(*args)


def _day(value: date | None) -> str | None:
    return value.isoformat() if value else None


async def _person(state, owner_id: str | None, problems: list[str]):
    """(id, name) of the person: the name is what the review shows."""
    return await _try(problems, team.resolve(state.hub, owner_id)) or (None, None)


# -- scan ---------------------------------------------------------------------------------------


@router.post("/scans/plan")
async def plan_scan(request: Request) -> dict:
    """What `POST /scans` would start."""
    if request.app.state.writing.locked():
        return _blocked("A scan or another change is running now. Try again in a moment.")
    return answer(
        "scan_start",
        "Run a compliance scan",
        {"kind": "scan", "id": None, "name": "Compliance scan"},
        None,
        {"scan": "A new compliance scan of the facts the hub can read"},
        affects={
            "runs": "Reads the hub's facts and saves the result as the latest scan. Tasks and "
            "accepted risks stay as they are; an issue that now passes leaves the list."
        },
    )


# -- tasks --------------------------------------------------------------------------------------


class TaskCreate(TaskIn):
    model_config = ConfigDict(extra="forbid")


@router.post("/tasks/plan")
async def plan_task_create(body: TaskCreate, request: Request) -> dict:
    """What `POST /tasks` would add: a task for an issue of the latest scan."""
    state, problems = request.app.state, []
    result = await _try(problems, _issue(request, body.check, body.target))
    if body.due and body.due < state.clock().date():
        problems.append("The due date is in the past.")
    _, owner = await _person(state, body.owner_id, problems)
    async with state.sessionmaker() as session:
        if await session.scalar(
            select(Task.id).where(
                Task.check_id == body.check, Task.target == body.target, Task.done_at.is_(None)
            )
        ):
            problems.append("This issue already has an open task.")
    if problems:
        return _blocked(*problems)
    return answer(
        "task_create",
        f"Add a task for {result['title']}",
        {"kind": "task", "id": None, "name": result["title"]},
        None,
        {"issue": result["title"], "owner": owner or "nobody yet", "due": _day(body.due)},
        apply=body.model_dump(mode="json", exclude_none=True),
    )


class TaskChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    owner_id: str | None = Field(default=None, max_length=64)
    due: date | None = None
    version: str | None = None


@router.post("/tasks/{task_id}/plan")
async def plan_task_change(task_id: str, body: TaskChange, request: Request) -> dict:
    """What `PATCH /tasks/{task_id}` would change: its owner or due date, only what is given."""
    state, sent, problems = request.app.state, body.model_fields_set, []
    async with state.sessionmaker() as session:
        task = await tasks._find(request, task_id, session)
    if task.done_at is not None:
        return _blocked("A finished task can't be changed.")
    check(body.version, _task(task)["version"])
    if "due" in sent and body.due and body.due != task.due and body.due < state.clock().date():
        problems.append("The due date is in the past.")
    if "owner_id" in sent:
        _, owner = await _person(state, body.owner_id, problems)
    else:
        owner = task.owner
    if problems:
        return _blocked(*problems)
    due = body.due if "due" in sent else task.due
    before = {"owner": task.owner, "due": _day(task.due)}
    after = {"owner": owner, "due": _day(due)}
    if before == after:
        return _blocked("The task has that owner and due date already.")
    given = body.model_dump(mode="json", include=sent - {"version"})
    return answer(
        "task_change",
        f"Change the task {task.title}",
        {"kind": "task", "id": task.id, "name": task.title},
        before,
        after,
        apply=given | {"version": _task(task)["version"]},
    )


# -- accepted risks -----------------------------------------------------------------------------


class RiskPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    check: str = Field(max_length=20)
    target: str | None = Field(default=None, max_length=200)
    reason: str = Field(max_length=2000)
    owner_id: str = Field(max_length=64)
    expires: date


@router.post("/risks/plan")
async def plan_risk_accept(body: RiskPlan, request: Request) -> dict:
    """What `POST /risks` would do: accept an issue as a risk until a date, with a reason."""
    state, problems = request.app.state, []
    today = state.clock().date()
    result = await _try(problems, _issue(request, body.check, body.target))
    if not body.reason.strip():
        problems.append("Say the reason.")
    if not today < body.expires <= today + timedelta(days=RISK_DAYS):
        problems.append(f"The expiry is after today and within {RISK_DAYS} days.")
    _, owner = await _person(state, body.owner_id, problems)
    async with state.sessionmaker() as session:
        if (body.check, body.target) in await scan.accepted(session, today):
            problems.append("This issue is already accepted.")
    if problems:
        return _blocked(*problems)
    return answer(
        "risk_accept",
        f"Accept the risk {result['title']} until {body.expires.isoformat()}",
        {"kind": "issue", "id": body.check, "name": result["title"]},
        {"issue": result["title"], "state": "open"},
        {
            "issue": result["title"],
            "state": f"accepted until {body.expires.isoformat()}",
            "reason": body.reason.strip(),
            "owner": owner,
        },
        warnings=[
            "While accepted, this issue is shown as an accepted risk, not as an open one.",
        ],
        apply=body.model_dump(mode="json", exclude_none=True),
    )


@router.post("/risks/{risk_id}/end/plan")
async def plan_risk_end(risk_id: str, request: Request) -> dict:
    """What `POST /risks/{risk_id}/end` would do."""
    async with request.app.state.sessionmaker() as session:
        risk = await session.get(Risk, risk_id)
    if risk is None or risk.ended_at is not None:
        raise fail(404, "no_risk", "There is no such accepted risk.")
    return answer(
        "risk_end",
        f"End the accepted risk {risk.title}",
        {"kind": "risk", "id": risk.id, "name": risk.title},
        {"state": f"accepted until {risk.expires.isoformat()}", "owner": risk.owner},
        {"state": "ended", "owner": risk.owner},
        affects={"shown": "The issue counts as open again, and blocks if it still fails."},
    )


# -- records ------------------------------------------------------------------------------------


class RecordPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: dict
    version: str | None = None


def _record_kind(kind: str):
    found = isms._kind(kind)
    if kind in BY_HAND:
        raise fail(
            422,
            "by_hand",
            f"{found.title} set how long records are kept: change them in Compliance yourself.",
        )
    return found


def _named(found, fields: dict) -> dict:
    labels = {f.name: f.label for f in found.fields}
    return {labels.get(k, k): v for k, v in fields.items()}


async def _soa_twice(session, kind: str, fields: dict | None, row_id: str | None, problems):
    if kind != "soa" or not fields:
        return
    rows = await session.scalars(select(Record).where(Record.kind == "soa"))
    if any(o.fields["title"] == fields["title"] and o.id != row_id for o in rows):
        problems.append("That control already has an answer: change it.")


@router.post("/records/{kind}/plan")
async def plan_record_create(kind: str, body: RecordPlan, request: Request) -> dict:
    """What `POST /records/{kind}` would add."""
    found, problems = _record_kind(kind), []
    fields = await _try(problems, _call(isms.clean, found, body.fields))
    async with request.app.state.sessionmaker() as session:
        await _soa_twice(session, kind, fields, None, problems)
    if problems:
        return _blocked(*problems)
    return answer(
        "record_create",
        f"Add to {found.title}: {fields['title']}",
        {"kind": found.id, "id": None, "name": fields["title"]},
        None,
        _named(found, fields),
        apply={"fields": fields},
    )


@router.post("/records/{kind}/{record_id}/plan")
async def plan_record_save(kind: str, record_id: str, body: RecordPlan, request: Request) -> dict:
    """What `PUT /records/{kind}/{record_id}` would change: the fields given over the stored ones."""
    found, problems = _record_kind(kind), []
    async with request.app.state.sessionmaker() as session:
        row = await session.get(Record, record_id)
        if row is None or row.kind != kind:
            raise fail(404, "not_found", "That record doesn't exist.")
        check(body.version, stamp(row.fields))
        fields = await _try(problems, _call(isms.clean, found, {**row.fields, **body.fields}))
        await _soa_twice(session, kind, fields, row.id, problems)
    if problems:
        return _blocked(*problems)
    if fields == row.fields:
        return _blocked("The record has these values already.")
    name = row.fields.get("title", record_id)
    return answer(
        "record_save",
        f"Change {found.title}: {name}",
        {"kind": found.id, "id": row.id, "name": name},
        _named(found, row.fields),
        _named(found, fields),
        apply={"fields": fields, "version": stamp(row.fields)},
    )


# -- policy drafts ------------------------------------------------------------------------------

_DRAFT_ONLY = (
    "Only the draft changes: people see the published version until someone publishes the "
    "draft in Compliance. The assistant never publishes."
)


class PolicyPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    draft: str | None = Field(default=None, max_length=100_000)
    owner_id: str | None = Field(default=None, max_length=64)
    review_due: date | None = None
    title: str | None = Field(default=None, max_length=200)
    controls: list[str] | None = Field(default=None, max_length=200)
    stamp: str | None = None


def _controls_view(ids) -> list[str]:
    return [f"{c} {TITLES.get(c, '')}".strip() for c in ids]


@router.post("/policies/plan")
async def plan_policy_create(body: PolicyPlan, request: Request) -> dict:
    """What `POST /policies` would add: the company's own policy, as a draft (an Admin's)."""
    state, problems = request.app.state, []
    if not (body.draft or "").strip():
        problems.append("Write the draft text.")
    doc = await _try(problems, _call(isms._own, scan.new_id("pol"), body, None))
    _, owner = await _person(state, body.owner_id, problems)
    if problems:
        return _blocked(*problems)
    return answer(
        "policy_draft_create",
        f"Add the policy draft {doc.title}",
        {"kind": "policy", "id": None, "name": doc.title},
        None,
        {
            "title": doc.title,
            "controls": _controls_view(doc.controls),
            "draft": body.draft.strip(),
            "owner": owner,
            "review_due": _day(body.review_due),
        },
        affects={"shown": _DRAFT_ONLY},
        apply=body.model_dump(mode="json", exclude_none=True, exclude={"stamp"}),
    )


@router.post("/policies/{policy_id}/plan")
async def plan_policy_save(policy_id: str, body: PolicyPlan, request: Request) -> dict:
    """What `PUT /policies/{policy_id}` would change: the draft, owner and review date, and for a
    company policy (an Admin's) its title and the controls it is linked to."""
    state, sent, problems = request.app.state, body.model_fields_set, []
    async with state.sessionmaker() as session:
        doc = await isms._policy(session, policy_id)
        row = await session.get(Policy, policy_id)
    check(body.stamp, isms._policy_stamp(doc, row))
    renamed = body.title is not None or body.controls is not None
    new_doc = doc
    if renamed:
        require(request, "compliance", "admin")
        if policy_id in isms.POLICIES:
            problems.append("A library policy keeps its title and controls.")
        else:
            new_doc = await _try(problems, _call(isms._own, policy_id, body, doc)) or doc
    stored = isms._policy_out(doc, row, None)
    draft = (
        (body.draft if body.draft is not None else stored["draft"]).replace("\r\n", "\n").strip()
    )
    if not draft:
        problems.append("Write the draft text.")
    if "owner_id" in sent:
        _, owner = await _person(state, body.owner_id, problems)
    else:
        owner = stored["owner"]
    due = body.review_due if "review_due" in sent else (row.review_due if row else None)
    if problems:
        return _blocked(*problems)
    before = {
        "title": doc.title,
        "controls": _controls_view(doc.controls),
        "draft": stored["draft"],
        "owner": stored["owner"],
        "review_due": stored["review_due"],
    }
    after = {
        "title": new_doc.title,
        "controls": _controls_view(new_doc.controls),
        "draft": draft,
        "owner": owner,
        "review_due": _day(due),
    }
    if before == after:
        return _blocked("The policy has these values already.")
    out = {"draft": draft, "review_due": _day(due), "stamp": isms._policy_stamp(doc, row)}
    if "owner_id" in sent:
        out["owner_id"] = body.owner_id
    if renamed:
        out |= {"title": new_doc.title, "controls": list(new_doc.controls)}
    return answer(
        "policy_draft_save",
        f"Change the policy draft {doc.title}",
        {"kind": "policy", "id": policy_id, "name": doc.title},
        before,
        after,
        affects={"shown": _DRAFT_ONLY},
        apply=out,
    )
