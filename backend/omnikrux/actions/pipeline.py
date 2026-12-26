"""The action pipeline: every change to a cluster is planned on the server, confirmed by the
user, written to the audit log, and only then applied, exactly as planned.

`POST /api/actions/plan` reads the live object through the action's handler and keeps the plan
(cluster, namespace, kind, name and the handler's preconditions) on the server for 300 s.
`POST /api/actions/{plan_id}/apply` takes nothing but the plan id and the typed confirmation, so
it can only ever act on what the user reviewed; the plan is used once. No audit, no change: if
the audit record can't be written, the handler is never called. Every handler's apply carries a
Kubernetes precondition, so an object that changed since the plan answers with the conflict
copy instead of being changed."""

import asyncio
import copy
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Literal, Protocol

import aiohttp
from fastapi import APIRouter, HTTPException, Request
from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException
from pydantic import BaseModel, ConfigDict, Field

from omnikrux.actions import authz
from omnikrux.actions.authz import NotAllowed
from omnikrux.actions.jobs import JobOut, JobRunner
from omnikrux.actions.lock import refuse_if_locked
from omnikrux.actions.needs_person import asks_gitops, needs_person
from omnikrux.asyncutil import finish_even_if_cancelled
from omnikrux.audit.store import (
    AuditEntry,
    AuditLog,
    AuditUnavailable,
    actor_of,
    no_audit_message,
)
from omnikrux.clusters.models import Environment
from omnikrux.kube.connections import ClusterConnections, kube_error_message
from omnikrux.kube.http import KUBE_ERRORS, call_json
from omnikrux.kube.pods import REQUEST_TIMEOUT
from omnikrux.kube.tokens import CloudAnswerLost
from omnikrux.resources.catalog import KindNotServed
from omnikrux.resources.kinds import (
    HELM_RELEASES,
    KindSpec,
    is_kind_key,
    object_name_problem,
    target_problem,
)
from omnikrux.resources.yaml_out import (
    LAST_APPLIED,
    diff_text,
    is_secret_resource,
    mask_env_values,
    to_yaml,
)
from omnikrux.security import compliance
from omnikrux.security.identity import Identity, identity_of, refuse_assistant

log = logging.getLogger(__name__)

router = APIRouter()

PLAN_TTL_SECONDS = 300
# The browser selects at most MAX_DELETE_SELECTION resources to delete at once.
MAX_DELETE_SELECTION = 50
# The server holds at most this many open delete reviews per actor: room for two full selections,
# so a review left open elsewhere (another tab, a discard that didn't arrive) never blocks one.
MAX_OPEN_DELETE_PLANS = 2 * MAX_DELETE_SELECTION
OPEN_DELETES_LIMIT = (
    f"{MAX_OPEN_DELETE_PLANS} delete reviews are already open. Close the delete dialogs open in "
    "other browser tabs, or wait 5 minutes for unused reviews to expire, then try again."
)
CONFLICT_STATUS = 409
MAX_STORED_PLANS = 500  # open plans of every actor together
MAX_PLANS_PER_ACTOR = 150  # above the 100 delete reviews, so the oldest of one actor goes first
TOO_MANY_PLANS = (
    "Too many reviews are open. Wait 5 minutes for unused ones to expire, then try again."
)

ENVIRONMENT_CHANGED = (
    "This cluster's environment changed since the review. Review the change again."
)
EXPIRED = "This change expired or was already applied. Review it again."
CONFLICT = "{kind} {name} changed since you reviewed this change. Review it again."
TYPE_TO_CONFIRM = "Type {name} to confirm"
PRODUCTION = "This is a production cluster."
HIDDEN_CHANGE = "The kubectl.kubernetes.io/last-applied-configuration annotation changes too; the review hides it."
CANCELLED = "The request stopped before the cluster answered; the change may or may not be made."
ONLY_PLAN_ID = "An apply takes only the plan id and the typed confirmation."
HELM_READ_ONLY = "Helm releases are read-only in OmniKrux. Use helm to change them."
SECRET_EDIT = (
    "Secrets can't be edited in OmniKrux: their values never reach the browser. "
    "Use kubectl to change them."
)

# Deleting or draining one of these, or anything on a production cluster, needs the name typed.
TYPED_KINDS = frozenset(
    {
        "namespaces",
        "nodes",
        "persistentvolumes",
        "persistentvolumeclaims",
        "customresourcedefinitions.apiextensions.k8s.io",
    }
)
TYPED_ACTIONS = frozenset({"delete", "drain"})
# A JSON-patch `test` op that didn't hold, as the API server words it (a 422).
_TEST_FAILED = re.compile(r"\btest(?:ing value \S+)? failed")

ActionName = Literal[
    "create",
    "edit",
    "scale",
    "restart",
    "rollback",
    "delete",
    "cordon",
    "uncordon",
    "drain",
    "evict",
    "suspend",
    "resume",
    "run_now",
    "argo_refresh",
    "argo_sync",
    "flux_reconcile",
]


# --- what the browser sends and gets ------------------------------------------------------


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    cluster_id: str = Field(min_length=1)
    kind_key: str = Field(min_length=1)
    namespace: str | None = None  # None for cluster-scoped kinds
    name: str = Field(min_length=1)


class Origin(BaseModel):
    """Where a plan came from: the Assistant's proposal that prepared it (spec D20)."""

    model_config = ConfigDict(extra="forbid")

    assistant_proposal: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: ActionName
    target: Target
    params: dict = {}
    origin: Origin | None = None


class Diff(BaseModel):
    before: str
    after: str


class ClusterRef(BaseModel):
    id: str
    name: str
    provider: str
    environment: str


class PlanOut(BaseModel):
    plan_id: str
    action: str
    target: Target
    kind: str  # the target's Kind on the plan's cluster ("Deployment"), for the dialog to name
    cluster: ClusterRef  # the plan's cluster: what the dialog names, whatever is selected
    title: str
    summary: list[str]
    warnings: list[str]
    blocked: list[str]  # non-empty: the plan can't be applied
    diff: Diff | None
    confirm_text: str | None  # the text to type before applying; None: no typing
    apply_label: str
    expires_at: datetime
    needs_reason: bool = False  # compliance mode, on a production cluster
    # a create or edit that can give rights or open something: an agent never applies it alone
    needs_person: bool = False
    origin: Origin | None = None


class ApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirm_text: str | None = None
    # asked for on production clusters while compliance mode is on
    reason: str | None = Field(default=None, max_length=compliance.REASON_MAX)


class ApplyOut(BaseModel):
    # started: a job carries on (see job_id); pending: waits for a second person (request_id)
    outcome: Literal["succeeded", "started", "pending"]
    message: str
    job_id: str | None
    audit_id: int
    request_id: str | None = None
    # an object the change made, for the page to link to: {kind_key, namespace, name}
    opens: dict | None = None


# --- what handlers implement --------------------------------------------------------------


@dataclass(kw_only=True)
class Planned:
    title: str
    summary: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    blocked: list[str] = field(default_factory=list)
    # The object as it is now and as the change leaves it (None: it doesn't exist then). The
    # pipeline renders both sides itself with `to_yaml`, masking a Secret by the kind's resource
    # (whatever the dicts carry), so no handler hands over YAML text and no value reaches a plan
    # or an audit diff. Both None: the plan has no diff.
    before: dict | None = None
    after: dict | None = None
    typed: bool = False  # the handler asks for the name to be typed, whatever the rule says
    # compliance mode holds this change for a second person on every cluster, not only production
    second_person: bool = False
    apply_label: str
    # The handler's own precondition data (uid, resourceVersion, the body to PUT, ...): kept on
    # the server with the plan and handed back to `apply`, never sent to the browser.
    state: dict = field(default_factory=dict)


@dataclass
class Applied:
    message: str
    job_id: str | None = None  # set when a job finishes the audit record itself
    opens: dict | None = None  # an object the change made, for the page to link to


@dataclass(kw_only=True)
class ApplyContext:
    api: ApiClient  # the plan's cluster, and only that
    connections: ClusterConnections
    jobs: JobRunner | None = None  # runs what an apply leaves going (a drain)
    audit: AuditLog
    audit_id: int
    actor: str


class ActionHandler(Protocol):
    kinds: frozenset[str] | None  # the kind keys it acts on; None: any served kind

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        """Read the live object and work out the change. Raise ActionError to refuse.
        `cluster` is the plan's cluster, for copy that names it."""
        ...

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        """Make exactly the planned change, with a Kubernetes precondition."""
        ...


ACTIONS: dict[str, ActionHandler] = {}


def register(name: str, handler: ActionHandler) -> None:
    ACTIONS[name] = handler


class ActionError(Exception):
    """A handler's refusal, in plain words, answered with `status`."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# --- the plan store -----------------------------------------------------------------------


@dataclass(frozen=True)
class StoredPlan:
    action: str
    handler: ActionHandler  # the handler that planned it applies it
    target: Target
    cluster: ClusterRef
    spec: KindSpec
    planned: Planned
    diff: Diff | None  # rendered from `planned` by `render_diff`: what the user reviewed
    confirm_text: str | None
    actor: str
    checked: bool = False  # planned for a signed-in Kubernetes caller: checked again at apply
    origin: dict | None = None  # `Origin` as a dict: lands in the audit record's details


class PlanStore:
    """Plans by id, each kept `ttl` seconds and used once.

    `take` is the only way to use a plan: it removes the plan under a lock, so of any number of
    concurrent applies of one plan exactly one gets it."""

    def __init__(
        self,
        ttl: float = PLAN_TTL_SECONDS,
        *,
        clock: Callable[[], float] = time.monotonic,
        id_prefix: str = "",
    ):
        """`id_prefix` starts every plan id, so the hub can tell which app holds a plan."""
        self.ttl = ttl
        self._clock = clock
        self._id_prefix = id_prefix
        self._plans: dict[str, tuple[float, StoredPlan]] = {}  # id -> (deadline, plan)
        self._lock = threading.Lock()
        self._taken: dict[str, float] = {}  # id -> deadline of a plan being applied

    def _purge(self, now: float) -> None:
        for old in [k for k, (deadline, _) in self._plans.items() if deadline <= now]:
            del self._plans[old]
        for old in [k for k, deadline in self._taken.items() if deadline <= now]:
            del self._taken[old]

    def put(self, plan: StoredPlan, *, limit: int | None = None) -> str | None:
        """Keep the plan; None (nothing kept) when the actor already has `limit` open plans of
        that action."""
        plan_id = self._id_prefix + secrets.token_urlsafe(16)
        with self._lock:
            now = self._clock()
            self._purge(now)
            if limit is not None and self._open(plan.actor, plan.action) >= limit:
                return None
            mine = [k for k, (_, p) in self._plans.items() if p.actor == plan.actor]
            if len(mine) >= MAX_PLANS_PER_ACTOR:  # one actor never pushes out another's reviews
                del self._plans[mine[0]]  # dicts keep insertion order: the oldest
            if len(self._plans) >= MAX_STORED_PLANS:
                return None
            self._plans[plan_id] = (now + self.ttl, plan)
        return plan_id

    def open_count(self, actor: str, action: str) -> int:
        with self._lock:
            return self._open(actor, action)

    def _open(self, actor: str, action: str) -> int:
        now = self._clock()
        return sum(
            1
            for deadline, plan in self._plans.values()
            if deadline > now and plan.actor == actor and plan.action == action
        )

    def discard(self, plan_id: str, actor: str) -> None:
        """Drop the actor's unused plan (the browser closed its review); others are kept."""
        with self._lock:
            entry = self._plans.get(plan_id)
            if entry is not None and entry[1].actor == actor:
                del self._plans[plan_id]

    def peek(self, plan_id: str) -> StoredPlan | None:
        """The plan, without using it up; None when missing or expired."""
        with self._lock:
            self._purge(self._clock())
            entry = self._plans.get(plan_id)
            return entry[1] if entry is not None else None

    def take(self, plan_id: str) -> StoredPlan | None:
        """The plan, used up; None when missing, expired or already taken."""
        with self._lock:
            self._purge(self._clock())
            entry = self._plans.pop(plan_id, None)
            if entry is not None:
                self._taken[plan_id] = entry[0]
            return entry[1] if entry is not None else None

    def put_back(self, plan_id: str, plan: StoredPlan) -> None:
        """Give a plan taken for an apply that never started back, for its remaining time."""
        with self._lock:
            deadline = self._taken.pop(plan_id, None)
            if deadline is not None and deadline > self._clock():
                self._plans[plan_id] = (deadline, plan)


# --- diffs --------------------------------------------------------------------------------


def _without_last_applied(obj: dict) -> dict:
    """What the review shows leaves out the kubectl bookkeeping copy of the whole object; what is
    sent to the cluster and what the audit keeps are untouched (this copy is for display only)."""
    notes = (obj.get("metadata") or {}).get("annotations")
    if not isinstance(notes, dict) or LAST_APPLIED not in notes:
        return obj
    out = {
        **obj,
        "metadata": {
            **obj["metadata"],
            "annotations": {k: v for k, v in notes.items() if k != LAST_APPLIED},
        },
    }
    if not out["metadata"]["annotations"]:
        del out["metadata"]["annotations"]
    return out


def _last_applied(obj: dict | None) -> object:
    return (((obj or {}).get("metadata") or {}).get("annotations") or {}).get(LAST_APPLIED)


def hidden_change(planned: Planned) -> list[str]:
    """The review hides the last-applied copy, so a change there is said in words: the name only,
    never what it holds."""
    if planned.before is None or planned.after is None:
        return []
    if _last_applied(planned.before) == _last_applied(planned.after):
        return []
    return [HIDDEN_CHANGE]


def render_diff(spec: KindSpec, planned: Planned, *, audit: bool = False) -> Diff | None:
    """Both sides of the change as the user reviews them; a Secret's values masked because the
    kind's resource is secrets, even when the handler's dicts don't say they are Secrets.
    `audit`: the copy for the audit trail, which also hides secret-looking env values."""
    if planned.before is None and planned.after is None:
        return None
    secret = is_secret_resource(spec)
    before, after = planned.before, planned.after
    if audit:
        before, after = mask_env_values(before, after, configmap=spec.key == "configmaps")

    def side(obj: dict | None) -> str:
        if obj is not None and not audit:
            obj = _without_last_applied(obj)
        return "" if obj is None else to_yaml(obj, secret=secret)

    return Diff(before=side(before), after=side(after))


def _audit_diff(spec: KindSpec, planned: Planned) -> str | None:
    """The diff stored in the audit record (a thread: big objects are slow to dump and diff)."""
    diff = render_diff(spec, planned, audit=True)
    return diff_text(diff.before, diff.after) if diff else None


# --- rules --------------------------------------------------------------------------------


def needs_typed_confirmation(action: str, environment: str, kind_key: str, handler: bool) -> bool:
    return handler or (
        action in TYPED_ACTIONS
        and (environment == Environment.PRODUCTION or kind_key in TYPED_KINDS)
    )


def _kube_texts(exc: ApiException) -> list[str]:
    """The Status message and its causes' messages."""
    try:
        body = json.loads(exc.body or "")
    except (ValueError, TypeError):
        return []
    if not isinstance(body, dict):
        return []
    texts = [body.get("message")]
    causes = (
        (body.get("details") or {}).get("causes") if isinstance(body.get("details"), dict) else []
    )
    texts += [c.get("message") for c in causes or [] if isinstance(c, dict)]
    return [t for t in texts if isinstance(t, str)]


def is_conflict(exc: BaseException) -> bool:
    """The object changed since the plan: a 409 (resourceVersion or uid precondition), or a 422
    for a JSON-patch `test` op that no longer holds."""
    if not isinstance(exc, ApiException):
        return False
    if exc.status == CONFLICT_STATUS:
        return True
    return exc.status == 422 and any(_TEST_FAILED.search(t) for t in _kube_texts(exc))


JSON_PATCH = "application/json-patch+json"
_MISSING = object()


def _value_at(doc: object, pointer: str) -> object:
    """The value a JSON pointer (RFC 6901) names; _MISSING when nothing is there."""
    for raw in pointer.split("/")[1:]:
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(doc, dict) and token in doc:
            doc = doc[token]
        elif isinstance(doc, list) and token.isdigit() and int(token) < len(doc):
            doc = doc[int(token)]
        else:
            return _MISSING
    return doc


async def json_patch(api: ApiClient, path: str, ops: list[dict]) -> dict:
    """PATCH one object with JSON-patch `ops`, whose `test` ops are the apply's precondition.

    A real API server answers a patch whose `test` op fails with a bare 422 (the Status has no
    message or causes naming the test), the same as for any other refused patch. So on a 422 the
    object is read again and the `test` ops are checked against it: one that no longer holds is
    the object having changed since the review, raised as the 409 conflict."""
    try:
        return await call_json(
            api, "PATCH", path, timeout=REQUEST_TIMEOUT, body=ops, content_type=JSON_PATCH
        )
    except ApiException as exc:
        if exc.status != 422:
            raise
        try:
            live = await call_json(api, "GET", path, timeout=REQUEST_TIMEOUT)
        except KUBE_ERRORS:
            raise exc from None  # what the user reads is the patch's refusal
        if any(
            op.get("op") == "test" and _value_at(live, op.get("path", "")) != op.get("value")
            for op in ops
        ):
            raise ApiException(
                status=CONFLICT_STATUS, reason="a test of the patch no longer holds"
            ) from exc
        raise


def _where(target: Target) -> str:
    return f"{target.namespace}/{target.name}" if target.namespace else target.name


UNANSWERED = (
    "The cluster didn't answer in time; the change may or may not have been made. "
    "Refresh and look before you try again."
)


def _unanswered(exc: Exception) -> bool:
    """The request may have reached the cluster and only its answer got lost: no answer, or a
    gateway's. A connection that never opened sent nothing."""
    if isinstance(exc, ApiException):
        return exc.status in (502, 504)  # not 500: a failing webhook refuses with it
    lost = isinstance(exc, (TimeoutError, aiohttp.ClientError, CloudAnswerLost))
    return lost and not isinstance(exc, aiohttp.ClientConnectorError)


def _failure(exc: Exception, action: str, spec: KindSpec, target: Target) -> HTTPException:
    """A handler's failure as a plain HTTP answer."""
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, ActionError):
        return HTTPException(status_code=exc.status, detail=exc.message)
    if is_conflict(exc):
        return HTTPException(
            status_code=CONFLICT_STATUS, detail=CONFLICT.format(kind=spec.kind, name=target.name)
        )
    status = 502
    if isinstance(exc, ApiException) and exc.status in (403, 404):
        status = exc.status
    elif isinstance(exc, ApiException) and exc.status in (400, 422):
        status = 422
    elif not isinstance(exc, KUBE_ERRORS):
        log.warning("Could not %s %s (%s)", action, spec.key, type(exc).__name__)
    verb = action.removeprefix("argo_").removeprefix("flux_")
    words = f"{verb} {spec.kind} {_where(target)}"
    return HTTPException(status_code=status, detail=kube_error_message(exc, words))


async def _authorize(state, identity: Identity | None, action: str, target: Target) -> None:
    try:
        await authz.authorize(
            identity,
            state.registry,
            action,
            target.cluster_id,
            target.namespace,
            target.kind_key,
            target.name,
        )
    except NotAllowed as exc:
        raise exc.http() from exc


# Compliance mode (G0 setting 15): a production change by one signed-in person waits for a second.
NEEDS_SECOND = "Production change: a second person with Operator here must approve it."
NEEDS_SECOND_ANY = "Compliance mode: a second person with Operator here must approve it."
ASK_LABEL = "Ask for approval"
PERSON_APPLIES = "Only a person can apply this. An agent or an API token can prepare it."
BREAK_GLASS = "break-glass, no second person"


async def approval_mode(
    state, identity: Identity | None, environment: str, *, always: bool = False
) -> Literal["wait", "break_glass"] | None:
    """How a change to a cluster in `environment` goes: None at once as always, "wait" for a
    second person, "break_glass" at once but said in the audit and a notice. The switch is read
    from the hub each time; a hub that can't answer raises 503. An app without a request store
    (Monitoring) and a caller without an identity (the all-in-one process) never wait. `always`:
    the change waits on any environment (a Wazuh install, S6)."""
    if (
        identity is None
        or (environment != Environment.PRODUCTION and not always)
        or getattr(state, "approvals", None) is None
        or not await compliance.is_on(state)
    ):
        return None
    return "break_glass" if identity.method == "break_glass" else "wait"


async def send_notice(state, title: str, target: Target, level: str = "info") -> None:
    """A notice through the hub, seen only by people whose grant covers the target; a hub that
    doesn't take it is logged, never a reason to undo the change."""
    notify = getattr(state, "notify", None)
    if notify is None:
        return
    body = {
        "app": "kubernetes",
        "title": title[:200],
        "link": "/#/kubernetes",
        "level": level,
        "cluster": target.cluster_id,
        "namespace": target.namespace,
    }
    try:
        await notify(body)
    except Exception as exc:  # noqa: BLE001 (logged; the change or request stands)
        log.warning("Could not send a notice through the hub (%s)", type(exc).__name__)


async def _open_api(stack: AsyncExitStack, connections: ClusterConnections, cluster_id: str):
    try:
        return await stack.enter_async_context(connections.api(cluster_id))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown cluster") from exc
    except Exception as exc:  # e.g. a missing exec plugin, said in words
        detail = kube_error_message(exc, "connect to the cluster")
        raise HTTPException(status_code=502, detail=detail) from exc


# --- routes -------------------------------------------------------------------------------


@router.post("/api/actions/plan")
async def plan_action(body: PlanIn, request: Request) -> PlanOut:
    state = request.app.state
    target = body.target
    handler = ACTIONS.get(body.action)
    if handler is None:
        raise HTTPException(status_code=422, detail=f"OmniKrux can't {body.action} yet.")
    if not is_kind_key(target.kind_key) or (
        handler.kinds is not None and target.kind_key not in handler.kinds
    ):
        raise HTTPException(status_code=422, detail=f"Can't {body.action} {target.kind_key}.")
    # Refused here, whatever a handler would do: helm-releases are Helm's Secrets, and an edit
    # of a Secret would be made from masked YAML.
    if target.kind_key == HELM_RELEASES:
        raise HTTPException(status_code=422, detail=HELM_READ_ONLY)
    if body.action == "edit" and target.kind_key == "secrets":
        raise HTTPException(status_code=422, detail=SECRET_EDIT)
    # Handlers join names into API paths: nothing but a Kubernetes name gets that far.
    if (problem := object_name_problem(target.name, target.namespace)) is not None:
        raise HTTPException(status_code=422, detail=problem)
    return await make_plan(
        state,
        actor=actor_of(request),
        identity=identity_of(request),
        action=body.action,
        handler=handler,
        target=target,
        params=body.params,
        limit=MAX_OPEN_DELETE_PLANS if body.action == "delete" else None,
        origin=body.origin.model_dump() if body.origin else None,
    )


async def make_plan(
    state,
    *,
    actor: str,
    action: str,
    handler: ActionHandler,
    target: Target,
    params: dict,
    limit: int | None = None,
    identity: Identity | None = None,
    origin: dict | None = None,
) -> PlanOut:
    """Plan `action` on `target` with `handler` for `actor` and keep the plan (`state` is the
    app's state, read now: its plan store, registry, catalog and connections).

    `POST /api/actions/plan` calls it after its own checks of what the browser asked for. The
    server calls it directly for changes it builds itself (with handlers that aren't in
    `ACTIONS`, so the browser can never ask for them); the plan applies through the same
    `POST /api/actions/{plan_id}/apply`, audit first. The caller has checked the target's name
    (`object_name_problem`). `limit`: the most open plans of that action the actor may hold.
    `identity`: the signed-in caller whose Kubernetes roles are checked (the Monitoring app's
    server-built plans pass none: its own checks come with its sign-in work). `origin`: the
    Assistant proposal that prepared it, kept for the audit record."""
    await _authorize(state, identity, action, target)
    if limit is not None and state.plans.open_count(actor, action) >= limit:
        raise HTTPException(status_code=429, detail=OPEN_DELETES_LIMIT)
    try:
        info = await state.registry.get(target.cluster_id)
        spec: KindSpec = await state.catalog.spec(target.cluster_id, target.kind_key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown cluster") from exc
    except KindNotServed as exc:
        raise HTTPException(status_code=404, detail=exc.message) from exc
    except Exception as exc:  # unreachable, or discovery failed: said in words
        detail = kube_error_message(exc, "read which kinds the cluster serves")
        raise HTTPException(status_code=502, detail=detail) from exc
    await refuse_if_locked(state, info, action, target.namespace, spec.key, target.name)
    if (problem := target_problem(spec, target.name, target.namespace)) is not None:
        raise HTTPException(status_code=422, detail=problem)

    cluster = ClusterRef(
        id=info.id, name=info.name, provider=info.provider.value, environment=info.environment.value
    )
    async with AsyncExitStack() as stack:
        api = await _open_api(stack, state.connections, target.cluster_id)
        try:
            planned = await handler.plan(api, spec, target, copy.deepcopy(params), cluster=cluster)
        except Exception as exc:
            raise _failure(exc, action, spec, target) from exc

    typed = needs_typed_confirmation(action, cluster.environment, spec.key, planned.typed)
    warnings = [*planned.warnings, *hidden_change(planned)]
    if cluster.environment == Environment.PRODUCTION and PRODUCTION not in warnings:
        warnings.insert(0, PRODUCTION)
    apply_label = planned.apply_label
    if (
        await approval_mode(state, identity, cluster.environment, always=planned.second_person)
        == "wait"
    ):
        production = PRODUCTION in warnings
        warnings.insert(int(production), NEEDS_SECOND if production else NEEDS_SECOND_ANY)
        apply_label = ASK_LABEL
    stored = StoredPlan(
        action=action,
        handler=handler,
        target=target,
        cluster=cluster,
        spec=spec,
        planned=planned,
        diff=await asyncio.to_thread(render_diff, spec, planned),
        confirm_text=target.name if typed else None,
        actor=actor,
        checked=identity is not None,
        origin=origin,
    )
    # Before the plan is stored: an unreachable hub must not leave it holding a place.
    production = cluster.environment == Environment.PRODUCTION
    needs_reason = production and await compliance.is_on(state)
    plans: PlanStore = state.plans
    # The assistant only describes a change: the browser re-plans it as the person, so its plans
    # are never stored (they would fill the places humans need) and carry no id.
    dry = identity is not None and identity.kind == "assistant"
    plan_id = "" if dry else plans.put(stored, limit=limit)
    if plan_id is None:  # other reviews filled the last places while this one was made
        raise HTTPException(
            status_code=429, detail=OPEN_DELETES_LIMIT if limit is not None else TOO_MANY_PLANS
        )
    return PlanOut(
        needs_reason=needs_reason,
        needs_person=needs_person(
            action, spec.group, spec.kind, target, planned.before, planned.after
        ),
        plan_id=plan_id,
        action=action,
        target=target,
        kind=spec.kind,
        cluster=cluster,
        title=planned.title,
        summary=list(planned.summary),
        warnings=warnings,
        blocked=list(planned.blocked),
        diff=stored.diff,
        confirm_text=stored.confirm_text,
        apply_label=apply_label,
        expires_at=datetime.now(UTC) + timedelta(seconds=plans.ttl),
        origin=origin,
    )


@router.delete("/api/actions/{plan_id}", status_code=204)
async def discard_plan(plan_id: str, request: Request) -> None:
    """The browser closed a review it won't apply; an unknown or used plan is fine too."""
    request.app.state.plans.discard(plan_id, actor_of(request))


@router.post("/api/actions/{plan_id}/apply")
async def apply_action(plan_id: str, body: ApplyIn, request: Request) -> ApplyOut:
    if request.query_params:  # nothing about the target can come from the browser
        raise HTTPException(status_code=422, detail=ONLY_PLAN_ID)
    refuse_assistant(request)
    state = request.app.state
    plans: PlanStore = state.plans
    actor = actor_of(request)
    # Checked before the plan is used up, so a typo doesn't cost the user their review.
    seen = plans.peek(plan_id)
    if seen is None or seen.actor != actor:
        raise HTTPException(status_code=404, detail=EXPIRED)
    if seen.planned.blocked:
        raise HTTPException(status_code=422, detail=" ".join(seen.planned.blocked))
    if seen.confirm_text is not None and body.confirm_text != seen.confirm_text:
        raise HTTPException(status_code=422, detail=TYPE_TO_CONFIRM.format(name=seen.confirm_text))
    try:  # the approval rule comes from the environment: a change since the review voids it
        info = await state.registry.get(seen.target.cluster_id)
    except KeyError:
        raise HTTPException(status_code=404, detail=EXPIRED) from None
    if info.environment != seen.cluster.environment:
        raise HTTPException(status_code=409, detail=ENVIRONMENT_CHANGED)
    # Checked again: grants may have changed since the review. A plan the Monitoring app built
    # carries no caller to check (its own checks come with its sign-in work).
    identity = identity_of(request) if seen.checked else None
    gitops = asks_gitops(seen.action, seen.planned.before, seen.planned.after)
    if gitops and identity is not None and identity.kind != "user":
        raise HTTPException(status_code=403, detail=PERSON_APPLIES)
    await _authorize(state, identity, seen.action, seen.target)
    # Before the plan is used up: an unlock makes the same review usable.
    await refuse_if_locked(
        state, info, seen.action, seen.target.namespace, seen.spec.key, seen.target.name
    )
    mode = await approval_mode(
        state, identity, seen.cluster.environment, always=seen.planned.second_person
    )
    why: dict = {}
    if seen.cluster.environment == Environment.PRODUCTION:
        why = compliance.reason_details(await compliance.is_on(state), body.reason)
    stored = plans.take(plan_id)  # the one use: of concurrent applies, exactly one gets it
    if stored is None:
        raise HTTPException(status_code=404, detail=EXPIRED)

    def put_back() -> None:
        plans.put_back(plan_id, stored)

    if mode == "wait":
        return await state.approvals.hold(state, stored, identity, why=why, put_back=put_back)
    details = {**why, "approval": BREAK_GLASS} if mode == "break_glass" else why
    out = await run_plan(state, stored, actor=actor, details=details, not_started=put_back)
    if mode == "break_glass":
        where = "production" if seen.cluster.environment == Environment.PRODUCTION else "a cluster"
        title = f"{identity.name} changed {where} with break-glass: {stored.planned.title}"
        await send_notice(state, title, stored.target, "warning")
    return out


async def stored_audit_diff(stored: StoredPlan) -> str | None:
    """The diff the audit trail keeps for `stored` (a thread: big objects are slow to diff)."""
    return (
        await asyncio.to_thread(_audit_diff, stored.spec, stored.planned) if stored.diff else None
    )


async def run_plan(
    state,
    stored: StoredPlan,
    *,
    actor: str,
    details: dict,
    not_started: Callable[[], None],
) -> ApplyOut:
    """Apply a used-up plan exactly as reviewed: audit first, then the handler. `details` join
    the record's; `not_started` runs when nothing was applied (no audit, a cancel before the
    change), so the caller can keep the plan usable."""
    target, spec, planned = stored.target, stored.spec, stored.planned
    audit: AuditLog = state.audit
    try:
        audit_diff = await stored_audit_diff(stored)
    except BaseException:  # a cancel or a bug here changed nothing: the review stays usable
        not_started()
        raise
    entry = AuditEntry(
        actor=actor,
        action=stored.action,
        cluster_id=target.cluster_id,
        namespace=target.namespace,
        kind=target.kind_key,
        name=target.name,
        details={
            "title": planned.title,
            "summary": list(planned.summary),
            **({"origin": stored.origin} if stored.origin else {}),
            **details,
        },
        diff=audit_diff,
    )
    begun: list[int] = []

    async def begin() -> None:
        begun.append(await audit.begin(entry))

    try:
        await finish_even_if_cancelled(begin())
    except AuditUnavailable as exc:  # no audit, no change: the review stays usable
        not_started()
        raise HTTPException(status_code=503, detail=no_audit_message(exc)) from exc
    except asyncio.CancelledError:  # nothing was applied: the review stays usable
        not_started()
        if begun:
            await finish_even_if_cancelled(
                audit.finish(begun[0], "failed", "The request stopped before the change started.")
            )
        raise
    audit_id = begun[0]

    applied = None
    closed = False  # the record already says how it ended
    try:
        async with AsyncExitStack() as stack:
            api = await _open_api(stack, state.connections, target.cluster_id)
            ctx = ApplyContext(
                api=api,
                connections=state.connections,
                jobs=getattr(state, "jobs", None),
                audit=audit,
                audit_id=audit_id,
                actor=actor,
            )
            try:
                applied = await stored.handler.apply(ctx, target, spec, planned)
            except Exception as exc:
                if _unanswered(exc):
                    closed = True
                    await finish_even_if_cancelled(audit.finish(audit_id, "unknown", UNANSWERED))
                    raise HTTPException(status_code=504, detail=UNANSWERED) from exc
                raise _failure(exc, stored.action, spec, target) from exc
    except HTTPException as exc:
        if not closed:
            await finish_even_if_cancelled(audit.finish(audit_id, "failed", str(exc.detail)))
        raise
    except asyncio.CancelledError:  # cancelled mid-apply: whether the change landed isn't known
        # a started job finishes the record itself
        if not closed and (applied is None or applied.job_id is None):
            await finish_even_if_cancelled(audit.finish(audit_id, "unknown", CANCELLED))
        raise
    except Exception as exc:  # a bug or a client error nobody mapped: not "may or may not"
        if applied is not None:  # the change landed; only closing the client failed
            log.warning("closing the client after %s failed: %s", stored.action, exc)
        else:
            log.exception("%s of %s %s failed", stored.action, target.kind_key, target.name)
            message = f"The {stored.action} failed unexpectedly ({type(exc).__name__})."
            await finish_even_if_cancelled(audit.finish(audit_id, "failed", message))
            raise HTTPException(status_code=500, detail=message) from exc

    if applied.job_id is not None:  # the job finishes the record
        return ApplyOut(
            outcome="started", message=applied.message, job_id=applied.job_id, audit_id=audit_id
        )
    await finish_even_if_cancelled(audit.finish(audit_id, "succeeded", applied.message))
    return ApplyOut(
        outcome="succeeded",
        message=applied.message,
        job_id=None,
        audit_id=audit_id,
        opens=applied.opens,
    )


# --- jobs ---------------------------------------------------------------------------------

NO_SUCH_JOB = "This job isn't known: it ended more than an hour ago, or the console restarted."


def _jobs(request: Request) -> JobRunner:
    jobs = getattr(request.app.state, "jobs", None)
    if jobs is None:
        raise HTTPException(status_code=404, detail=NO_SUCH_JOB)
    return jobs


@router.get("/api/actions/jobs/{job_id}")
async def get_job(job_id: str, request: Request) -> JobOut:
    try:
        return _jobs(request).get(job_id, actor=actor_of(request))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=NO_SUCH_JOB) from exc


@router.post("/api/actions/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request) -> JobOut:
    """Stop a running job; what it already did stays done (a drain's node stays cordoned)."""
    refuse_assistant(request)
    try:
        return await _jobs(request).cancel(job_id, actor=actor_of(request))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=NO_SUCH_JOB) from exc
