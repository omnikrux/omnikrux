"""`/internal/wazuh/...`: the Wazuh reads and plans Security asks for through the hub relay (the
relay lets only Security ask). All POST with a JSON body, since the relay drops query strings.
Reads may come from Security's scanner with no person; a plan needs the person, whose Operator
role the action pipeline checks. Refusals are HTTP errors with `{code, message}`."""

import asyncio
import re
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from omnikrux.actions import authz
from omnikrux.actions.pipeline import PlanOut, Target, make_plan
from omnikrux.actions.wazuh import AgentsAction, ConfigAction, InstallAction
from omnikrux.appkit import HubAnswered
from omnikrux.audit.store import AuditEntry, AuditUnavailable, actor_of
from omnikrux.kube.http import KUBE_ERRORS
from omnikrux.kubernetes.security import words
from omnikrux.kubernetes.wazuh import found, reads
from omnikrux.kubernetes.wazuh import manifests as m
from omnikrux.resources.kinds import object_name_problem
from omnikrux.security import compliance
from omnikrux.security.identity import identity_of, refuse_assistant, scopes

router = APIRouter(prefix="/internal/wazuh", include_in_schema=False)

HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}")
AGENT_ID = re.compile(r"\d{3,8}")


def _refuse(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


class Logins(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api: str = Field(max_length=500)
    indexer: str = Field(max_length=500)
    api_user: str = Field(max_length=500)
    indexer_user: str = Field(max_length=500)


class Place(BaseModel):
    """A Wazuh that was already running: Security holds this in its link and sends it with each read."""

    model_config = ConfigDict(extra="forbid")
    namespace: str = Field(max_length=63)
    manager_service: str = Field(max_length=253)
    indexer_service: str = Field(max_length=253)
    ca_pem: str = Field(max_length=20_000)
    logins: Logins


class ClusterIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cluster_id: str = Field(min_length=1, max_length=200)
    target: Place | None = None


class AgentsIn(ClusterIn):
    offset: int = Field(0, ge=0, le=1_000_000)
    limit: int = Field(500, ge=1, le=500)


class AlertsIn(ClusterIn):
    since: datetime
    min_level: int = Field(0, ge=0, le=16)
    size: int = Field(100, ge=1, le=500)
    agent_id: str | None = None


class SinceIn(ClusterIn):
    since: datetime


class IndexIn(ClusterIn):
    events: list[dict[str, Any]] = Field(max_length=500)


class PlanIn(ClusterIn):
    kind: Literal["install", "agents", "config"]
    namespace: str = Field("wazuh", max_length=63)
    service_type: Literal["ClusterIP", "NodePort", "LoadBalancer"] = "ClusterIP"
    agents_on_nodes: bool = True
    agent_group: str = "default"
    enrollment_password: str | None = Field(None, max_length=128)
    manager_address: str | None = None
    source_id: str | None = None
    block: str | None = Field(None, max_length=64_000)
    secret_files: dict[str, str] = Field(default_factory=dict, max_length=20)


async def _cluster(request: Request, cluster_id: str, read):
    """`read(api)` on the cluster, its failures in words."""
    state = request.app.state
    try:
        async with state.connections.api(cluster_id) as api:
            return await read(api)
    except KeyError:
        raise _refuse(404, "unknown_cluster", "OmniKrux doesn't know this cluster.") from None
    except reads.WazuhUnreachable as exc:
        raise _refuse(502, "wazuh_unreachable", exc.message) from None
    except (*KUBE_ERRORS, HubAnswered) as exc:
        cloud = await state.registry.is_cloud(cluster_id)
        message = words(exc, "read the cluster", cloud=cloud)
        raise _refuse(502, "unreachable", message) from None


async def _wazuh(request: Request, cluster_id: str, ask, target: Place | None = None):
    """`ask(wazuh)` on the Wazuh OmniKrux installed on the cluster, or on `target`."""
    for name in (target.manager_service, target.indexer_service) if target else ():
        if problem := object_name_problem(name, target.namespace):
            raise _refuse(422, "invalid", problem)

    async def read(api):
        place = target.model_dump() if target else None
        async with reads.opened(api, request.app.state.connections, cluster_id, place) as wazuh:
            return await ask(wazuh)

    return await _cluster(request, cluster_id, read)


@router.post("/check")
async def check(body: ClusterIn, request: Request) -> dict:
    return await _cluster(request, body.cluster_id, reads.check)


@router.post("/state")
async def state(body: ClusterIn, request: Request) -> dict:
    if body.target:
        return await _wazuh(request, body.cluster_id, reads.target_state, body.target)
    return await _cluster(request, body.cluster_id, reads.state)


@router.post("/agents")
async def agents(body: AgentsIn, request: Request) -> dict:
    return await _wazuh(
        request, body.cluster_id, lambda w: reads.agents(w, body.offset, body.limit), body.target
    )


@router.post("/alerts")
async def alerts(body: AlertsIn, request: Request) -> dict:
    if body.agent_id is not None and not AGENT_ID.fullmatch(body.agent_id):
        raise _refuse(422, "bad_agent", "An agent id is three to eight digits.")
    return await _wazuh(
        request,
        body.cluster_id,
        lambda w: reads.alerts(w, body.since, body.min_level, body.size, body.agent_id),
        body.target,
    )


@router.post("/source-counts")
async def source_counts(body: SinceIn, request: Request) -> dict:
    return await _wazuh(
        request, body.cluster_id, lambda w: reads.source_counts(w, body.since), body.target
    )


@router.post("/index")
async def index(body: IndexIn, request: Request) -> dict:
    if not body.events:
        return {"written": 0, "errors": 0}
    return await _wazuh(
        request, body.cluster_id, lambda w: reads.index(w, body.events), body.target
    )


class NoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CredentialsIn(ClusterIn):
    namespace: str = Field(max_length=63)
    manager_service: str = Field(max_length=253)
    indexer_service: str = Field(max_length=253)
    reason: str | None = Field(None, max_length=compliance.REASON_MAX)


@router.post("/find")
async def find(_: NoBody, request: Request) -> dict:
    """Wazuh already running on the clusters this person may read: names only, no values."""
    state, identity = request.app.state, identity_of(request)
    items, not_checked = [], []

    async def look(cluster):
        try:
            async with asyncio.timeout(5), state.connections.api(cluster.id) as api:
                return cluster, await found.find(api)
        except (TimeoutError, KeyError):
            return cluster, "It did not answer in time."
        except ValueError:
            return cluster, "It gave an answer OmniKrux could not read."
        except (*KUBE_ERRORS, HubAnswered) as exc:
            cloud = await state.registry.is_cloud(cluster.id)
            return cluster, words(exc, "look at the cluster", cloud=cloud)

    seen = scopes(identity, authz.APP)
    clusters = [
        c for c in await state.registry.list() if identity is None or seen.sees_cluster(c.id)
    ]
    for cluster, got in await asyncio.gather(*(look(c) for c in clusters)):
        if isinstance(got, str):
            not_checked.append({"cluster_id": cluster.id, "cluster": cluster.name, "reason": got})
        else:
            items += [
                {**i, "cluster_id": cluster.id, "cluster": cluster.name}
                for i in got
                if authz.sees(identity, cluster.id, i["namespace"])
            ]
    return {"items": items, "not_checked": not_checked}


@router.post("/credentials")
async def credentials(body: CredentialsIn, request: Request) -> dict:
    """The logins of a found Wazuh, for the administrator who links it. The Secrets are read only
    after the audit record is written, and only for a person who may act in that namespace (as a
    Secret reveal does). The values go back to Security and nowhere else: they are not logged."""
    refuse_assistant(request)
    state, identity = request.app.state, identity_of(request)
    if identity is None:
        raise _refuse(403, "needs_person", "Reading logins needs the person who asks for it.")
    for name in (body.manager_service, body.indexer_service):
        if problem := object_name_problem(name, body.namespace):
            raise _refuse(422, "invalid", problem)
    try:
        cluster = await state.registry.get(body.cluster_id)
    except KeyError:
        raise _refuse(404, "unknown_cluster", "OmniKrux doesn't know this cluster.") from None
    try:
        await authz.authorize(
            identity, state.registry, "wazuh_credentials", body.cluster_id, body.namespace,
            "secrets", None,
        )  # fmt: skip
    except authz.NotAllowed as exc:
        raise exc.http() from None
    on = await compliance.is_on(state)
    entry = AuditEntry(
        actor=actor_of(request), action="wazuh_credentials", cluster_id=body.cluster_id,
        namespace=body.namespace, kind="secrets", name="wazuh",
        details=compliance.reason_details(on, body.reason),
    )  # fmt: skip
    try:
        audit_id = await state.audit.begin(entry)
    except AuditUnavailable:
        raise _refuse(
            503, "audit_unavailable", "The audit log is not available, so no Secret was read."
        ) from None

    async def read(api):
        return await found.read_logins(api, body.namespace, body.manager_service)

    try:
        got = await _cluster(request, body.cluster_id, read)
    except Exception:  # whatever failed, the record says so; the person sees the error
        await state.audit.finish(audit_id, "failed", "The Secrets could not be read.")
        raise
    if not await state.audit.finish(
        audit_id, "succeeded", "Secrets read: " + ", ".join(got["read"])
    ):
        raise _refuse(503, "audit_unavailable", "The audit log could not be closed, so nothing is returned.")  # fmt: skip
    return {**got, "cluster": cluster.name}


def _problem(body: PlanIn) -> str | None:
    if problem := object_name_problem(body.namespace, None):
        return f"Namespace: {problem}"
    if not m.GROUP.fullmatch(body.agent_group):
        return "An agent group is letters, digits, dots, dashes and underscores."
    if body.kind == "agents" and not HOST.fullmatch(body.manager_address or ""):
        return "Give the address agents use to reach the Wazuh manager."
    if body.kind == "config":
        if not m.SOURCE_ID.fullmatch(body.source_id or ""):
            return "A source id is letters, digits and . _ : @ / -, at most 200, never two dashes."
        if problem := m.block_problem(body.block or ""):
            return problem
        if bad := [n for n in body.secret_files if not m.SECRET_NAME.fullmatch(n)]:
            return f"A secret file name is letters, digits, dots, dashes and underscores: {bad[0]}"
        if any(len(v) > 64_000 for v in body.secret_files.values()):
            return "A secret file is over 64 KB."
        if sum(len(v) for v in body.secret_files.values()) > 400_000:  # a Secret holds 1 MiB
            return "The secret files are over 400 KB together."
    return None


@router.post("/plan")
async def plan(body: PlanIn, request: Request) -> PlanOut:
    identity = identity_of(request)
    if identity is None:
        raise _refuse(403, "needs_person", "A Wazuh plan needs the person who asks for it.")
    if problem := _problem(body):
        raise _refuse(422, "invalid", problem)
    params: dict = {"agent_group": body.agent_group}
    if body.kind == "install":
        handler, name = InstallAction(), "wazuh_install"
        target = Target(cluster_id=body.cluster_id, kind_key="namespaces", name=body.namespace)
        params |= {
            "service_type": body.service_type,
            "agents_on_nodes": body.agents_on_nodes,
            "enrollment_password": body.enrollment_password,
        }
    else:  # Operator on the whole cluster: authz.WHOLE_CLUSTER, checked by make_plan
        installed = await _cluster(request, body.cluster_id, reads.find_install)
        namespace = installed["metadata"]["namespace"] if installed else body.namespace
        if body.kind == "agents":
            handler, name = AgentsAction(), "wazuh_agents"
            target = Target(
                cluster_id=body.cluster_id,
                kind_key="daemonsets.apps",
                namespace=namespace,
                name=m.AGENT,
            )
            params |= {
                "manager_address": body.manager_address,
                "enrollment_password": body.enrollment_password,
            }
        else:
            if installed is None:
                raise _refuse(
                    404, "not_installed", "No Wazuh OmniKrux installed is on this cluster."
                )
            handler, name = ConfigAction(), "wazuh_config"
            target = Target(
                cluster_id=body.cluster_id,
                kind_key="configmaps",
                namespace=namespace,
                name=m.MANAGER_CONFIG,
            )
            params |= {
                "source_id": body.source_id,
                "block": body.block,
                "secret_files": body.secret_files,
            }
    try:
        return await make_plan(
            request.app.state,
            actor=actor_of(request),
            identity=identity,
            action=name,
            handler=handler,
            target=target,
            params=params,
        )
    except HTTPException as exc:
        if isinstance(exc.detail, dict):
            raise
        raise _refuse(exc.status_code, "plan_refused", str(exc.detail)) from None
