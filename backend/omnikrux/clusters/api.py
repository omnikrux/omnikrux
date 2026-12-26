import asyncio
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from omnikrux.asyncutil import finish_even_if_cancelled
from omnikrux.audit.store import AuditEntry, AuditUnavailable, actor_of, no_audit_message
from omnikrux.cloud.messages import missing_from_cloud
from omnikrux.cloud.types import NodePool
from omnikrux.clusters.apps import UNKNOWN_STATUS, ClusterStatus
from omnikrux.clusters.kubeconfig import parse_kubeconfig, plain_cluster
from omnikrux.clusters.models import Environment, Provider
from omnikrux.clusters.registry import (
    SOURCE_CLOUD,
    SOURCE_UPLOAD,
    ClusterConflict,
    ClusterInfo,
    Source,
)
from omnikrux.hub.apps import CLUSTER_APPS
from omnikrux.security.identity import HUB_APP, can, identity_of, scopes

router = APIRouter(prefix="/api/clusters")


class NodePoolOut(BaseModel):
    name: str
    count: int | None
    machine_type: str | None
    version: str | None

    @classmethod
    def from_pool(cls, pool: NodePool) -> "NodePoolOut":
        return cls(
            name=pool.name, count=pool.count, machine_type=pool.machine_type, version=pool.version
        )


class CloudLinkOut(BaseModel):
    account_id: str
    account_name: str
    resource_id: str


class ClusterOut(BaseModel):
    id: str
    name: str
    context_name: str
    server: str | None
    original_server: str | None  # the kubeconfig's address when `server` was rewritten, else null
    provider: Provider
    region: str | None
    environment: Environment
    source: Source
    kubernetes_version: str | None
    node_pools: list[NodePoolOut] | None  # null: the cloud couldn't say (unknown, not none)
    node_count: int | None
    cloud: CloudLinkOut | None
    cloud_note: str | None
    state: Literal["unknown", "syncing", "ready", "error"] = "unknown"
    message: str | None = None
    read_only: bool = False  # refuses changes until the person making one unlocks it
    unlocked_until: datetime | None = None  # the caller's own unlock


PERSON_ONLY = {
    "code": "person_only",
    "message": "Only a person signed in here in a browser can open a read-only cluster. The "
    "assistant, agents and API tokens can't.",
}

# A kubeconfig is a few KB; one with many clusters and embedded certificates stays far below.
MAX_KUBECONFIG_CHARS = 4_000_000


class KubeconfigIn(BaseModel):
    kubeconfig: str


class ClusterChangeIn(BaseModel):
    environment: Environment | None = None
    read_only: bool | None = None


def cluster_out(
    info: ClusterInfo,
    *,
    account_name: str | None = None,
    status: ClusterStatus = UNKNOWN_STATUS,
    unlocked_until: datetime | None = None,
) -> ClusterOut:
    """`status`: what the Kubernetes app says of the cluster's connection (unknown while it
    can't say, for example when it isn't running)."""
    is_cloud = info.source == SOURCE_CLOUD
    link = None
    note = None
    if is_cloud and info.cloud_account_id is not None and info.cloud_resource_id is not None:
        if account_name is not None:
            link = CloudLinkOut(
                account_id=info.cloud_account_id,
                account_name=account_name,
                resource_id=info.cloud_resource_id,
            )
        if info.cloud_missing_since is not None:
            note = missing_from_cloud(account_name or "its cloud account")
    return ClusterOut(
        id=info.id,
        name=info.name,
        context_name=info.context_name,
        server=None if is_cloud else info.server,
        original_server=None if is_cloud else info.original_server,
        provider=info.provider,
        region=info.region,
        environment=info.environment,
        source=info.source,
        kubernetes_version=info.kubernetes_version if is_cloud else status.kubernetes_version,
        node_pools=(
            None
            if info.node_pools is None
            else [NodePoolOut.from_pool(pool) for pool in info.node_pools]
        ),
        node_count=info.node_count,
        cloud=link,
        cloud_note=note,
        state=status.state,
        message=status.message,
        read_only=info.read_only,
        unlocked_until=unlocked_until,
    )


@router.get("")
async def list_clusters(request: Request) -> list[ClusterOut]:
    infos = await request.app.state.registry.list()
    identity = identity_of(request)
    # Settings readers see every cluster; anyone else only those a cluster app's grants reach.
    if identity is not None and not can(identity, HUB_APP, "viewer"):
        seen = [scopes(identity, app) for app in CLUSTER_APPS]
        infos = [info for info in infos if any(s.sees_cluster(info.id) for s in seen)]
    account_names = {}
    if any(info.source == SOURCE_CLOUD for info in infos):
        account_names = {
            account.id: account.name for account in await request.app.state.cloud.store.list()
        }
    unlocks = getattr(request.app.state, "unlocks", None)  # the hub's only
    statuses = await request.app.state.apps.statuses([info.id for info in infos])
    return [
        cluster_out(
            info,
            account_name=account_names.get(info.cloud_account_id),
            status=statuses.get(info.id, UNKNOWN_STATUS),
            unlocked_until=unlocks.until(identity, info.id) if unlocks else None,
        )
        for info in infos
    ]


@router.post("/{cluster_id}/retry", status_code=204)
async def retry_cluster(cluster_id: str, request: Request) -> None:
    try:
        await request.app.state.registry.get(cluster_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Unknown cluster") from exc
    await request.app.state.apps.retry(cluster_id)


def refuse_opening(request: Request, info: ClusterInfo) -> None:
    """A token may not end a cluster's read-only switch, nor remove the cluster to add it again
    without: only a person opens a locked cluster."""
    identity = identity_of(request)
    if info.read_only and identity is not None and identity.kind != "user":
        raise HTTPException(status_code=403, detail=PERSON_ONLY)


@router.patch("/{cluster_id}")
async def change_cluster(cluster_id: str, body: ClusterChangeIn, request: Request) -> ClusterOut:
    """Admins only. Production clusters ask for a typed name (and, in compliance mode, more); a
    read-only cluster refuses every change until the person making it unlocks it."""
    state = request.app.state
    try:
        info = await state.registry.get(cluster_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown cluster") from None
    if body.read_only not in (None, info.read_only):
        refuse_opening(request, info)
        details = {"on": body.read_only}
        info = await _change(
            request,
            info,
            "cluster_read_only",
            details,
            lambda: state.registry.set_read_only(cluster_id, body.read_only),
        )
        if not info.read_only and (unlocks := getattr(state, "unlocks", None)):
            await unlocks.lock_all(cluster_id, "The cluster is no longer read only.")
    if body.environment not in (None, info.environment):
        details = {"from": info.environment.value, "to": body.environment.value}
        info = await _change(
            request,
            info,
            "cluster_environment",
            details,
            lambda: state.registry.set_environment(cluster_id, body.environment),
        )
    return cluster_out(info)


async def _change(
    request: Request,
    info: ClusterInfo,
    action: Literal["cluster_environment", "cluster_read_only"],
    details: dict,
    store: Callable[[], Awaitable[ClusterInfo]],
) -> ClusterInfo:
    """One audited change of what OmniKrux keeps about a cluster."""
    audit = request.app.state.audit
    try:
        record = await audit.begin(
            AuditEntry(
                actor_of(request), action, info.id, None, "clusters", info.name, details=details
            )
        )
    except AuditUnavailable as exc:
        raise HTTPException(status_code=503, detail=no_audit_message(exc)) from None
    try:
        info = await store()
    except KeyError:
        await audit.finish(record, "failed", "Unknown cluster")
        raise HTTPException(status_code=404, detail="Unknown cluster") from None
    except Exception:
        await audit.finish(record, "failed", "The change could not be stored.")
        raise
    await audit.finish(record, "succeeded")
    await request.app.state.apps.clusters_changed()
    return info


@router.delete("/{cluster_id}", status_code=204)
async def delete_cluster(cluster_id: str, request: Request) -> None:
    state = request.app.state
    audit = state.audit
    try:
        info = await state.registry.get(cluster_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown cluster") from None
    refuse_opening(request, info)
    try:
        record = await audit.begin(
            AuditEntry(actor_of(request), "cluster_remove", cluster_id, None, "clusters", info.name)
        )
    except AuditUnavailable as exc:
        raise HTTPException(status_code=503, detail=no_audit_message(exc)) from None

    async def remove() -> None:
        async with state.apps.removing(cluster_id=cluster_id):
            try:
                await state.registry.delete(cluster_id)
            except KeyError:
                await audit.finish(record, "failed", "Unknown cluster")
                raise HTTPException(status_code=404, detail="Unknown cluster") from None
            except Exception:  # noqa: BLE001 (the removal could not be committed)
                message = "Couldn't remove this cluster from OmniKrux. Try again."
                await audit.finish(record, "failed", message)
                raise HTTPException(status_code=503, detail=message) from None
            await audit.finish(record, "succeeded")
            if unlocks := getattr(state, "unlocks", None):
                await unlocks.lock_all(cluster_id, "The cluster was removed.")
            await state.apps.forget(cluster_id)

    await finish_even_if_cancelled(remove())


@router.post("/kubeconfig")
async def import_kubeconfig(body: KubeconfigIn, request: Request) -> list[ClusterOut]:
    settings = request.app.state.settings
    audit = request.app.state.audit
    if len(body.kubeconfig) > MAX_KUBECONFIG_CHARS:
        raise HTTPException(
            status_code=413,
            detail="This file is larger than 4 MB, too big for a kubeconfig. Check that you "
            "chose the right file.",
        )
    try:
        contexts = await asyncio.to_thread(  # a large paste takes seconds
            parse_kubeconfig, body.kubeconfig, rewrite_loopback=settings.loopback_rewrite
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # Only the hub answers /api/clusters itself; the Kubernetes app mounts this router without people.
    people = getattr(request.app.state, "people", None)
    if (
        people is not None
        and await people.strict()
        and any(plain_cluster(c.standalone, c.original_server or c.server) for c in contexts)
    ):
        raise HTTPException(
            status_code=422,
            detail="Compliance mode is on: a cluster that skips certificate checks "
            "(insecure-skip-tls-verify) or uses plain http is refused unless it runs on this "
            "machine.",
        )
    names = [ctx.context_name for ctx in contexts]
    try:
        record = await audit.begin(
            AuditEntry(
                actor_of(request),
                "cluster_add",
                "",
                None,
                "clusters",
                ", ".join(names)[:1000] or None,
                details={"source": "kubeconfig", "contexts": names},
            )
        )
    except AuditUnavailable as exc:
        raise HTTPException(status_code=503, detail=no_audit_message(exc)) from None
    try:
        infos = await request.app.state.registry.upsert_contexts(contexts, source=SOURCE_UPLOAD)
    except ClusterConflict as exc:
        await audit.finish(record, "failed", str(exc))
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception:
        await audit.finish(record, "failed", "The clusters could not be stored.")
        raise
    await audit.finish(record, "succeeded")
    await request.app.state.apps.clusters_changed()  # open watch sockets pick up new clusters
    return [cluster_out(info) for info in infos]
