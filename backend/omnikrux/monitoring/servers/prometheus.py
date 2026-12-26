"""Servers a connected Prometheus knows through node_exporter (M27): one fixed set of read-only
queries per source, joined on `instance` and `job`. A source runs apart from the others and gets
6 seconds; a slow or broken one says so and never holds the rest. Answers are kept 30 seconds.

Numbers are never added up or mixed with the servers that report themselves: each server carries
its source. A number a source does not give is None (the page says "Not reported")."""

import asyncio
import time

from omnikrux.monitoring.dashboards.ready_made import ready_id
from omnikrux.monitoring.query.run import QueryError, run_query
from omnikrux.monitoring.query.series import QueryRequest
from omnikrux.monitoring.services import MonitoringServices
from omnikrux.monitoring.sources.transport import SourceUnreachable
from omnikrux.monitoring.sources.types import SourceConfig

SOURCE_SECONDS = 6.0
LINKS_SECONDS = 2.0
KEPT_SECONDS = 30.0
SHOWN = 200
# The same file systems left out as in the nodes dashboard (`ready_made._FS`).
_FS = 'fstype!~"tmpfs|overlay|squashfs|nsfs|rootfs"'
QUERIES = {
    "name": "last_over_time(node_uname_info[1d])",
    "up": "up",
    "cpu": '100 * (1 - avg by (instance, job) (rate(node_cpu_seconds_total{mode="idle"}[5m])))',
    "memory": "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
    "disk": (
        f"100 * max by (instance, job) (1 - node_filesystem_avail_bytes{{{_FS}}}"
        f" / node_filesystem_size_bytes{{{_FS}}})"
    ),
    "load1": "node_load1",
    "boot_at": "node_boot_time_seconds",
    # Absent (so null) when the systemd collector is off.
    "failed_services": 'sum by (instance, job) (node_systemd_unit_state{state="failed"})',
}
LOG_LABELS = ("host", "hostname", "instance", "node")
DID_NOT_ANSWER = "{name} did not answer in 6 seconds."
NOT_READ = "{name} could not be read: {why}"


def escaped(text: str) -> str:
    """A value inside a double-quoted PromQL or LogQL string."""
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def logs_query(label: str, value: str) -> str:
    return f'{{{label}="{escaped(value)}"}}'


async def _read(services: MonitoringServices, source: SourceConfig) -> list[dict]:
    # One after the other: a source that hangs then holds one of the app's 8 query slots, not all.
    answers = [
        await run_query(services, QueryRequest(source_id=source.id, kind="instant", query=q))
        for q in QUERIES.values()
    ]
    servers: dict[tuple[str, str], dict] = {}
    for key, answer in zip(QUERIES, answers, strict=True):
        for series in answer.series:
            labels = series.labels
            who = (labels.get("instance", ""), labels.get("job", ""))
            if not who[0]:
                continue
            row = servers.get(who)
            if row is None:
                if key != "name":
                    continue  # a number for a machine node_uname_info never named is not a server
                row = servers[who] = {
                    "host": labels.get("nodename") or who[0],
                    "instance": who[0],
                    "job": who[1],
                    **dict.fromkeys(QUERIES, None),
                }
            if key == "name":
                continue
            value = series.points[-1][1] if series.points else None
            if value is None:
                continue
            row[key] = bool(value) if key == "up" else value
            if key == "failed_services":
                row[key] = int(value)
    return list(servers.values())


async def _links(
    services: MonitoringServices, source: SourceConfig, rows: list[dict], *, logs: bool = True
) -> None:
    """Dashboard, logs and Grafana links, set on each row (null when there is none)."""
    projects = [p for p in await services.projects.list() if any(
        link.source_id == source.id for link in p.links)]  # fmt: skip
    dashboard = ready_id(projects[0].id, "nodes") if projects else None
    grafana = next((g.url for g in await services.grafana.list() if g.url), None)
    loki = [s for s in await services.sources.list() if logs and s.type == "loki"]
    # Which log label holds the host: read once per Loki, never per server.
    known: list[tuple[str, str, set[str]]] = []
    for tool in loki[:2]:
        connector = services.connectors.get(tool.type)
        for label in LOG_LABELS:
            try:
                values = await asyncio.wait_for(
                    connector.label_values(
                        services.transports.for_source(tool), label, matchers=(), limit=5000
                    ),
                    SOURCE_SECONDS,
                )
            except Exception:  # noqa: BLE001, S112 a Loki that fails or is slow has no link
                continue
            known.append((tool.id, label, set(values)))
    for row in rows:
        row["dashboard"] = {"id": dashboard, "node": row["host"]} if dashboard else None
        row["grafana"] = grafana
        row["logs"] = next(
            (
                {"source_id": sid, "expr": logs_query(label, value)}
                for value in (row["host"], row["instance"])
                for sid, label, values in known
                if value in values
            ),
            None,
        )


async def _one(services: MonitoringServices, source: SourceConfig) -> dict:
    out = {"source_id": source.id, "name": source.name, "error": None, "servers": []}
    try:
        async with asyncio.timeout(SOURCE_SECONDS):
            rows = await _read(services, source)
            rows.sort(key=lambda r: (r["host"].lower(), r["instance"]))
        out["servers"] = rows
        try:
            async with asyncio.timeout(LINKS_SECONDS):
                await _links(services, source, rows)
        except TimeoutError:  # a Loki that is slow costs the Logs link, never the servers
            await _links(services, source, rows, logs=False)
    except TimeoutError:
        out["error"] = DID_NOT_ANSWER.format(name=source.name)
    except (QueryError, SourceUnreachable) as exc:
        out["error"] = NOT_READ.format(name=source.name, why=exc.message)
    return out


async def from_sources(services: MonitoringServices, find: str = "") -> list[dict]:
    """Every Prometheus source with its servers (the first `SHOWN` by name that match `find`) and
    how many match. The full read is kept `KEPT_SECONDS`; a search runs on all of it."""
    kept: dict[str, tuple[float, dict]] = services.__dict__.setdefault("_servers_kept", {})
    sources = [s for s in await services.sources.list() if s.type == "prometheus"]
    now = time.monotonic()
    for gone in set(kept) - {s.id for s in sources}:
        del kept[gone]
    stale = [s for s in sources if s.id not in kept or kept[s.id][0] < now]
    for source, got in zip(stale, await asyncio.gather(*(_one(services, s) for s in stale))):
        # a source that failed is asked again next time, not remembered
        kept[source.id] = (now + (0 if got["error"] else KEPT_SECONDS), got)
    needle = find.strip().lower()
    result = []
    for source in sources:
        got = kept[source.id][1]
        hits = [
            r
            for r in got["servers"]
            if not needle or needle in f"{r['host']} {r['instance']}".lower()
        ]
        result.append({**got, "total": len(hits), "servers": hits[:SHOWN]})
    return result
