"""Dry-run plan steps for the assistant's changes to Security (X171): a scan, a finding's owner,
accepting and reopening a finding, a check turned off or on, a detection's state, a detection
rule on or off, and an entry point marked public on purpose.

Each step runs the checks of the write route it stands for, through the same functions, and
stores nothing, audits nothing and starts nothing. What cannot be done comes back as `blocked`,
every problem named at once. The person applies through the write route. Never offered:
connections, registries, signing keys, the SIEM link, destinations. A fix is made with the
finding's own Fix button: that route writes a fix row, so it has no dry run here."""

from datetime import date, timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from omnikrux.appkit_plan import answer
from omnikrux.secops import exposure, rules, scanner
from omnikrux.secops.detections import rules as R
from omnikrux.secops.detections import store
from omnikrux.secops.exposureapi import PublicIn, _entry_or_404
from omnikrux.secops.models import (
    CheckOff,
    Connection,
    Detection,
    ExposurePublic,
    Finding,
    RegistryConn,
    Repo,
)
from omnikrux.secops.router import (
    ACCEPT_DAYS,
    DEPENDS,
    AcceptIn,
    OffIn,
    OwnerIn,
    ScanIn,
    connection_or_404,
    fail,
    finding_or_404,
    has_cloud,
    has_clusters,
    names_hidden,
)
from omnikrux.team import resolve

router = APIRouter(prefix="/api/secops", dependencies=DEPENDS)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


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


def _day(value: date | None) -> str | None:
    return value.isoformat() if value else None


# -- scan ---------------------------------------------------------------------------------------


class ScanPlan(ScanIn, _Strict):
    pass


@router.post("/scans/plan")
async def plan_scan(body: ScanPlan, request: Request) -> dict:
    """What `POST /scans` would do: start a scan of one repo, one connection or everything."""
    state, problems = request.app.state, []
    where = "every connection, registry, cluster and cloud account"
    async with state.sessionmaker() as session:
        if body.repo_id is not None:
            row = await session.get(Repo, body.repo_id)
            if row is None or body.connection_id not in (None, row.connection_id):
                problems.append("This repo is not in Security.")
            else:
                where = f"the repo {row.full_name}"
        elif body.connection_id is not None:
            conn = await _try(problems, connection_or_404(session, body.connection_id))
            where = f"the connection {conn.name}" if conn else where
        else:
            registries = await session.scalar(select(func.count()).select_from(RegistryConn))
            have = await session.scalar(select(func.count()).select_from(Connection))
            if not (have or registries or await has_clusters(state) or await has_cloud(state)):
                problems.append(
                    "Connect GitHub, GitLab or Azure DevOps, add a registry, or join a cluster "
                    "first."
                )
    if problems:
        return _blocked(*problems)
    return answer(
        "scan_start",
        f"Scan {where}",
        {"kind": "scan", "id": body.repo_id or body.connection_id or "all", "name": where},
        None,
        {"scan": f"A new scan of {where}"},
        affects={"shown": "Findings are added, updated or closed when the scan ends."},
        apply=body.model_dump(exclude_none=True),
    )


# -- findings -----------------------------------------------------------------------------------


def _owner_view(owner: str | None, due: date | None) -> dict:
    return {"owner": owner, "due": _day(due)}


class OwnerPlan(OwnerIn, _Strict):
    pass


@router.post("/findings/{finding_id}/owner/plan")
async def plan_owner(finding_id: str, body: OwnerPlan, request: Request) -> dict:
    """What `PATCH /findings/{finding_id}` would do: what is sent is what changes."""
    state, sent, problems = request.app.state, body.model_fields_set, []
    async with state.sessionmaker() as session:
        f = await finding_or_404(session, finding_id)
    if not sent:
        return _blocked("Name an owner or a due date to change.")
    owner_id, owner = f.owner_id, f.owner
    if "owner_id" in sent:
        owner_id, owner = await _try(problems, resolve(state.hub, body.owner_id)) or (
            owner_id,
            owner,
        )
    due = body.due if "due" in sent else f.due
    if "due" in sent and body.due and body.due != f.due and body.due < state.clock().date():
        problems.append("The due date is in the past.")
    if problems:
        return _blocked(*problems)
    before, after = _owner_view(f.owner, f.due), _owner_view(owner, due)
    if before == after:
        return _blocked("The finding has that owner and due date already.")
    return answer(
        "finding_owner",
        f"Change who owns the finding {f.title}",
        {"kind": "finding", "id": f.id, "name": f.title},
        before,
        after,
        apply=body.model_dump(mode="json", include=sent),
    )


class AcceptPlan(AcceptIn, _Strict):
    pass


@router.post("/findings/{finding_id}/accept/plan")
async def plan_accept(finding_id: str, body: AcceptPlan, request: Request) -> dict:
    """What `POST /findings/{finding_id}/accept` would do, with every refusal at once."""
    state, problems = request.app.state, []
    today = state.clock().date()
    if not today < body.until <= today + timedelta(days=ACCEPT_DAYS):
        problems.append("Pick an end date after today and at most a year away.")
    if not body.reason.strip():
        problems.append("Say why this is accepted.")
    async with state.sessionmaker() as session:
        f = await finding_or_404(session, finding_id)
    if f.status != "open":
        problems.append("Only an open finding can be accepted.")
    if problems:
        return _blocked(*problems)
    return answer(
        "finding_accept",
        f"Accept the finding {f.title} until {body.until.isoformat()}",
        {"kind": "finding", "id": f.id, "name": f.title},
        {"status": "open"},
        {"status": f"accepted until {body.until.isoformat()}", "reason": body.reason.strip()},
        affects={
            "shown": "The finding is no longer shown as open or counted in the open totals "
            "until it ends or is reopened."
        },
        warnings=["This makes a warning quieter: the problem itself is not fixed."],
        apply=body.model_dump(mode="json"),
    )


@router.post("/findings/{finding_id}/reopen/plan")
async def plan_reopen(finding_id: str, request: Request) -> dict:
    """What `POST /findings/{finding_id}/reopen` would do."""
    async with request.app.state.sessionmaker() as session:
        f = await finding_or_404(session, finding_id)
    if f.status != "accepted":
        return _blocked("This finding is not accepted.")
    return answer(
        "finding_reopen",
        f"Reopen the finding {f.title}",
        {"kind": "finding", "id": f.id, "name": f.title},
        {"status": f"accepted until {_day(f.accept_until)}", "reason": f.accept_reason},
        {"status": "open"},
        affects={"shown": "The finding is shown as open again."},
    )


# -- checks -------------------------------------------------------------------------------------


class OffPlan(OffIn, _Strict):
    pass


@router.post("/checks/off/plan")
async def plan_check_off(body: OffPlan, request: Request) -> dict:
    """What `POST /checks/off` would do (an Admin's)."""
    state, problems = request.app.state, []
    check = rules.CHECKS.get(body.check)
    if check is None:
        problems.append("There is no such check.")
    repo, live = None, 0
    async with state.sessionmaker() as session:
        if body.repo_id is not None and (repo := await session.get(Repo, body.repo_id)) is None:
            problems.append("This repo is not known.")
        if check is not None and not problems:
            same = select(func.count()).select_from(CheckOff).where(CheckOff.check_id == body.check)
            same = same.where(
                CheckOff.repo_id.is_(None) if repo is None else CheckOff.repo_id == repo.id
            )
            if await session.scalar(same):
                problems.append("This check is already off there.")
            count = select(func.count()).select_from(Finding)
            count = count.where(Finding.check_id == body.check, Finding.status.in_(scanner.LIVE))
            if repo is not None:
                count = count.where(Finding.repo_id == repo.id)
            live = await session.scalar(count) or 0
    if problems:
        return _blocked(*problems)
    where = repo.full_name if repo else "every repo"
    return answer(
        "check_off",
        f"Turn off the check {check.title} for {where}",
        {"kind": "check", "id": body.check, "name": check.title},
        {"check": check.title, "where": where, "state": "on"},
        {"check": check.title, "where": where, "state": "off"},
        affects={
            "shown": f"The check no longer runs there, and its {live} current finding(s) are "
            "closed as gone and no longer shown."
        },
        warnings=[
            "This makes a warning quieter: what the check looks for is no longer looked for."
        ],
        apply=body.model_dump(exclude_none=True),
    )


@router.post("/checks/off/{off_id}/plan")
async def plan_check_on(off_id: str, request: Request) -> dict:
    """What `DELETE /checks/off/{off_id}` would do (an Admin's): the check runs again."""
    async with request.app.state.sessionmaker() as session:
        off = await session.get(CheckOff, off_id)
        if off is None:
            raise fail(404, "not_found", "This check is not off.")
        repo = off.repo_id and await session.get(Repo, off.repo_id)
    check = rules.CHECKS.get(off.check_id)
    title = check.title if check else off.check_id
    where = repo.full_name if repo else "every repo"
    return answer(
        "check_on",
        f"Turn the check {title} on again for {where}",
        {"kind": "check", "id": off.id, "name": title},
        {"check": title, "where": where, "state": "off"},
        {"check": title, "where": where, "state": "on"},
        affects={"shown": "The next scan looks for it again and may add findings."},
    )


# -- detections ---------------------------------------------------------------------------------


class StatePlan(_Strict):
    state: Literal["looked", "dismissed", "new"]


@router.post("/detections/{detection_id}/state/plan")
async def plan_detection_state(detection_id: str, body: StatePlan, request: Request) -> dict:
    """What `POST /detections/{detection_id}/state` would do."""
    async with request.app.state.sessionmaker() as session:
        d = await session.get(Detection, detection_id)
    if d is None:
        raise fail(404, "no_detection", "There is no such detection.")
    title = store.out(d, names_hidden(request))["rule_title"]
    if d.state == body.state:
        return _blocked(f"This detection is marked {body.state} already.")
    return answer(
        "detection_state",
        f"Mark the detection {title} as {body.state}",
        {"kind": "detection", "id": d.id, "name": title},
        {"state": d.state},
        {"state": body.state},
        affects=(
            {"shown": "A dismissed detection is no longer listed as needing a look."}
            if body.state == "dismissed"
            else None
        ),
        apply=body.model_dump(),
    )


class RulePlan(_Strict):
    on: bool


@router.post("/detections/rules/{rule_id}/plan")
async def plan_detection_rule(rule_id: str, body: RulePlan, request: Request) -> dict:
    """What `PUT /detections/rules/{rule_id}` would do with only `on` (an Admin's)."""
    rule = R.RULES.get(rule_id)
    if rule is None:
        raise fail(404, "no_rule", "There is no such rule.")
    async with request.app.state.sessionmaker() as session:
        on, _ = await store.rule_config(session)
    if (rule_id in on) == body.on:
        return _blocked(f"This rule is {'on' if body.on else 'off'} already.")
    return answer(
        "detection_rule",
        f"Turn the detection rule {rule.title} {'on' if body.on else 'off'}",
        {"kind": "detection rule", "id": rule_id, "name": rule.title},
        {"rule": rule.title, "state": "on" if rule_id in on else "off"},
        {"rule": rule.title, "state": "on" if body.on else "off"},
        affects={
            "shown": "New events are no longer matched by this rule, so no detection is "
            "raised for them."
            if not body.on
            else "New events are matched by this rule again."
        },
        warnings=([] if body.on else ["This makes a warning quieter: nothing will raise it."]),
        apply=body.model_dump(),
    )


# -- entry points ---------------------------------------------------------------------------------


class PublicPlan(PublicIn, _Strict):
    pass


@router.post("/exposure/{entry_id}/public/plan")
async def plan_mark_public(entry_id: str, body: PublicPlan, request: Request) -> dict:
    """What `POST /exposure/{entry_id}/public` would do."""
    problems = []
    if not body.reason.strip():
        problems.append("Say why this is public on purpose.")
    async with request.app.state.sessionmaker() as session:
        entry = await _try(problems, _entry_or_404(session, entry_id))
    if problems:
        return _blocked(*problems)
    was = entry["public"]
    return answer(
        "exposure_public",
        f"Mark the entry point {entry['address']} as public on purpose",
        {"kind": "entry point", "id": entry_id, "name": entry["address"]},
        {"public": was and was["reason"]},
        {"public": body.reason.strip()},
        affects={
            "shown": "The entry point stays listed but is no longer ranked as a risk to fix first."
        },
        warnings=["This makes a warning quieter: the entry point stays open to the internet."],
        apply=body.model_dump(),
    )


@router.post("/exposure/{entry_id}/public/undo/plan")
async def plan_undo_public(entry_id: str, request: Request) -> dict:
    """What `DELETE /exposure/{entry_id}/public` would do."""
    async with request.app.state.sessionmaker() as session:
        row = await session.get(ExposurePublic, entry_id)
        if row is None:
            raise fail(404, "not_found", "That entry point is not marked public on purpose.")
        entries = (await exposure.build(session))["entries"]
    name = next((e["address"] for e in entries if e["id"] == entry_id), entry_id)
    return answer(
        "exposure_public_undo",
        f"Take back 'public on purpose' for {name}",
        {"kind": "entry point", "id": entry_id, "name": name},
        {"public": row.reason},
        {"public": None},
        affects={"shown": "The entry point is ranked as a risk to fix again."},
    )
