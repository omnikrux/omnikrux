"""Whether a source's own tool can run alert rules, remembered for a while.

A capability is read again after `ttl` seconds, or at once when the source was edited (its
`updated_at` moved). A check that fails is remembered only for `failure_ttl` seconds (so a tool
that is down does not cost its timeout on every ask); then the next ask tries again, and the
caller gets `CapabilityUnknown` with words it can show. A cluster that can't be asked what it
serves is such a failure too, never a "no" (a passing outage must not move rules out of their
tool)."""

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from omnikrux.clusters.registry import ClusterRegistry
from omnikrux.monitoring.sources.connector import (
    AlertingCapability,
    ClusterProbe,
    ConnectorRegistry,
    QueryRejected,
    UnknownSourceType,
)
from omnikrux.monitoring.sources.discovery import (
    PROBE_FAILED,
    PROBE_FORBIDDEN,
    Discovery,
    ProbeFailed,
)
from omnikrux.monitoring.sources.transport import SourceUnreachable, TransportFactory
from omnikrux.monitoring.sources.types import SourceConfig


class CapabilityUnknown(Exception):
    """The capability couldn't be read. `message` is plain words; `status` the HTTP status a
    route answers with (504 when the tool took too long, else 502 or the tool's refusal)."""

    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


@dataclass(frozen=True)
class _Entry:
    capability: AlertingCapability
    updated_at: datetime  # the source's, so an edited source is read again
    at: float  # monotonic time of the read


@dataclass(frozen=True)
class _Failure:
    error: CapabilityUnknown
    updated_at: datetime
    at: float


class _Strict:
    """A cluster probe whose `serves` and `read` raise `ProbeFailed` when the cluster can't be
    asked, instead of answering "no"."""

    def __init__(self, probe) -> None:
        self._probe = probe

    async def serves(self, group: str, version: str, plural: str) -> bool:
        return await self._probe.check(group, version, plural)

    async def read(self, path: str) -> dict | None:
        return await self._probe.read(path)


class CapabilityCache:
    def __init__(
        self,
        connectors: ConnectorRegistry,
        transports: TransportFactory,
        discovery: Discovery,
        registry: ClusterRegistry,
        *,
        ttl: float = 300.0,
        failure_ttl: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._connectors = connectors
        self._transports = transports
        self._discovery = discovery
        self._registry = registry
        self._ttl = ttl
        self._failure_ttl = failure_ttl
        self._clock = clock
        self._entries: dict[str, _Entry] = {}
        self._failures: dict[str, _Failure] = {}

    async def get(self, source: SourceConfig, *, refresh: bool = False) -> AlertingCapability:
        """What the source's tool can run; read again when `refresh`, when the source changed,
        or after `ttl` seconds. CapabilityUnknown when it can't be read."""
        hit = self._entries.get(source.id)
        if (
            not refresh
            and hit is not None
            and hit.updated_at == source.updated_at
            and 0 <= self._clock() - hit.at < self._ttl
        ):
            return hit.capability
        failed = self._failures.get(source.id)
        if (
            not refresh
            and failed is not None
            and failed.updated_at == source.updated_at
            and 0 <= self._clock() - failed.at < self._failure_ttl
        ):
            raise failed.error
        try:
            return await self._read(source)
        except CapabilityUnknown as exc:
            self._entries.pop(source.id, None)
            now = self._clock()
            self._failures = {
                k: f for k, f in self._failures.items() if 0 <= now - f.at < self._failure_ttl
            }
            self._failures[source.id] = _Failure(exc, source.updated_at, now)
            raise

    async def _read(self, source: SourceConfig) -> AlertingCapability:
        try:
            connector = self._connectors.get(source.type)
        except UnknownSourceType as exc:
            raise CapabilityUnknown(exc.message) from None
        probe: ClusterProbe | None = None
        cluster_name = ""
        if source.reach == "cluster" and source.cluster is not None:
            try:
                cluster_name = (await self._registry.get(source.cluster.cluster_id)).name
            except KeyError:  # a cluster OmniKrux no longer knows serves nothing
                pass
            else:
                probe = _Strict(self._discovery.probe(source.cluster.cluster_id))
        try:
            capability = await connector.alerting(
                self._transports.for_source(source), cluster=probe, source=source
            )
        except ProbeFailed as exc:
            words = PROBE_FORBIDDEN if exc.forbidden else PROBE_FAILED
            message = words.format(name=cluster_name or "the cluster")
            raise CapabilityUnknown(message, 504 if exc.timed_out else 502) from None
        except SourceUnreachable as exc:
            raise CapabilityUnknown(exc.message, 504 if exc.code == "timeout" else 502) from None
        except QueryRejected as exc:
            raise CapabilityUnknown(exc.message, exc.status) from None
        self._failures.pop(source.id, None)
        now = self._clock()
        # Entries past their ttl are dead weight (a removed source never asks again): drop them
        # here so the cache holds only sources read lately, whatever deleted them.
        self._entries = {k: e for k, e in self._entries.items() if 0 <= now - e.at < self._ttl}
        self._entries[source.id] = _Entry(capability, source.updated_at, now)
        return capability

    def forget(self, source_id: str) -> None:
        self._entries.pop(source_id, None)
        self._failures.pop(source_id, None)
