"""Whether the notifications of a rule that runs in a tool get through, from the Alertmanager's
own counters as its Prometheus scraped them over the history Monitoring keeps.

shortcut: an Alertmanager's counters are per integration (email, webhook) unless it adds
receiver_name (feature flag receiver-name-in-metrics), so a receiver that shares an integration
with another is unknown; and a Prometheus that scrapes one Alertmanager is taken to scrape the
one the project links. Match them by address when an install needs it."""

from __future__ import annotations

import logging
from collections.abc import Sequence

import yaml

from omnikrux.monitoring.alerts.store import KEEP_FOR
from omnikrux.monitoring.alerts.tool.state_reader import parse_json
from omnikrux.monitoring.sources.types import SourceConfig

log = logging.getLogger(__name__)

PROBE_SECONDS = 4.0  # under the evidence read's own limit

SENT = "alertmanager_notifications_total"
FAILED = "alertmanager_notifications_failed_total"
# worst first: what a rule shows when its projects differ
ORDER = ("failed", "unknown", "idle", "ok")


class Delivery:
    """One evidence read: each Alertmanager and each Prometheus is asked once."""

    def __init__(self, services) -> None:
        self._services = services
        self._configs: dict[str, dict[str, set[str]] | None] = {}
        self._counts: dict[str, tuple[list, list] | None] = {}

    async def _get(self, source: SourceConfig, path: str, params=None) -> dict | None:
        try:
            transport = self._services.transports.for_source(source)
            got = await transport.request("GET", path, params=params, timeout=PROBE_SECONDS)
            return await parse_json(got.body) if got.status == 200 else None
        except Exception as exc:  # noqa: BLE001 (unread, never a pass)
            log.warning("Reading a source for delivery failed (%s)", type(exc).__name__)
            return None

    async def _receivers(self, source: SourceConfig) -> dict[str, set[str]] | None:
        """Receiver name -> the integrations it sends through; None when it can't be read."""
        if source.id not in self._configs:
            data = await self._get(source, "/api/v2/status")
            try:
                config = yaml.safe_load(data["config"]["original"])
                self._configs[source.id] = {
                    r["name"]: {k[:-8] for k, v in r.items() if k.endswith("_configs") and v}
                    for r in config["receivers"]
                }
            except (yaml.YAMLError, TypeError, KeyError, AttributeError):
                self._configs[source.id] = None
        return self._configs[source.id]

    async def _counters(self, source: SourceConfig) -> tuple[list, list] | None:
        if source.id not in self._counts:
            found = []
            for metric in (SENT, FAILED):
                expr = (
                    f"sum by (integration, receiver_name, namespace, job) "
                    f"(increase({metric}[{KEEP_FOR.days}d]))"
                )
                data = await self._get(source, "/api/v1/query", [("query", expr)])
                try:
                    found.append(
                        [(s["metric"], float(s["value"][1])) for s in data["data"]["result"]]
                    )
                except (TypeError, KeyError, ValueError, IndexError):
                    found = None
                    break
            self._counts[source.id] = None if found is None else (found[0], found[1])
        return self._counts[source.id]

    async def of(
        self,
        receiver: str | None,
        alertmanager: SourceConfig | None,
        prometheus: SourceConfig | None,
    ) -> tuple[str, str]:
        """("ok" | "idle" | "failed" | "unknown", words)."""
        if alertmanager is None:
            return "unknown", "its project links no Alertmanager"
        if receiver is None:
            return "unknown", "the alert names no channel, so its receiver isn't known"
        if prometheus is None:
            return "unknown", "its project links no Prometheus to read the delivery counters from"
        receivers = await self._receivers(alertmanager)
        if receivers is None:
            return "unknown", f"the configuration of {alertmanager.name} can't be read"
        if receiver not in receivers:
            return "unknown", f"{alertmanager.name} has no receiver {receiver}"
        if not receivers[receiver]:
            return "failed", f"receiver {receiver} sends nowhere"
        counters = await self._counters(prometheus)
        if counters is None:
            return "unknown", f"{prometheus.name} can't be asked for the delivery counters"
        place = alertmanager.cluster.namespace if alertmanager.cluster else None
        return judge(receiver, receivers, *counters, place, prometheus.name)


def judge(
    receiver: str,
    receivers: dict[str, set[str]],
    sent: Sequence,
    failed: Sequence,
    namespace: str | None,
    prometheus: str,
) -> tuple[str, str]:
    def job(labels: dict) -> tuple:
        return labels.get("namespace"), labels.get("job")

    scraped = {job(labels) for labels, _ in sent}
    if len(scraped) > 1:
        scraped = {j for j in scraped if j[0] == namespace}
    if not scraped:
        return "unknown", f"{prometheus} holds no delivery counters of this Alertmanager"
    if len(scraped) > 1:
        return "unknown", f"{prometheus} scrapes several Alertmanagers, so which one can't be told"

    named = any("receiver_name" in labels for labels, _ in sent)

    def total(series: Sequence, integration: str) -> float:
        return sum(
            value
            for labels, value in series
            if job(labels) in scraped
            and labels.get("integration") == integration
            and (not named or labels.get("receiver_name") == receiver)
        )

    idle = []
    for integration in sorted(receivers[receiver]):
        if not named and sum(integration in used for used in receivers.values()) > 1:
            return (
                "unknown",
                f"several receivers send by {integration}, so counters can't tell them apart",
            )
        lost = total(failed, integration)
        all_sent = total(sent, integration)
        if lost > 0.5:
            return "failed", (
                f"the Alertmanager gave up on {round(lost)} {integration} notifications "
                f"in {KEEP_FOR.days} days"
            )
        if all_sent < 0.5:
            idle.append(integration)
    if idle:
        return "idle", f"nothing was sent by {', '.join(idle)} in {KEEP_FOR.days} days"
    return "ok", ""
