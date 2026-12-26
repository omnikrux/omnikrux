import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast

import yaml
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.cloud.endpoints import CloudEndpoints, InvalidClusterEndpoint
from omnikrux.cloud.messages import CLOUD_CLUSTER_ENDPOINT_INVALID
from omnikrux.cloud.models import DiscoveredRecord, DiscoverySnapshot, lock_account
from omnikrux.cloud.types import (
    KUBE_PROVIDER,
    CloudClusterRef,
    CloudProvider,
    DiscoveredCluster,
    NodePools,
    pools_from_json,
    pools_json,
)
from omnikrux.clusters.kubeconfig import (
    CLUSTER_FILES,
    USER_FILES,
    ParsedContext,
    parse_kubeconfig,
    pasted_problem,
)
from omnikrux.clusters.models import ClusterRecord, Environment, Provider
from omnikrux.kube.tokens import CloudClusterUnavailable, ClusterUnavailable
from omnikrux.security.secrets import SecretBox

Source = Literal["file", "upload", "cloud"]
SOURCE_FILE: Source = "file"
SOURCE_UPLOAD: Source = "upload"
SOURCE_CLOUD: Source = "cloud"


def _names_files(config: dict) -> bool:
    """An upload stored before uploads were refused file paths, a proxy or a gke login may still have
    one."""
    users = [(entry or {}).get("user") or {} for entry in config.get("users") or []]
    clusters = [(entry or {}).get("cluster") or {} for entry in config.get("clusters") or []]
    return (
        any(key in user for user in users for key in (*USER_FILES, "auth-provider"))
        or any(key in cluster for cluster in clusters for key in CLUSTER_FILES)
        or any(pasted_problem(cluster, user) for cluster in clusters for user in users)
    )


_ENV_ORDER = {Environment.PRODUCTION: 0, Environment.DEVELOPMENT: 1, Environment.UNKNOWN: 2}

log = logging.getLogger(__name__)


class ClusterConflict(ValueError):
    """An upload names a context that was already uploaded for a different server."""


class DiscoveryChanged(Exception):
    """The discovery row changed while cluster access was being prepared."""


@dataclass(frozen=True)
class ClusterInfo:
    id: str
    name: str
    context_name: str
    server: str
    original_server: str | None
    provider: Provider
    region: str | None
    environment: Environment
    source: str = "file"
    kubernetes_version: str | None = None
    node_pools: NodePools = ()
    node_count: int | None = None
    cloud_account_id: str | None = None
    cloud_resource_id: str | None = None
    cloud_missing_since: datetime | None = None
    read_only: bool = False  # refuses changes until the person making one unlocks it


def info_json(info: ClusterInfo) -> dict:
    """A cluster as the hub sends it to an app (no kubeconfig in it)."""
    out = {
        **{k: getattr(info, k) for k in ClusterInfo.__dataclass_fields__},
        "provider": info.provider.value,
        "environment": info.environment.value,
        "node_pools": json.loads(pools_json(info.node_pools)),
        "cloud_missing_since": (
            info.cloud_missing_since.isoformat() if info.cloud_missing_since else None
        ),
    }
    if not info.read_only:  # an app older than the switch fails on a locked cluster only
        del out["read_only"]
    return out


def info_from_json(data: dict) -> ClusterInfo:
    missing = data.get("cloud_missing_since")
    return ClusterInfo(
        **{
            **data,
            "provider": Provider(data["provider"]),
            "environment": Environment(data["environment"]),
            "node_pools": pools_from_json(json.dumps(data.get("node_pools"))),
            "cloud_missing_since": datetime.fromisoformat(missing) if missing else None,
        }
    )


def _info(row: ClusterRecord) -> ClusterInfo:
    return ClusterInfo(
        id=row.id,
        name=row.name,
        context_name=row.context_name,
        server=row.server,
        original_server=row.original_server,
        provider=Provider(row.provider),
        region=row.region,
        environment=Environment(row.environment),
        source=row.source,
        kubernetes_version=row.kubernetes_version,
        node_pools=pools_from_json(row.node_pools),
        node_count=row.node_count,
        cloud_account_id=row.cloud_account_id,
        cloud_resource_id=row.cloud_resource_id,
        cloud_missing_since=(
            row.cloud_missing_since.replace(tzinfo=UTC)
            if row.cloud_missing_since is not None
            else None
        ),
        read_only=row.read_only,
    )


async def _read_only(session: AsyncSession, server: str) -> bool:
    """A cluster added a second time stays read only: another record is no way around the lock.

    shortcut: the same address written differently counts as another cluster, compare the clusters'
    own ids when that matters."""
    found = select(ClusterRecord.id).where(ClusterRecord.server == server, ClusterRecord.read_only)
    return await session.scalar(found.limit(1)) is not None


class ClusterRegistry:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        box: SecretBox,
        *,
        endpoints: CloudEndpoints | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._box = box
        self._endpoints = endpoints or CloudEndpoints()

    async def upsert_from_kubeconfig(
        self, text: str, *, rewrite_loopback: bool, source: Source
    ) -> list[ClusterInfo]:
        return await self.upsert_contexts(
            parse_kubeconfig(text, rewrite_loopback=rewrite_loopback), source=source
        )

    async def upsert_contexts(
        self, contexts: Sequence[ParsedContext], *, source: Source
    ) -> list[ClusterInfo]:
        """Store each context, all or nothing. A file context updates its record in place even
        when its server moved (a re-created kind cluster); an upload never silently replaces
        another server's cluster: that raises `ClusterConflict` and stores nothing."""
        out: list[ClusterInfo] = []
        async with self._sessionmaker() as session:
            for ctx in contexts:
                blob = self._box.encrypt(yaml.safe_dump(ctx.standalone).encode())
                row = (
                    await session.execute(
                        select(ClusterRecord).where(
                            ClusterRecord.source == source,
                            ClusterRecord.context_name == ctx.context_name,
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    row = ClusterRecord(
                        name=ctx.context_name,
                        source=source,
                        context_name=ctx.context_name,
                        server=ctx.server,
                        original_server=ctx.original_server,
                        provider=ctx.provider.value,
                        region=None,
                        environment=ctx.environment.value,
                        kubeconfig_encrypted=blob,
                        read_only=await _read_only(session, ctx.server),
                    )
                    session.add(row)
                else:
                    if source == SOURCE_UPLOAD and row.server != ctx.server:
                        raise ClusterConflict(
                            f"A cluster called {ctx.context_name} was already uploaded for"
                            f" {row.server}. Remove it first to replace it."
                        )
                    row.kubeconfig_encrypted = blob
                    row.server = ctx.server
                    row.original_server = ctx.original_server
                    row.provider = ctx.provider.value
                    # environment stays: the name's guess, or what an admin set since
                await session.flush()
                out.append(_info(row))
            await session.commit()
        return out

    async def reconcile_files(self, seen: set[str]) -> list[str]:
        """Delete `file` clusters whose context is no longer in any kubeconfig file; their ids."""
        async with self._sessionmaker() as session:
            gone = (
                await session.execute(
                    select(ClusterRecord.id, ClusterRecord.context_name).where(
                        ClusterRecord.source == SOURCE_FILE,
                        ClusterRecord.context_name.not_in(seen),
                    )
                )
            ).all()
            if not gone:
                return []
            ids = [cluster_id for cluster_id, _ in gone]
            await session.execute(delete(ClusterRecord).where(ClusterRecord.id.in_(ids)))
            await session.commit()
        log.warning(
            "Removed %d cluster(s) whose context is no longer in the kubeconfig files: %s",
            len(gone),
            ", ".join(sorted(name for _, name in gone)),
        )
        return ids

    async def upsert_cloud_cluster(
        self,
        ref: CloudClusterRef,
        found: DiscoveredCluster,
        *,
        server: str,
        ca_data: str | None,
        environment: Environment,
        discovery: DiscoverySnapshot | None = None,
    ) -> ClusterInfo:
        self._endpoints.validate_cluster_server(ref.provider, server)
        name = ref.resource_id
        cluster = {"server": server}
        if ca_data is not None:
            cluster["certificate-authority-data"] = ca_data
        config = {
            "apiVersion": "v1",
            "kind": "Config",
            "current-context": name,
            "clusters": [{"name": name, "cluster": cluster}],
            "users": [{"name": name, "user": {}}],
            "contexts": [{"name": name, "context": {"cluster": name, "user": name}}],
        }
        blob = self._box.encrypt(yaml.safe_dump(config).encode())
        async with self._sessionmaker.begin() as session:
            if await lock_account(session, ref.account_id) != ref.provider:
                raise KeyError(ref.account_id)
            discovered = None
            if discovery is not None:
                discovered = await session.get(DiscoveredRecord, discovery.id)
                if (
                    discovered is None
                    or discovered.account_id != ref.account_id
                    or discovered.resource_id != ref.resource_id
                    or discovered.missing_since is not None
                    or discovered.why_not is not None
                    or discovered.private
                    or discovery.last_seen != discovered.last_seen.replace(tzinfo=UTC)
                    or discovery.state != discovered.state
                    or discovery.cluster_id != discovered.cluster_id
                ):
                    raise DiscoveryChanged
            row = await session.scalar(
                select(ClusterRecord).where(
                    ClusterRecord.source == SOURCE_CLOUD, ClusterRecord.context_name == name
                )
            )
            if row is None:
                read_only = await _read_only(session, server)
                row = ClusterRecord(source=SOURCE_CLOUD, context_name=name, read_only=read_only)
                session.add(row)
            elif row.cloud_account_id != ref.account_id:
                raise DiscoveryChanged
            row.name = ref.name
            row.server = server
            row.provider = KUBE_PROVIDER[ref.provider].value
            row.region = ref.region
            # A tag may raise it to production; it never lowers what an admin set.
            if row.environment is None or environment == Environment.PRODUCTION:
                row.environment = environment.value
            row.kubeconfig_encrypted = blob
            row.cloud_account_id = ref.account_id
            row.cloud_resource_id = ref.resource_id
            row.cloud_details = json.dumps(ref.details)
            row.kubernetes_version = found.kubernetes_version
            row.node_pools = pools_json(found.node_pools)
            row.node_count = found.node_count
            row.cloud_missing_since = None
            await session.flush()
            if discovered is not None:
                discovered.state = "added"
                discovered.cluster_id = row.id
            return _info(row)

    async def cloud_ref(self, cluster_id: str) -> CloudClusterRef | None:
        async with self._sessionmaker() as session:
            row = await self._row(session, cluster_id)
            if row.source != SOURCE_CLOUD:
                return None
            return CloudClusterRef(
                account_id=cast(str, row.cloud_account_id),
                provider=_cloud_provider(row),
                resource_id=cast(str, row.cloud_resource_id),
                name=row.name,
                region=cast(str, row.region),
                details=json.loads(row.cloud_details or "{}"),
            )

    async def set_environment(self, cluster_id: str, environment: Environment) -> ClusterInfo:
        async with self._sessionmaker.begin() as session:
            row = await self._row(session, cluster_id)
            row.environment = environment.value
            return _info(row)

    async def set_read_only(self, cluster_id: str, read_only: bool) -> ClusterInfo:
        async with self._sessionmaker.begin() as session:
            row = await self._row(session, cluster_id)
            row.read_only = read_only
            return _info(row)

    async def delete(self, cluster_id: str) -> None:
        async with self._sessionmaker.begin() as session:
            removed = await session.scalar(
                delete(ClusterRecord)
                .where(ClusterRecord.id == cluster_id)
                .returning(ClusterRecord.id)
            )
            if removed is None:
                raise KeyError(cluster_id)
            await session.execute(
                update(DiscoveredRecord)
                .where(DiscoveredRecord.cluster_id == cluster_id)
                .values(state="dismissed", cluster_id=None)
            )

    async def list(self) -> list[ClusterInfo]:
        async with self._sessionmaker() as session:
            rows = (await session.execute(select(ClusterRecord))).scalars().all()
        infos = [_info(r) for r in rows]
        return sorted(infos, key=lambda c: (_ENV_ORDER[c.environment], c.name))

    async def _row(self, session: AsyncSession, cluster_id: str) -> ClusterRecord:
        row = await session.get(ClusterRecord, cluster_id)
        if row is None:
            raise KeyError(cluster_id)
        return row

    async def get(self, cluster_id: str) -> ClusterInfo:
        async with self._sessionmaker() as session:
            return _info(await self._row(session, cluster_id))

    async def is_cloud(self, cluster_id: str) -> bool:
        async with self._sessionmaker() as session:
            row = await session.get(ClusterRecord, cluster_id)
            return row is not None and row.source == SOURCE_CLOUD

    async def get_kubeconfig(self, cluster_id: str) -> dict:
        async with self._sessionmaker() as session:
            row = await self._row(session, cluster_id)
            config = yaml.safe_load(self._box.decrypt(row.kubeconfig_encrypted))
            if row.source == SOURCE_CLOUD:
                try:
                    self._endpoints.validate_cluster_server(
                        _cloud_provider(row), config["clusters"][0]["cluster"]["server"]
                    )
                except (KeyError, IndexError, TypeError, InvalidClusterEndpoint):
                    raise CloudClusterUnavailable(CLOUD_CLUSTER_ENDPOINT_INVALID) from None
            if row.source == SOURCE_UPLOAD and _names_files(config):
                raise ClusterUnavailable(
                    "OmniKrux won't use this cluster: its kubeconfig names local files, a proxy or a gke login. "
                    "Remove it and add it again with the contents in the -data fields."
                )
            return config


def _cloud_provider(row: ClusterRecord) -> CloudProvider:
    return next(cloud for cloud, kube in KUBE_PROVIDER.items() if kube == row.provider)
