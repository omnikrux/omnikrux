"""Deletes node-shell pods nobody is using any more.

A node shell's pod is deleted when its session ends, but a crash or a closed laptop can skip
that. The pod's own active deadline is the last resort; this sweep removes it sooner."""

import asyncio
import contextlib
import logging
from datetime import UTC, datetime

from kubernetes_asyncio.client import CoreV1Api

from omnikrux.exec.debug import NODE_SHELL_DEADLINE, NODE_SHELL_LABEL, NODE_SHELL_NAMESPACE
from omnikrux.kube.http import read_json
from omnikrux.kube.pods import REQUEST_TIMEOUT

log = logging.getLogger(__name__)

SWEEP_SECONDS = 300  # between sweeps
# LIVE only knows this process; another console on the same cluster may own a younger shell,
# so only a pod past its own deadline is swept.
MIN_AGE_SECONDS = NODE_SHELL_DEADLINE + 60

# (cluster, namespace, pod) of node shells with an open session: never swept.
LIVE: set[tuple[str, str, str]] = set()


def _age(pod: dict, now: datetime) -> float:
    stamp = (pod.get("metadata") or {}).get("creationTimestamp")
    try:
        return (now - datetime.fromisoformat(str(stamp))).total_seconds()
    except ValueError:
        return 0.0  # unreadable: leave it to the pod's deadline


class NodeShellSweeper:
    def __init__(self, connections, registry, delete) -> None:
        """`delete(connections, cluster, namespace, pod)`: removes the pod and finishes its audit."""
        self._connections = connections
        self._registry = registry
        self._delete = delete
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="node-shell-sweep")

    async def close(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(SWEEP_SECONDS)
            try:
                await self.sweep()
            except Exception:
                log.warning("node-shell sweep failed", exc_info=True)

    async def sweep(self) -> int:
        """Delete the idle node-shell pods older than `MIN_AGE_SECONDS`; return how many."""
        removed = 0
        for info in await self._registry.list():
            try:
                removed += await self._sweep_cluster(info.id)
            except Exception as exc:  # noqa: BLE001 (one unreachable cluster must not stop the rest)
                log.info("node-shell sweep skipped cluster %s (%s)", info.id, type(exc).__name__)
        return removed

    async def _sweep_cluster(self, cluster: str) -> int:
        async with self._connections.api(cluster) as api:
            found = await read_json(
                CoreV1Api(api).list_namespaced_pod(
                    NODE_SHELL_NAMESPACE,
                    label_selector=f"{NODE_SHELL_LABEL}=true",
                    _preload_content=False,
                    _request_timeout=REQUEST_TIMEOUT,
                )
            )
        now = datetime.now(UTC)
        removed = 0
        for pod in found.get("items") or []:
            name = (pod.get("metadata") or {}).get("name")
            if not name or (cluster, NODE_SHELL_NAMESPACE, name) in LIVE:
                continue
            if _age(pod, now) >= MIN_AGE_SECONDS:
                await self._delete(self._connections, cluster, NODE_SHELL_NAMESPACE, name)
                removed += 1
        return removed
