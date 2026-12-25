"""Which role each Cloud UI route needs, and what a caller scoped to environments may see.

A grant is for the whole app or for one environment (its id). Reads need Viewer, changes Admin
(Cloud settings and state backends) unless listed as the Operator's. Someone with only environment
grants gets the same routes over fewer rows: every query of their request is filtered to those
environments, and a route about the whole app is refused."""

from fastapi import HTTPException, Request
from sqlalchemy import event, false, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import with_loader_criteria

from omnikrux.infra import models as m
from omnikrux.infra.places import STATE_SERVICE
from omnikrux.security.identity import forbidden, identity_of, require, scopes

_API = "/api/infra"

# Reads a caller with only environment grants may make: each is answered from filtered rows.
# The rest (coverage, scan, split, codify, questions, account settings) is about the whole app.
SCOPED_READS = frozenset(
    [
        "/environments",
        "/environments/{environment_id}",
        "/environments/{environment_id}/code",
        "/environments/{environment_id}/resources/{address}/fields",
        "/environments/{environment_id}/history",
        "/history/{history_id}",
        "/environments/{environment_id}/drift",
        "/environments/{environment_id}/graph",
        "/environments/{environment_id}/cost",
        "/environments/{environment_id}/incoming",
        "/environments/{environment_id}/place",
        "/environments/{environment_id}/code/archive",
        "/place-moves/{move_id}",
        "/plans/{plan_id}",
        "/plans/{plan_id}/cost",
        "/plans/{plan_id}/output",
        "/overview",
        "/search",
        "/resources/{resource_id}",
        "/resources/{resource_id}/detail",
        "/resources/{resource_id}/changes",
        "/resources/{resource_id}/health",
        "/resources/{resource_id}/access",
        "/canvas",
        "/inventory",
        "/inventory/{type_:path}",
        "/map",
        "/grade",
        "/grade/findings",
        "/grade/rules",
        "/drift/decisions",
        "/drift/decisions/{decision_id}/source",
    ]
)
# v1 only (`api_v1.py`): the accounts that hold what the caller sees, and the schema
SCOPED_READS |= {"/accounts", "/openapi.json"}
VIEWER_WRITES = frozenset({"/paths"})  # a question, asked with a body
OPERATOR_WRITES = frozenset(
    [
        "/refresh",
        "/spend/refresh",
        "/spend/accounts/{account_id}/aws",
        "/spend/{account_id}/limit",
        "/environments",
        "/environments/adopt",
        "/environments/{environment_id}",
        "/environments/{environment_id}/definitions",
        "/environments/{environment_id}/plans",
        "/environments/{environment_id}/drift/{key}",
        "/environments/{environment_id}/code/plan",
        "/environments/{environment_id}/copy",
        "/environments/{environment_id}/copy/preview",
        "/environments/{environment_id}/rebuild",
        "/environments/{environment_id}/rebuild/preview",
        "/environments/{environment_id}/template",
        "/templates/use",
        "/templates/use/preview",
        "/templates/use/cost",
        "/templates/{template_id}",
        "/environments/{environment_id}/resources/{address}/edit",
        "/plans/{plan_id}/apply",
        "/plans/{plan_id}/cancel",
        "/plans/{plan_id}/approve",
        "/plans/{plan_id}/reject",
        "/snapshots/{snapshot_id}/keep",
        "/secrets/{secret_id}/reveal",
        "/drift/check",
        "/drift/decisions/{decision_id}",
        "/drift/expected",
        "/drift/expected/builtin",
        "/drift/expected/{rule_id}",
        "/grade/findings/{finding_id}/dismiss",
        "/grade/findings/{finding_id}/reopen",
        "/grade/findings/{finding_id}/fix",
        "/codify",
        "/codify/{run_id}/cancel",
        "/codify/adopt",
        "/questions/{question_id}",
        "/questions/{question_id}/change",
        "/questions-many",
        "/split",
        "/split/states/{state_id}",
        "/split/merge",
        "/split/states/{state_id}/split",
        "/split/move",
        "/split/states/{state_id}/undo",
        "/split/accept",
        "/agents/{agent_plan_id}/apply",
        "/agents/{agent_plan_id}/approve",
        "/agents/{agent_plan_id}/reject",
        # The assistant's dry runs: the write's own role, since they run its checks (X170).
        "/refresh/plan",
        "/drift/check/plan",
        "/drift/decisions/{decision_id}/plan",
        "/grade/findings/{finding_id}/dismiss/plan",
        "/grade/findings/{finding_id}/reopen/plan",
        "/environments/{environment_id}/plans/plan",
    ]
)


def role_for(method: str, path: str) -> str:
    if method in ("GET", "HEAD") or path in VIEWER_WRITES:
        return "viewer"
    return "operator" if path in OPERATOR_WRITES else "admin"


def _visible(envs: frozenset[str]):
    """The ids of the resources in `envs`: adopted into one, or in a state that became one."""
    resource, state, member = m.Resource.__table__, m.SplitState.__table__, m.SplitMember.__table__
    return select(resource.c.id).where(resource.c.environment_id.in_(envs)).union(
        select(member.c.resource_id)
        .join(state, state.c.id == member.c.state_id)
        .where(state.c.environment_id.in_(envs))
    )  # fmt: skip


def _limit(session: AsyncSession, envs: frozenset[str]) -> None:
    """Every read of `session` from here sees only `envs`, whatever the query."""
    seen = _visible(envs)
    wanted = [(m.Resource, m.Resource.id.in_(seen)), (m.Environment, m.Environment.id.in_(envs))]
    wanted += [
        (table, table.resource_id.in_(seen))
        for table in (m.Properties, m.Detail, m.Change, m.Finding, m.SplitMember, m.Question)
    ]
    wanted += [
        (table, table.environment_id.in_(envs))
        for table in (m.PlaceMove, m.Plan, m.Secret, m.Snapshot, m.SplitState, m.History, m.Drift)
    ]
    wanted.append((m.Group, false()))  # suggestions from tags: adding one is app-wide
    options = [with_loader_criteria(table, where, include_aliases=True) for table, where in wanted]

    def only(state) -> None:
        if state.is_select:
            state.statement = state.statement.options(*options)

    event.listen(session.sync_session, "do_orm_execute", only)


async def _environments(session: AsyncSession, params: dict) -> set[str]:
    """The environments the thing named in the path belongs to."""
    if environment_id := params.get("environment_id"):
        return {environment_id}
    for name, table in (
        ("plan_id", m.Plan),
        ("history_id", m.History),
        ("decision_id", m.Drift),
        ("snapshot_id", m.Snapshot),
        ("secret_id", m.Secret),
        ("move_id", m.PlaceMove),
    ):
        if name in params:
            row = await session.get(table, params[name])
            return {row.environment_id} if row else set()
    resource_id = params.get("resource_id")
    if finding_id := params.get("finding_id"):
        finding = await session.get(m.Finding, finding_id)
        resource_id = finding.resource_id if finding else None
    if not resource_id:
        return set()
    found = {
        await session.scalar(select(m.Resource.environment_id).where(m.Resource.id == resource_id)),
        await session.scalar(
            select(m.SplitState.environment_id)
            .join(m.SplitMember, m.SplitMember.state_id == m.SplitState.id)
            .where(m.SplitMember.resource_id == resource_id)
        ),
    }
    return found - {None}


def path_of(request: Request) -> str:
    return request.scope["route"].path.removeprefix(_API).removeprefix("/v1")  # v1: same rules


async def check(request: Request, session: AsyncSession) -> None:
    """Run before every Cloud UI route, over the session the route will read.

    Only reads are filtered: a change runs over every row, so that code and plans are built
    from the whole picture, and is allowed by the role on the environment it is about."""
    path, method = path_of(request), request.method
    role = role_for(method, path)
    identity = identity_of(request)
    seen = scopes(identity, "infra")
    if not seen.all and not seen.environments:
        require(request, "infra", "viewer")  # no one: 401; no grant here: 403
    if role == "viewer":
        if not seen.all:
            if method != "POST" and path not in SCOPED_READS:
                raise forbidden("infra", "viewer")
            _limit(session, seen.environments)
        return
    # a change: the role on the environment it is about, else on the app
    ids = await _environments(session, request.path_params)
    environments = [e for i in ids if (e := await session.get(m.Environment, i))]
    if not environments:
        require(request, "infra", role)
        return
    if not any(seen.all or seen.sees_environment(e.id) for e in environments):
        raise HTTPException(404, {"code": "not_found", "message": "This no longer exists."})
    if any(e.service == STATE_SERVICE for e in environments):
        role = "admin"  # a state bucket is a state backend
    if not any(scopes(identity, "infra", role).sees_environment(e.id) for e in environments):
        raise forbidden("infra", role, f"{environments[0].service}/{environments[0].name}")
