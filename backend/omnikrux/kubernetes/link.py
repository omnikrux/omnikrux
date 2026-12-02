"""`ClusterApps` answered by the Kubernetes app's own objects, in the same process.

It reads them from the app state on each call (`hub`, `catalog`, `streams`), so whatever is
there now answers."""

from contextlib import AbstractAsyncContextManager

from starlette.datastructures import State

from omnikrux.clusters.apps import ClusterStatus


class LocalApps:
    def __init__(self, state: State) -> None:
        self._state = state

    async def statuses(self, cluster_ids: list[str]) -> dict[str, ClusterStatus]:
        hub, catalog = self._state.hub, self._state.catalog
        return {
            cid: ClusterStatus(*hub.status(cid), catalog.cached_version(cid)) for cid in cluster_ids
        }

    async def retry(self, cluster_id: str) -> None:
        await self._state.hub.retry(cluster_id)

    async def forget(self, cluster_id: str) -> None:
        await self._state.hub.forget(cluster_id)

    async def clusters_changed(self) -> None:
        await self._state.hub.clusters_changed()

    def removing(
        self, *, cluster_id: str | None = None, account_id: str | None = None
    ) -> AbstractAsyncContextManager[None]:
        return self._state.streams.removing(cluster_id=cluster_id, account_id=account_id)
