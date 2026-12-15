"""`/internal/falco/{cluster_id}/...` and `/internal/events/{cluster_id}`: the detection reads and
the Falco install plan Security asks for through the hub relay (the relay lets only Security ask).
Bodies are JSON, since the relay drops query strings. Reads may come from Security's scanner with
no person; the plan needs the person, whose Operator role on the whole cluster the action
pipeline checks. Refusals are HTTP errors with `{code, message}`."""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from omnikrux.actions.falco import SELF_RUN, InstallAction
from omnikrux.actions.pipeline import PlanOut, Target, make_plan
from omnikrux.audit.store import actor_of
from omnikrux.kubernetes.falco import manifests as m
from omnikrux.kubernetes.falco import reads
from omnikrux.kubernetes.wazuh.routes import _cluster, _refuse
from omnikrux.security.identity import identity_of

router = APIRouter(include_in_schema=False)


class PageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    after: str | None = Field(None, max_length=100_000)


class AlertsIn(PageIn):
    limit: int = Field(200, ge=1, le=500)


class EventsIn(PageIn):
    limit: int = Field(500, ge=1, le=1000)


class PlanIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    k8saudit: bool = False


async def _read(request: Request, cluster_id: str, read):
    try:
        return await _cluster(request, cluster_id, read)
    except reads.BadCursor:
        raise _refuse(422, "invalid", "This cursor isn't one OmniKrux gave.") from None


async def _self_run(request: Request, cluster_id: str) -> bool:
    try:
        return (await request.app.state.registry.get(cluster_id)).provider.value in SELF_RUN
    except KeyError:
        raise _refuse(404, "unknown_cluster", "OmniKrux doesn't know this cluster.") from None


@router.get("/internal/falco/{cluster_id}/state")
async def state(cluster_id: str, request: Request) -> dict:
    self_run = await _self_run(request, cluster_id)
    return await _read(request, cluster_id, lambda api: reads.state(api, self_run))


@router.post("/internal/falco/{cluster_id}/alerts")
async def alerts(cluster_id: str, body: AlertsIn, request: Request) -> dict:
    answer = await _read(request, cluster_id, lambda api: reads.alerts(api, body.after, body.limit))
    if answer is None:
        raise _refuse(404, "not_installed", "No Falco is on this cluster.")
    return answer


@router.post("/internal/events/{cluster_id}")
async def events(cluster_id: str, body: EventsIn, request: Request) -> dict:
    return await _read(request, cluster_id, lambda api: reads.events(api, body.after, body.limit))


@router.post("/internal/falco/{cluster_id}/plan")
async def plan(cluster_id: str, body: PlanIn, request: Request) -> PlanOut:
    identity = identity_of(request)
    if identity is None:
        raise _refuse(403, "needs_person", "A Falco plan needs the person who asks for it.")
    if body.k8saudit and not await _self_run(request, cluster_id):
        raise _refuse(
            422, "invalid", "Only a cluster whose API server you run can send Falco its audit log."
        )
    # Operator on the whole cluster: a namespace target with no namespace (authz).
    target = Target(cluster_id=cluster_id, kind_key="namespaces", name=m.NAMESPACE)
    try:
        return await make_plan(
            request.app.state,
            actor=actor_of(request),
            identity=identity,
            action="falco_install",
            handler=InstallAction(),
            target=target,
            params={"k8saudit": body.k8saudit},
        )
    except HTTPException as exc:
        if isinstance(exc.detail, dict):
            raise
        raise _refuse(exc.status_code, "plan_refused", str(exc.detail)) from None
