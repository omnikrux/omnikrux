"""Compliance mode's second approver for Kubernetes (G0 setting 15): when the hub's switch is on,
a change to a production cluster by one signed-in person waits as a request until another person
with Operator in that scope approves it (and it then applies exactly as reviewed), rejects it with
a reason, the requester withdraws it, or it expires after a day. Each step is audited; the record
that can't be written refuses the step and leaves the request as it was.

shortcut: requests live in this process only, so a restart of the Kubernetes app drops waiting
ones (the audit shows a request with no decision and the requester asks again); upgrade by
keeping requests in the hub if restarts during a wait become a problem."""

import asyncio
import logging
import secrets
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from omnikrux.actions import authz
from omnikrux.actions.lock import refuse_if_locked
from omnikrux.actions.pipeline import (
    ENVIRONMENT_CHANGED,
    ApplyOut,
    ClusterRef,
    Diff,
    StoredPlan,
    Target,
    _authorize,
    refuse_assistant,
    run_plan,
    send_notice,
    stored_audit_diff,
)
from omnikrux.asyncutil import finish_even_if_cancelled
from omnikrux.audit.store import (
    SYSTEM_ACTOR,
    AuditEntry,
    AuditLog,
    AuditUnavailable,
    no_audit_message,
)
from omnikrux.security.identity import Identity, identity_of

log = logging.getLogger(__name__)

router = APIRouter()

REQUEST_TTL_SECONDS = 24 * 3600
DECIDED_KEEP_SECONDS = 3600  # a decided request stays listed this long, for the requester to see
MAX_WAITING_PER_ACTOR = 20
MAX_REQUESTS = 500
SWEEP_SECONDS = 60

WAITING = "Waiting for a second person."
NO_SUCH_REQUEST = (
    "This request isn't known: it was decided more than an hour ago, or the console restarted."
)
DECIDED = "This request was already decided."
EXPIRED = "This request expired. Ask for approval again."
ONLY_PEOPLE = "Only a person can approve or reject a production change."
NOT_YOUR_OWN = "A second person must decide on your own change."
ONLY_REQUESTER = "Only the person who asked can withdraw this request."
REASON_NEEDED = "Say why you reject this change."
TOO_MANY = "Too many changes are waiting for approval. Wait for decisions, then try again."
NO_ACCESS = "The requester no longer has access."

Status = Literal["waiting", "deciding", "approved", "rejected", "withdrawn", "expired", "failed"]


@dataclass
class ChangeRequest:
    id: str
    plan: StoredPlan  # used up in the plan store: only this request can apply it
    requester: Identity
    requested_at: datetime
    expires_at: datetime
    status: Status = "waiting"
    decided_by: str | None = None  # the decider's name, for the screen
    decided_at: datetime | None = None
    reason: str | None = None  # the decider's
    message: str | None = None  # what the approved change answered, or why it failed
    why: dict = field(default_factory=dict)  # the requester's compliance reason, for both records
    decider: str | None = None  # the decider's actor
    break_glass: bool = False  # decided from a break-glass sign-in
    job_id: str | None = None  # the approved change's job, for the requester and the approver


class RequestOut(BaseModel):
    id: str
    action: str
    title: str
    summary: list[str]
    target: Target
    kind: str
    cluster: ClusterRef
    diff: Diff | None
    requester: str
    requester_reason: str | None
    requested_at: datetime
    expires_at: datetime
    status: Status
    decided_by: str | None
    reason: str | None
    message: str | None
    mine: bool
    can_decide: bool
    break_glass: bool
    job_id: str | None


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class ApprovalStore:
    def __init__(self) -> None:
        self._requests: dict[str, ChangeRequest] = {}
        self.clock: Callable[[], datetime] = lambda: datetime.now(UTC)

    def _purge(self, now: datetime) -> None:
        keep = timedelta(seconds=DECIDED_KEEP_SECONDS)
        for old in [
            k
            for k, r in self._requests.items()
            if r.decided_at is not None and r.decided_at + keep <= now
        ]:
            del self._requests[old]

    def all(self) -> list[ChangeRequest]:
        self._purge(self.clock())
        return list(self._requests.values())

    def get(self, request_id: str) -> ChangeRequest:
        found = self._requests.get(request_id)
        if found is None:
            raise HTTPException(status_code=404, detail=NO_SUCH_REQUEST)
        return found

    def claim(self, req: ChangeRequest) -> None:
        """Mark `req` as being decided: of concurrent decisions exactly one gets it (no await
        between the check and the mark)."""
        if req.status != "waiting":
            raise HTTPException(status_code=409, detail=DECIDED)
        if req.expires_at <= self.clock():
            raise HTTPException(status_code=409, detail=EXPIRED)
        req.status = "deciding"

    def decided(self, req: ChangeRequest, status: Status, by: str | None, **fields) -> None:
        req.status, req.decided_by, req.decided_at = status, by, self.clock()
        for name, value in fields.items():
            setattr(req, name, value)

    async def hold(
        self,
        state,
        stored: StoredPlan,
        identity: Identity,
        *,
        why: dict,
        put_back: Callable[[], None],
    ) -> ApplyOut:
        """Keep the requester's used-up plan as a waiting request; audited first."""
        now = self.clock()
        self._purge(now)
        waiting = [r for r in self._requests.values() if r.status in ("waiting", "deciding")]
        if (
            sum(r.requester.actor == identity.actor for r in waiting) >= MAX_WAITING_PER_ACTOR
            or len(self._requests) >= MAX_REQUESTS
        ):
            put_back()
            raise HTTPException(status_code=429, detail=TOO_MANY)
        request_id = secrets.token_urlsafe(12)
        planned = stored.planned
        try:
            diff = await stored_audit_diff(stored)
            audit_id = await _closed_record(
                state.audit,
                _entry(
                    stored,
                    identity.actor,
                    "change_request",
                    {
                        "request": request_id,
                        "title": planned.title,
                        "summary": planned.summary,
                        **why,
                    },
                    diff,
                ),
                WAITING,
            )
        except AuditUnavailable as exc:  # no audit, no request: the review stays usable
            put_back()
            raise _refused(exc) from exc
        except BaseException:
            put_back()
            raise
        self._requests[request_id] = ChangeRequest(
            id=request_id,
            plan=stored,
            requester=identity,
            requested_at=now,
            expires_at=now + timedelta(seconds=REQUEST_TTL_SECONDS),
            why=why,
        )
        await send_notice(
            state, f"{identity.name} asks for approval: {planned.title}", stored.target
        )
        return ApplyOut(
            outcome="pending",
            message=WAITING,
            job_id=None,
            audit_id=audit_id,
            request_id=request_id,
        )

    async def sweep(self, audit: AuditLog) -> None:
        """Expire requests past their day; each one audited once (retried while the audit
        can't be written; it can't be approved meanwhile)."""
        now = self.clock()
        for req in [r for r in self.all() if r.status == "waiting" and r.expires_at <= now]:
            req.status = "deciding"
            try:
                await _review(audit, req, SYSTEM_ACTOR, "expired", None)
            except AuditUnavailable:
                req.status = "waiting"
                continue
            except BaseException:
                req.status = "waiting"
                raise
            self.decided(req, "expired", None)


def _entry(
    stored: StoredPlan, actor: str, action: str, details: dict, diff: str | None = None
) -> AuditEntry:
    target = stored.target
    return AuditEntry(
        actor=actor,
        action=action,
        cluster_id=target.cluster_id,
        namespace=target.namespace,
        kind=target.kind_key,
        name=target.name,
        details=details,
        diff=diff,
    )


async def _closed_record(audit: AuditLog, entry: AuditEntry, message: str) -> int:
    """A record that is done once written (a request, a decision)."""
    audit_id = await audit.begin(entry)
    await finish_even_if_cancelled(audit.finish(audit_id, "succeeded", message))
    return audit_id


def _sign_in(who: Identity) -> dict:
    """Said in a decision's records when it came from a break-glass sign-in."""
    return {"approver_sign_in": "break_glass"} if who.method == "break_glass" else {}


async def _review(
    audit: AuditLog,
    req: ChangeRequest,
    actor: str,
    decision: str,
    reason: str | None,
    *,
    by: Identity | None = None,
    message: str | None = None,
) -> None:
    details = {
        "request": req.id,
        "requester": req.requester.actor,
        "decision": decision,
        "reason": reason,
        **(_sign_in(by) if by else {}),
    }
    await _closed_record(
        audit,
        _entry(req.plan, actor, "change_review", details),
        message or f"Request {decision}.",
    )


def _store(request: Request) -> ApprovalStore:
    store = getattr(request.app.state, "approvals", None)
    if store is None:
        raise HTTPException(status_code=404, detail=NO_SUCH_REQUEST)
    return store


async def _may_decide(state, identity: Identity | None, req: ChangeRequest) -> Identity:
    if identity is None or identity.kind != "user":
        raise HTTPException(status_code=403, detail=ONLY_PEOPLE)
    if identity.person == req.requester.person or identity.actor == req.requester.actor:
        raise HTTPException(status_code=403, detail=NOT_YOUR_OWN)
    await _authorize(state, identity, req.plan.action, req.plan.target)  # Operator there
    return identity


async def _requester_may(state, req: ChangeRequest) -> bool:
    """The check the requester passed when they asked, with their grants as the hub has them
    now (a hub that can't answer raises 503)."""
    now = await state.person_now(req.requester)
    if now is None:  # their account or token is gone
        return False
    target = req.plan.target
    try:
        await authz.authorize(
            now,
            state.registry,
            req.plan.action,
            target.cluster_id,
            target.namespace,
            target.kind_key,
            target.name,
        )
    except authz.NotAllowed:
        return False
    return True


def _reason(body: DecisionIn) -> str | None:
    return (body.reason or "").strip() or None


def _refused(exc: AuditUnavailable) -> HTTPException:
    return HTTPException(status_code=503, detail=no_audit_message(exc))


@router.get("/api/actions/requests")
async def list_requests(request: Request) -> list[RequestOut]:
    """The requests the caller made or may decide, newest first."""
    state = request.app.state
    identity = identity_of(request)
    now = _store(request).clock()
    out = []
    for req in reversed(_store(request).all()):
        mine = identity is not None and identity.person == req.requester.person
        follows = identity is not None and identity.actor in (req.requester.actor, req.decider)
        try:
            await _may_decide(state, identity, req)
            allowed = True
        except HTTPException:
            allowed = False
        if not (mine or allowed):
            continue
        plan = req.plan
        out.append(
            RequestOut(
                id=req.id,
                action=plan.action,
                title=plan.planned.title,
                summary=list(plan.planned.summary),
                target=plan.target,
                kind=plan.spec.kind,
                cluster=plan.cluster,
                diff=plan.diff,
                requester=req.requester.name,
                requester_reason=req.why.get("reason"),
                requested_at=req.requested_at,
                expires_at=req.expires_at,
                status="expired"
                if req.status == "waiting" and req.expires_at <= now
                else req.status,
                decided_by=req.decided_by,
                reason=req.reason,
                message=req.message,
                mine=mine,
                can_decide=allowed and req.status == "waiting" and req.expires_at > now,
                break_glass=req.break_glass,
                job_id=req.job_id if follows else None,
            )
        )
    return out


@router.post("/api/actions/requests/{request_id}/approve")
async def approve(request_id: str, body: DecisionIn, request: Request) -> ApplyOut:
    """Apply the requester's plan exactly as reviewed, with its precondition, the record naming
    the requester and who approved."""
    refuse_assistant(request)
    state, store = request.app.state, _store(request)
    req = store.get(request_id)
    approver = await _may_decide(state, identity_of(request), req)
    target = req.plan.target
    try:
        info = await state.registry.get(target.cluster_id)
    except KeyError:
        pass  # said below, where the request ends
    else:  # the approver applies it: the cluster must be open for them; the request still waits
        await refuse_if_locked(
            state, info, req.plan.action, target.namespace, target.kind_key, target.name
        )
    store.claim(req)
    reason = _reason(body)
    try:
        allowed = await _requester_may(state, req)
        if not allowed:  # nothing runs: the request ends, audited first
            await _review(
                state.audit,
                req,
                approver.actor,
                "no_access",
                reason,
                by=approver,
                message=NO_ACCESS,
            )
    except AuditUnavailable as exc:
        req.status = "waiting"
        raise _refused(exc) from exc
    except BaseException:  # the hub can't answer, or a cancel: the request still waits
        req.status = "waiting"
        raise
    if not allowed:
        store.decided(
            req, "failed", approver.name, reason=reason, message=NO_ACCESS, **_by(approver)
        )
        raise HTTPException(status_code=409, detail=NO_ACCESS)
    try:  # the rule that asked for this approval came from the environment at the review
        moved = (await state.registry.get(req.plan.target.cluster_id)).environment
        moved = moved != req.plan.cluster.environment
    except KeyError:
        moved = True
    except BaseException:  # the hub can't answer, or a cancel: the request still waits
        req.status = "waiting"
        raise
    if moved:
        store.decided(
            req,
            "failed",
            approver.name,
            reason=reason,
            message=ENVIRONMENT_CHANGED,
            **_by(approver),
        )
        raise HTTPException(status_code=409, detail=ENVIRONMENT_CHANGED)
    flag = _sign_in(approver)
    started = True

    def not_started() -> None:
        nonlocal started
        started = False

    try:
        out = await run_plan(
            state,
            req.plan,
            actor=req.requester.actor,
            details={
                **req.why,
                "approved_by": approver.actor,
                "request": req.id,
                "approver_reason": reason,
                **flag,
            },
            not_started=not_started,
        )
    except BaseException as exc:
        if not started:  # nothing applied (no audit, a cancel): the request still waits
            req.status = "waiting"
            raise
        message = exc.detail if isinstance(exc, HTTPException) else "The change failed."
        store.decided(
            req, "failed", approver.name, reason=reason, message=str(message), **_by(approver)
        )
        await _review_logged(state.audit, req, approver, reason)
        raise
    store.decided(
        req, "approved", approver.name, reason=reason, message=out.message, job_id=out.job_id,
        **_by(approver),
    )  # fmt: skip
    if out.job_id is not None:  # who approved it follows its progress, read only
        with suppress(KeyError):  # already forgotten: nothing to follow
            state.jobs.watch(out.job_id, approver.actor)
    await _review_logged(state.audit, req, approver, reason)
    return out


def _by(who: Identity) -> dict:
    return {"decider": who.actor, "break_glass": who.method == "break_glass"}


async def _review_logged(audit, req, approver: Identity, reason) -> None:
    """After the change ran: its own record already names the approver, so a review record
    that can't be written is only logged."""
    try:
        await finish_even_if_cancelled(
            _review(audit, req, approver.actor, "approved", reason, by=approver)
        )
    except AuditUnavailable as exc:
        log.warning("Could not write the review of request %s (%s)", req.id, exc)


@router.post("/api/actions/requests/{request_id}/reject")
async def reject(request_id: str, body: DecisionIn, request: Request) -> dict:
    refuse_assistant(request)
    state, store = request.app.state, _store(request)
    req = store.get(request_id)
    reason = _reason(body)
    if reason is None:
        raise HTTPException(status_code=422, detail=REASON_NEEDED)
    decider = await _may_decide(state, identity_of(request), req)
    await _decide(store, state.audit, req, decider, "rejected", reason)
    return {"status": req.status}


@router.post("/api/actions/requests/{request_id}/withdraw")
async def withdraw(request_id: str, body: DecisionIn, request: Request) -> dict:
    refuse_assistant(request)
    state, store = request.app.state, _store(request)
    req = store.get(request_id)
    identity = identity_of(request)
    if identity is None or identity.person != req.requester.person:
        raise HTTPException(status_code=403, detail=ONLY_REQUESTER)
    await _decide(store, state.audit, req, identity, "withdrawn", _reason(body))
    return {"status": req.status}


async def _decide(
    store: ApprovalStore,
    audit: AuditLog,
    req: ChangeRequest,
    who: Identity,
    decision: Status,
    reason: str | None,
) -> None:
    store.claim(req)
    try:
        await _review(audit, req, who.actor, decision, reason, by=who)
    except AuditUnavailable as exc:
        req.status = "waiting"
        raise _refused(exc) from exc
    except BaseException:
        req.status = "waiting"
        raise
    store.decided(req, decision, who.name, reason=reason, **_by(who))


async def sweep_forever(state) -> None:
    """Expire old requests once a minute, for the app's lifetime."""
    while True:
        await asyncio.sleep(SWEEP_SECONDS)
        try:
            await state.approvals.sweep(state.audit)
        except Exception:  # the next minute tries again
            log.exception("Could not expire approval requests")
