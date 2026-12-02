"""The hub's internal routes (its internal port only, with the join key): apps register, read
the clusters, borrow a cluster's credentials and write the audit log here."""

import logging
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from omnikrux.audit.store import (
    Action,
    AppAuditEntry,
    AuditEntry,
    AuditLog,
    AuditUnavailable,
    Outcome,
)
from omnikrux.clusters.registry import info_json
from omnikrux.hub import HUB_VERSION
from omnikrux.hub.address import public_address
from omnikrux.hub.apps import AppDirectory, Heartbeat, HeartbeatRefused
from omnikrux.kube.connections import ClusterConnections, cloud_kube_error
from omnikrux.kube.tokens import CloudClusterUnavailable, ClusterUnavailable

log = logging.getLogger(__name__)
router = APIRouter(prefix="/internal", include_in_schema=False)

AppId = str  # checked by pattern where it is taken
_APP_ID = r"^[a-z][a-z0-9-]{0,31}$"


@router.post("/apps/heartbeat")
async def heartbeat(beat: Heartbeat, request: Request) -> dict[str, str]:
    directory: AppDirectory = request.app.state.directory
    try:
        app = await directory.heartbeat(beat)
    except HeartbeatRefused as exc:
        log.warning("Refused %s's heartbeat: %s", beat.id, exc.message)
        raise HTTPException(status_code=409, detail=exc.message) from None
    return {"hub_version": HUB_VERSION, "state": app.state(directory.now())}


@router.get("/public-address")
async def internal_public_address(request: Request) -> dict[str, str]:
    return {"address": await public_address(request.app.state)}


@router.get("/clusters")
async def clusters(request: Request) -> list[dict]:
    return [info_json(info) for info in await request.app.state.registry.list()]


@router.get("/clusters/{cluster_id}")
async def cluster(cluster_id: str, request: Request) -> dict:
    try:
        return info_json(await request.app.state.registry.get(cluster_id))
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown_cluster") from None


class CredentialsIn(BaseModel):
    reject: str | None = Field(default=None, max_length=65536)  # a token the cluster refused


@router.post("/clusters/{cluster_id}/credentials")
async def credentials(cluster_id: str, body: CredentialsIn, request: Request) -> dict[str, Any]:
    """The cluster's kubeconfig and, when it signs in through a cloud or a login command, a
    fresh bearer token in place of that login. The app keeps it in memory only."""
    connections: ClusterConnections = request.app.state.connections
    cloud = await request.app.state.registry.is_cloud(cluster_id)
    try:
        kubeconfig, token, cloud_token = await connections.lend(cluster_id, reject=body.reject)
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown_cluster") from None
    except ClusterUnavailable as exc:
        raise _unavailable(exc.message, cloud or isinstance(exc, CloudClusterUnavailable))
    except Exception as exc:  # noqa: BLE001 (said in plain words, never the exception's text)
        if cloud:
            raise _unavailable(cloud_kube_error("sign in to the cluster", exc=exc).message, True)
        log.warning("Couldn't sign in to cluster %s (%s)", cluster_id, type(exc).__name__)
        raise _unavailable(
            f"Couldn't sign in to the cluster ({type(exc).__name__}).", False
        ) from None
    return {
        "kubeconfig": kubeconfig,
        "token": token.value if token else None,
        "expires_at": token.expires_at.isoformat() if token and token.expires_at else None,
        "cloud": cloud or cloud_token,
    }


def _unavailable(message: str, cloud: bool) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={"code": "cluster_unavailable", "message": message, "cloud": cloud},
    )


class AuditIn(BaseModel):
    by: str = Field(pattern=_APP_ID)  # the app that will finish the record
    scope: Literal["cluster", "app"]
    actor: str = Field(max_length=200)
    action: Action
    kind: str = Field(max_length=200)
    name: str | None = Field(default=None, max_length=1000)
    cluster_id: str | None = Field(default=None, max_length=200)
    namespace: str | None = Field(default=None, max_length=1000)
    details: dict | None = None
    diff: str | None = None
    cluster_name: str | None = None
    provider: str | None = None
    app: Literal["monitoring", "email", "calendar"] | None = None  # for scope "app"


@router.post("/audit")
async def audit_begin(body: AuditIn, request: Request) -> dict[str, int]:
    audit: AuditLog = request.app.state.audit
    try:
        if body.scope == "cluster":
            if body.cluster_id is None:
                raise HTTPException(status_code=422, detail="cluster_id is needed")
            record = await audit.begin(
                AuditEntry(
                    actor=body.actor,
                    action=body.action,
                    cluster_id=body.cluster_id,
                    namespace=body.namespace,
                    kind=body.kind,
                    name=body.name,
                    details=body.details,
                    diff=body.diff,
                    cluster_name=body.cluster_name,
                    provider=body.provider,
                ),
                opened_by=body.by,
            )
        else:
            if body.app is None:
                raise HTTPException(status_code=422, detail="app is needed")
            record = await audit.begin_app(
                AppAuditEntry(
                    actor=body.actor,
                    app=body.app,
                    action=body.action,
                    kind=body.kind,
                    name=body.name,
                    details=body.details,
                    diff=body.diff,
                ),
                opened_by=body.by,
            )
    except AuditUnavailable as exc:
        raise HTTPException(
            status_code=503, detail={"code": "audit_unavailable", "reason": exc.reason}
        ) from None
    return {"id": record}


class FinishIn(BaseModel):
    outcome: Outcome
    message: str | None = None


@router.post("/audit/{record_id}/finish")
async def audit_finish(record_id: int, body: FinishIn, request: Request) -> dict[str, bool]:
    audit: AuditLog = request.app.state.audit
    return {"finished": await audit.finish(record_id, body.outcome, body.message)}


class FinishOpenIn(BaseModel):
    action: Action
    cluster_id: str
    namespace: str | None
    name: str
    outcome: Outcome
    message: str | None = None


@router.post("/audit/finish-open")
async def audit_finish_open(body: FinishOpenIn, request: Request) -> dict[str, bool]:
    audit: AuditLog = request.app.state.audit
    return {"found": await audit.finish_open(**body.model_dump())}
