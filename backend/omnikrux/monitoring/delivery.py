"""Whether the notifications of a rule that runs in a tool get through, from the Alertmanager's
own counters as its Prometheus scraped them over the history Monitoring keeps.

The history reaches back only as far as the Prometheus holds those counters without a hole.

shortcut: holes are looked for in hourly steps, and an Alertmanager's counters are per integration (email, webhook) unless it adds
receiver_name (feature flag receiver-name-in-metrics), so a receiver that shares an integration
with another is unknown; and a Prometheus that scrapes one Alertmanager is taken to scrape the
one the project links. Match them by address when an install needs it."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import NamedTuple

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
WINDOW = f"[{KEEP_FOR.days}d:1h]"


class Counters(NamedTuple):
    sent: list
    failed: list
    oldest: list  # per job: the time of its first sample in the window
    steps: list  # per job: how many hours of the window hold a sample
    failed_at: list  # per series: the last hour in which a failure was added


class Outcome(NamedTuple):
    state: str  # "ok" | "idle" | "failed" | "unknown"
    why: str
    since: datetime | None = None  # the counters speak from here
    failed_at: datetime | None = None


class Delivery:
    """One evidence read: each Alertmanager and each Prometheus is asked once."""

    def __init__(self, services, moment: datetime) -> None:
        self._services = services
        self._moment = moment
        self._configs: dict[str, dict[str, set[str]] | None] = {}
        self._counts: dict[str, Counters | None] = {}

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

    async def _counters(self, source: SourceConfig) -> Counters | None:
        if source.id not in self._counts:
            labels = "integration, receiver_name, namespace, job"
            window = f"{KEEP_FOR.days}d"
            queries = (
                f"sum by ({labels}) (increase({SENT}[{window}]))",
                f"sum by ({labels}) (increase({FAILED}[{window}]))",
                f"min by (namespace, job) (min_over_time(timestamp({SENT}){WINDOW}))",
                # per job, not per series: a restarted pod starts new series
                f"count_over_time(count by (namespace, job) ({SENT}){WINDOW})",
                f"max by ({labels}) (max_over_time(timestamp(increase({FAILED}[1h]) > 0){WINDOW}))",
            )
            answers = await asyncio.gather(
                *(self._get(source, "/api/v1/query", [("query", q)]) for q in queries)
            )
            try:
                self._counts[source.id] = Counters(
                    *(
                        [(s["metric"], float(s["value"][1])) for s in a["data"]["result"]]
                        for a in answers
                    )
                )
            except (TypeError, KeyError, ValueError, IndexError):
                self._counts[source.id] = None
        return self._counts[source.id]

    async def of(
        self,
        receiver: str | None,
        alertmanager: SourceConfig | None,
        prometheus: SourceConfig | None,
    ) -> Outcome:
        if alertmanager is None:
            return Outcome("unknown", "its project links no Alertmanager")
        if receiver is None:
            return Outcome("unknown", "the alert names no channel, so its receiver isn't known")
        if prometheus is None:
            return Outcome(
                "unknown", "its project links no Prometheus to read the delivery counters from"
            )
        receivers = await self._receivers(alertmanager)
        if receivers is None:
            return Outcome("unknown", f"the configuration of {alertmanager.name} can't be read")
        if receiver not in receivers:
            return Outcome("unknown", f"{alertmanager.name} has no receiver {receiver}")
        if not receivers[receiver]:
            return Outcome("failed", f"receiver {receiver} sends nowhere")
        counters = await self._counters(prometheus)
        if counters is None:
            return Outcome("unknown", f"{prometheus.name} can't be asked for the delivery counters")
        place = alertmanager.cluster.namespace if alertmanager.cluster else None
        return judge(receiver, receivers, counters, place, prometheus.name, self._moment)


def judge(
    receiver: str,
    receivers: dict[str, set[str]],
    counters: Counters,
    namespace: str | None,
    prometheus: str,
    moment: datetime,
) -> Outcome:
    def job(labels: dict) -> tuple:
        return labels.get("namespace"), labels.get("job")

    sent, failed = counters.sent, counters.failed
    scraped = {job(labels) for labels, _ in sent}
    if len(scraped) > 1:
        scraped = {j for j in scraped if j[0] == namespace}
    if not scraped:
        return Outcome("unknown", f"{prometheus} holds no delivery counters of this Alertmanager")
    if len(scraped) > 1:
        return Outcome(
            "unknown", f"{prometheus} scrapes several Alertmanagers, so which one can't be told"
        )
    oldest = next((value for labels, value in counters.oldest if job(labels) in scraped), None)
    steps = next((value for labels, value in counters.steps if job(labels) in scraped), 0)
    if oldest is None or steps < int((moment.timestamp() - oldest) / 3600) - 1:
        return Outcome("unknown", f"{prometheus} has holes in its delivery counters")
    since = datetime.fromtimestamp(oldest, UTC)

    named = any("receiver_name" in labels for labels, _ in sent)

    def counted(labels: dict, integration: str) -> bool:
        return (
            job(labels) in scraped
            and labels.get("integration") == integration
            and (not named or labels.get("receiver_name") == receiver)
        )

    def total(series: Sequence, integration: str) -> float:
        return sum(value for labels, value in series if counted(labels, integration))

    idle = []
    for integration in sorted(receivers[receiver]):
        if not named and sum(integration in used for used in receivers.values()) > 1:
            return Outcome(
                "unknown",
                f"several receivers send by {integration}, so counters can't tell them apart",
            )
        # it starts every failure counter at 0, so a missing one means missing data
        if not any(counted(labels, integration) for labels, _ in failed):
            return Outcome("unknown", f"{prometheus} holds no failure counter for {integration}")
        lost = total(failed, integration)
        all_sent = total(sent, integration)
        if lost > 0.5:
            when = [v for labels, v in counters.failed_at if counted(labels, integration)]
            return Outcome(
                "failed",
                f"the Alertmanager gave up on {round(lost)} {integration} notifications "
                f"in {KEEP_FOR.days} days",
                since,
                datetime.fromtimestamp(max(when), UTC) if when else None,
            )
        if all_sent < 0.5:
            idle.append(integration)
    if idle:
        why = f"nothing was sent by {', '.join(idle)} in {KEEP_FOR.days} days"
        return Outcome("idle", why, since)
    return Outcome("ok", "", since)
