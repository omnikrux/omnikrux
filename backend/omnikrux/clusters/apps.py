"""What the cluster routes need from the apps that use the clusters.

In one process (`omnikrux.main`) the Kubernetes app's own objects answer (`LocalApps`); in the
hub, the running apps answer over their internal routes (`omnikrux.hub.apps.RemoteApps`)."""

from contextlib import AbstractAsyncContextManager
from typing import NamedTuple, Protocol


class ClusterStatus(NamedTuple):
    state: str  # unknown, syncing, ready, error
    message: str | None
    kubernetes_version: str | None


UNKNOWN_STATUS = ClusterStatus("unknown", None, None)


class ClusterApps(Protocol):
    async def statuses(self, cluster_ids: list[str]) -> dict[str, ClusterStatus]: ...

    async def retry(self, cluster_id: str) -> None: ...

    async def forget(self, cluster_id: str) -> None:
        """The cluster was removed: drop everything held for it."""

    async def clusters_changed(self) -> None:
        """Clusters were added or changed: open watches pick them up."""

    def removing(
        self, *, cluster_id: str | None = None, account_id: str | None = None
    ) -> AbstractAsyncContextManager[None]:
        """Held while a cluster (or a cloud account's clusters) is removed: sessions that clean
        up a pod in it stop first, and no new session starts."""
