"""Every route under /api/compliance."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from omnikrux import team
from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.audit.store import AuditUnavailable, actor_of, no_audit_message
from omnikrux.compliance import checks, library, scan
from omnikrux.compliance.models import Risk, Scan, Task, utc
from omnikrux.security.identity import can, identity_of, role_check
from omnikrux.stamp import stamp
from omnikrux.team import resolve
from omnikrux.web_security import is_cross_origin

RISK_DAYS = 365  # an accepted risk is looked at again within a year


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


async def refuse_cross_origin(request: Request) -> None:
    """Reads too: another site's page must not read the company's compliance state."""
    if is_cross_origin(request):
        raise fail(403, "cross_origin", "Cross-origin request refused")


# Viewer and Auditor read, Operator makes tasks, Admin runs the process, attests, accepts risks
# and turns compliance mode on (the hub also asks Admin on OmniKrux): an attestation passes a blocker for a year, so it weighs as much as an accepted risk.
ROLES = role_check(
    "compliance",
    admin=frozenset({"/api/compliance/scans", "/api/compliance/tasks/{task_id}/attest",
                     "/api/compliance/risks", "/api/compliance/risks/{risk_id}/end",
                     "/api/compliance/on", "/api/compliance/scans/plan",
                     "/api/compliance/risks/plan", "/api/compliance/risks/{risk_id}/end/plan",
                     "/api/compliance/policies/plan"}),
)  # fmt: skip
router = APIRouter(
    prefix="/api/compliance", dependencies=[Depends(refuse_cross_origin), Depends(ROLES)]
)


async def one_writer(request: Request):
    """Every change checks, then writes: one at a time, so two clicks never make two."""
    async with request.app.state.writing:
        yield


WRITE = [Depends(one_writer)]


@router.get("/controls")
async def controls() -> dict:
    return library.as_json()


def _task(t: Task) -> dict:
    return {
        "id": t.id,
        "check": t.check_id,
        "target": t.target,
        "title": t.title,
        "owner": t.owner,
        "owner_id": t.owner_id,
        "due": t.due.isoformat() if t.due else None,
        "created_at": utc(t.created_at).isoformat(),
        "created_by": t.created_by,
        "done_at": utc(t.done_at).isoformat() if t.done_at else None,
        "done_by": t.done_by,
        "note": t.note,
        "reminded_at": utc(t.reminded_at).isoformat() if t.reminded_at else None,
        "version": stamp(t.owner_id, t.owner, t.due),  # what an edit form was opened from
    }


def _risk(r: Risk, today: date) -> dict:
    return {
        "id": r.id,
        "check": r.check_id,
        "target": r.target,
        "title": r.title,
        "reason": r.reason,
        "owner": r.owner,
        "owner_id": r.owner_id,
        "expires": r.expires.isoformat(),
        "created_at": utc(r.created_at).isoformat(),
        "created_by": r.created_by,
        "ended_at": utc(r.ended_at).isoformat() if r.ended_at else None,
        "ended_by": r.ended_by,
        "active": _active(r, today),
    }


def _active(r: Risk, today: date) -> bool:
    return r.ended_at is None and r.expires >= today


def _scan(s: Scan, unread=None) -> dict:
    unread = s.facts.get("unread") if unread is None and hasattr(s, "facts") else unread
    return {
        "id": s.id,
        "started_at": utc(s.started_at).isoformat(),
        "finished_at": utc(s.finished_at).isoformat(),
        "started_by": s.started_by,
        "unread": unread,
        "issues": sum(r["status"] != "pass" for r in s.results),
    }


@router.get("/process")
async def process(request: Request) -> dict:
    """The latest scan's issues, each with its open task and active risk, and the registers."""
    state = request.app.state
    today = state.clock().date()
    async with state.sessionmaker() as session:
        # the newest scan whole; the other 29 only as far as the list shows them (no facts)
        newest = await session.scalar(select(Scan).order_by(Scan.finished_at.desc()).limit(1))
        older = (
            await session.execute(
                select(
                    Scan.id,
                    Scan.started_at,
                    Scan.finished_at,
                    Scan.started_by,
                    Scan.results,
                    func.json_extract(Scan.facts, "$.unread").label("unread"),
                )
                .where(Scan.id != newest.id)
                .order_by(Scan.finished_at.desc())
                .limit(29)
            )
            if newest
            else []
        )
        scans = [newest] if newest else []
        # The lists show the latest 200; open tasks and active risks are read whole.
        tasks = list(
            await session.scalars(select(Task).order_by(Task.created_at.desc()).limit(200))
        )
        risks = list(
            await session.scalars(select(Risk).order_by(Risk.created_at.desc()).limit(200))
        )
        await team.backfill(state, session, risks, "risks")
        open_tasks = {
            (t.check_id, t.target): t
            for t in await session.scalars(select(Task).where(Task.done_at.is_(None)))
        }
        await team.backfill(state, session, list(open_tasks.values()), "tasks")
        active = {
            (r.check_id, r.target): r
            for r in await session.scalars(
                select(Risk).where(Risk.ended_at.is_(None), Risk.expires >= today)
            )
        }
    last = scans[0] if scans else None
    results = checks.shown(last.results if last else [], identity_of(request))
    issues = [
        r
        | {
            "task": _task(t) if (t := open_tasks.get((r["check"], r["target"]))) else None,
            "risk": _risk(k, today) if (k := active.get((r["check"], r["target"]))) else None,
        }
        for r in results
        if r["status"] != "pass"
    ]
    # The X71 gap list: no scan yet, or a check whose input was not read ("unread", never passed).
    partial = [{"name": r["title"], "why": r["found"]} for r in results if r["status"] == "unread"]
    if last is None:
        partial = [{"name": "Compliance scan", "why": "No scan has run yet."}]
    return {
        "partial": partial,
        "on": True if state.switched_on else (last.facts.get("on") if last else None),
        "scan": _scan(last) if last else None,
        "open_blockers": sum(checks.blocks(r, set(active)) for r in results),
        "issues": issues,
        "passed": [{"check": r["check"], "title": r["title"], "found": r["found"], "controls": r["controls"]} for r in results if r["status"] == "pass"],
        "tasks": [_task(t) for t in tasks],
        # read whole, unlike `tasks`: each control shows its owner
        "control_tasks": [_task(t) for (c, _), t in open_tasks.items() if c in CONTROLS],
        "risks": [_risk(r, today) for r in risks],
        "scans": [_scan(s) for s in scans] + [_scan(r, r.unread) for r in older],
    }  # fmt: skip


@router.get("/scans/running")
async def running(request: Request) -> dict | None:
    """What a scan in progress is reading, or null when none runs."""
    progress = getattr(request.app.state, "progress", None)
    return progress.out() if progress else None


OPEN_FACTS = {"settings", "checks", "unread", "security", "secops"}


@router.get("/scans/{scan_id}")
async def evidence(scan_id: str, request: Request) -> dict:
    """One scan as it was kept: what the hub said and every result. Who holds what, the people and
    their mail accounts are for an Auditor or Admin."""
    async with request.app.state.sessionmaker() as session:
        found = await session.get(Scan, scan_id)
    if found is None:
        raise fail(404, "no_scan", "There is no such scan.")
    facts = found.facts
    if not can(identity_of(request), "compliance", "auditor"):
        facts = checks.no_names({k: v for k, v in facts.items() if k in OPEN_FACTS})
    results = checks.shown(found.results, identity_of(request))
    return _scan(found) | {"facts": facts, "results": results}


async def _guarded(work):
    try:
        return await work
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None


@router.post("/scans")  # scan.run holds the writing lock itself
async def run_scan(request: Request) -> dict:
    await _guarded(scan.run(request.app.state, actor_of(request)))
    return await process(request)


@router.post("/on")
async def turn_on(request: Request) -> dict:
    """The end of the process: a fresh scan with no open blocker, then the hub turns compliance
    mode on for this person, then a scan that keeps what turning on set."""
    state, actor, who = request.app.state, actor_of(request), identity_of(request)
    async with state.writing:
        made = await _guarded(scan._run(state, actor))
        if "unread" in made.facts:
            raise fail(409, "facts_unread", f"{made.facts['unread']} Compliance mode stays off.")
        async with state.sessionmaker() as session:
            taken = await scan.accepted(session, state.clock().date())
        left = sum(checks.blocks(r, taken) for r in made.results)
        if left:
            raise fail(
                409,
                "open_blockers",
                f"{left} issue{'' if left == 1 else 's'} still block compliance mode: fix each "
                "one or accept it as a risk first.",
            )
        body = {"scan_id": made.id, "open_blockers": 0}
        try:
            await state.hub.call("POST", "/internal/compliance/on", body, person=who)
        except HubUnreachable:
            raise fail(503, "hub_unreachable", "The hub can't be reached. Try again.") from None
        except HubAnswered as exc:
            # 401 is this app's join key and 5xx the hub's own fault: neither is the browser's.
            if (
                exc.status != 401
                and exc.status < 500
                and isinstance(exc.detail, dict)
                and "message" in exc.detail
            ):
                raise HTTPException(exc.status, exc.detail) from None
            raise fail(502, "hub_refused", f"The hub answered HTTP {exc.status}.") from None
        state.switched_on = True
        try:
            await scan._run(state, actor)
        except AuditUnavailable as exc:
            message = f"Compliance mode is on, but the scan after it was not kept: {no_audit_message(exc)}"
            raise fail(503, "audit_unavailable", message) from None
    return await process(request)


async def _issue(request: Request, check: str, target: str | None) -> dict:
    """The issue in the latest scan that a task or a risk is for."""
    if check == checks.HUB.id:  # the scan closes it on its own once the facts are read
        raise fail(409, "facts_unread", "This issue goes away once the hub's facts can be read.")
    async with request.app.state.sessionmaker() as session:
        last = await scan.latest(session)
    for result in last.results if last else ():
        if result["check"] == check and result["target"] == target and result["status"] != "pass":
            return result
    raise fail(404, "no_issue", "The latest scan has no such issue. Run the scan again.")


CONTROLS = {c.id: c for c in library.CONTROLS}


async def _subject(request: Request, check: str, target: str | None) -> dict:
    """What a task is for: an issue of the latest scan, or a control given to someone by itself
    (its id stands where the check's id does)."""
    if target is None and (control := CONTROLS.get(check)):
        return {"check": control.id, "target": None, "title": control.title}
    return await _issue(request, check, target)


def _text(value: str, what: str) -> str:
    if not value.strip():
        raise fail(422, f"no_{what}", f"Say the {what}.")
    return value.strip()


class TaskIn(BaseModel):
    check: str = Field(max_length=20)
    target: str | None = Field(default=None, max_length=200)
    owner_id: str | None = Field(default=None, max_length=64)  # a person in OmniKrux
    due: date | None = None


@router.post("/tasks", dependencies=WRITE)
async def add_task(body: TaskIn, request: Request) -> dict:
    state = request.app.state
    result = await _subject(request, body.check, body.target)
    if body.due and body.due < state.clock().date():
        raise fail(422, "due_past", "The due date is in the past.")
    owner_id, owner = await resolve(state.hub, body.owner_id)
    async with state.sessionmaker() as session:
        if await session.scalar(
            select(Task.id).where(
                Task.check_id == body.check, Task.target == body.target, Task.done_at.is_(None)
            )
        ):
            raise fail(409, "task_open", "There is already an open task for this.")
        task = scan.make_task(result, actor_of(request), body.due, owner)
        task.owner_id = owner_id

        async def save() -> dict:
            session.add(task)
            await session.commit()
            return _task(task)

        details = {"check": body.check, "target": body.target, "owner": owner, "owner_id": owner_id}
        return await _guarded(
            scan.audited(state, actor_of(request), "compliance_task_add", "task", task.title, details, save)
        )  # fmt: skip


class AttestIn(BaseModel):
    note: str = Field(max_length=2000)


@router.post("/tasks/{task_id}/remind", dependencies=WRITE)
async def remind_owner(task_id: str, request: Request) -> dict:
    """ "Request from owner": a notice naming the owner and the task, once a day at most."""
    state = request.app.state
    async with state.sessionmaker() as session:
        task = await session.get(Task, task_id)
        if task is None or task.done_at is not None:
            raise fail(404, "no_task", "There is no such open task.")
        if not task.owner:
            raise fail(409, "no_owner", "This task has no owner to ask.")
        now = state.clock()
        if task.reminded_at and now - utc(task.reminded_at) < timedelta(days=1):
            raise fail(409, "asked_today", "The owner was asked in the last day. Try tomorrow.")

        async def send() -> dict:
            asked = f"{task.owner}, {actor_of(request)} asks for: {task.title}"[:200]
            if not await scan.notify(state, asked, "/#/compliance/mine", "info"):
                raise fail(502, "hub_unavailable", "The hub can't be reached. Try again.")
            task.reminded_at = now
            await session.commit()
            return _task(task)

        details = {"check": task.check_id, "owner": task.owner}
        return await _guarded(
            scan.audited(state, actor_of(request), "compliance_task_remind", "task", task.title, details, send)
        )  # fmt: skip


@router.post("/tasks/{task_id}/attest", dependencies=WRITE)
async def attest(task_id: str, body: AttestIn, request: Request) -> dict:
    """A person confirms what OmniKrux can't see; the next scan passes the check for a year."""
    state = request.app.state
    note = _text(body.note, "note")
    async with state.sessionmaker() as session:
        task = await session.get(Task, task_id)
        if task is None or task.done_at is not None:
            raise fail(404, "no_task", "There is no such open task.")
        # no scan ever closes a control's own task, so a person does
        if task.check_id not in CONTROLS and not checks.BY_ID.get(task.check_id, checks.HUB).attest:
            raise fail(
                409, "not_attestable", "OmniKrux checks this itself: the next scan closes it."
            )

        async def save() -> dict:
            task.done_at, task.done_by, task.note = state.clock(), actor_of(request), note
            await session.commit()
            return _task(task)

        details = {"check": task.check_id, "note": note}
        return await _guarded(
            scan.audited(state, actor_of(request), "compliance_attest", "task", task.title, details, save)
        )  # fmt: skip


class RiskIn(BaseModel):
    check: str = Field(max_length=20)
    target: str | None = Field(default=None, max_length=200)
    reason: str = Field(max_length=2000)
    owner_id: str = Field(max_length=64)
    expires: date


@router.post("/risks", dependencies=WRITE)
async def accept(body: RiskIn, request: Request) -> dict:
    """Accept an issue as a risk: it leaves the open blockers until it expires or is ended."""
    state = request.app.state
    today = state.clock().date()
    result = await _issue(request, body.check, body.target)
    reason = _text(body.reason, "reason")
    owner_id, owner = await resolve(state.hub, _text(body.owner_id, "owner"))
    if not today < body.expires <= today + timedelta(days=RISK_DAYS):
        raise fail(422, "bad_expiry", f"The expiry is after today and within {RISK_DAYS} days.")
    async with state.sessionmaker() as session:
        if (body.check, body.target) in await scan.accepted(session, today):
            raise fail(409, "already_accepted", "This issue is already accepted.")
        risk = Risk(
            id=scan.new_id("risk"),
            check_id=body.check,
            target=body.target,
            title=result["title"],
            reason=reason,
            owner=owner,
            owner_id=owner_id,
            expires=body.expires,
            created_by=actor_of(request),
        )

        async def save() -> dict:
            session.add(risk)
            await session.commit()
            return _risk(risk, today)

        details = {
            "check": body.check,
            "target": body.target,
            "owner": owner,
            "expires": body.expires.isoformat(),
            "reason": reason,
        }
        return await _guarded(
            scan.audited(state, actor_of(request), "compliance_exception_add", "risk", risk.title, details, save)
        )  # fmt: skip


@router.post("/risks/{risk_id}/end", dependencies=WRITE)
async def end_risk(risk_id: str, request: Request) -> dict:
    state = request.app.state
    today = state.clock().date()
    async with state.sessionmaker() as session:
        risk = await session.get(Risk, risk_id)
        if risk is None or risk.ended_at is not None:
            raise fail(404, "no_risk", "There is no such accepted risk.")

        async def save() -> dict:
            risk.ended_at, risk.ended_by = state.clock(), actor_of(request)
            await session.commit()
            return _risk(risk, today)

        details = {"check": risk.check_id, "target": risk.target}
        return await _guarded(
            scan.audited(state, actor_of(request), "compliance_exception_end", "risk", risk.title, details, save)
        )  # fmt: skip
