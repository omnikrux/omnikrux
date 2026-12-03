"""Which Prometheus a copied or imported query reads, when the project links several.

A query whose source id is `null` reads the project's first Prometheus link. When a copy or an
import leaves it `null` (the owner doesn't link the source it named), that first link may not
hold the query's metrics while another does (an operator's Prometheus next to a plain one). So
each such query and variable is given the id of the first link a read proved holds every
exporter its metrics need (`needs_of`, by metric name prefix); when no read proves one (the one
that might is unreachable, none holds them, a filter hides them) it stays `null`, never a guess.

A copy of a ready-made view also drops an id its view chose by fallback (`pick_prometheus` takes
"the most of them" or the first link when none holds everything): such an id is kept only when a
read proved its link holds the view's needs (`NEEDS`). With fewer than two Prometheus links
nothing is read (`null` and the one link are the same source)."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import TYPE_CHECKING

from omnikrux.monitoring.dashboards.prometheus_pick import PromLink, read_prometheus_links
from omnikrux.monitoring.dashboards.ready_made import NEEDS, Need, ReadyKey
from omnikrux.monitoring.projects.types import Project
from omnikrux.monitoring.query.promql_text import metric_names
from omnikrux.monitoring.sources.types import SourceConfig

if TYPE_CHECKING:
    # Under TYPE_CHECKING: the services import the dashboards' modules.
    from omnikrux.monitoring.services import MonitoringServices

# A metric name's prefix -> the exporter that writes it (checked in this order).
NEED_PREFIXES: tuple[tuple[str, Need], ...] = (
    ("kube_", "kube_state"),
    ("container_cpu_", "cadvisor"),
    ("container_memory_", "cadvisor"),
    ("container_network_", "cadvisor"),
    ("container_fs_", "cadvisor"),
    ("container_spec_", "cadvisor"),
    ("node_cpu_", "node_exporter"),
    ("node_memory_", "node_exporter"),
    ("node_filesystem_", "node_exporter"),
    ("node_network_", "node_exporter"),
    ("node_load", "node_exporter"),
    ("node_disk_", "node_exporter"),
    ("node_uname_info", "node_exporter"),
    ("node_boot_time", "node_exporter"),
    ("node_time_", "node_exporter"),
    ("node_vmstat_", "node_exporter"),
    ("node_netstat_", "node_exporter"),
)


def needs_of(text: str) -> frozenset[Need]:
    """The exporters the metric names of a PromQL text need: names outside string literals,
    `{…}` and label lists, matched by prefix. A recording rule's name (it holds `:`) needs none:
    `node_namespace_pod_container:…` is written by a rule, not by node-exporter."""
    needs: set[Need] = set()
    for name in metric_names(text):
        if ":" in name:
            continue
        for prefix, need in NEED_PREFIXES:
            if name.startswith(prefix):
                needs.add(need)
                break
    return frozenset(needs)


def pick_for(needs: frozenset[Need], links: list[PromLink]) -> PromLink | None:
    """The first readable link whose `has` covers `needs`; None when no read proves one (never
    the link with most of them, never the first link)."""
    for link in links:
        if link.has is not None and needs <= link.has:
            return link
    return None


def _prometheus_sources(doc: dict) -> Iterator[tuple[dict, str]]:
    """(source object, text) of every Prometheus variable (its `match`) and query (its `expr`)."""
    for variable in doc.get("variables", []):
        source = variable.get("source") if isinstance(variable, dict) else None
        if isinstance(source, dict) and source.get("type") == "prometheus":
            yield source, variable.get("match") or ""
    for panel in doc.get("panels", []):
        for query in panel.get("queries", []) if isinstance(panel, dict) else []:
            source = query.get("source") if isinstance(query, dict) else None
            if isinstance(source, dict) and source.get("type") == "prometheus":
                yield source, query.get("expr") or ""


def _fill(doc: dict, links: list[PromLink] | None, ready_key: ReadyKey | None) -> dict:
    """`doc` filled from `links` (None: no read was made, so only a ready view's ids go)."""
    out = copy.deepcopy(doc)
    by_id = {link.source_id: link for link in links or []}
    view_needs = frozenset(NEEDS[ready_key]) if ready_key is not None else frozenset()
    for source, text in _prometheus_sources(out):
        if ready_key is not None and source.get("id") is not None:
            link = by_id.get(source["id"])
            if link is None or link.has is None or not view_needs <= link.has:
                source["id"] = None  # the view's own pick, unproved (G13)
        if source.get("id") is not None or links is None:
            continue
        needs = needs_of(text)
        chosen = pick_for(needs, links) if needs else None
        if chosen is not None:
            source["id"] = chosen.source_id
    return out


def _wants_read(doc: dict, ready_key: ReadyKey | None) -> bool:
    for source, text in _prometheus_sources(doc):
        if source.get("id") is None and needs_of(text):
            return True
        if ready_key is not None and source.get("id") is not None:
            return True
    return False


async def fill_all(
    services: MonitoringServices,
    project: Project,
    configs: list[SourceConfig],
    docs: list[dict],
    *,
    ready_key: ReadyKey | None = None,
    links: list[PromLink] | None = None,
) -> list[dict]:
    """`fill_prometheus_ids` for several documents of one project; its links read at most once
    (and not at all when no document has an id to fill or check, or `links` were read already
    for this request)."""
    types = {c.id: c.type for c in configs}
    linked = [link for link in project.links if types.get(link.source_id) == "prometheus"]
    if len(linked) < 2:
        links = None
    elif links is None and any(_wants_read(doc, ready_key) for doc in docs):
        links = await read_prometheus_links(services, project, configs)
    return [_fill(doc, links, ready_key) for doc in docs]


async def fill_prometheus_ids(
    services: MonitoringServices,
    project: Project,
    configs: list[SourceConfig],
    doc: dict,
    *,
    ready_key: ReadyKey | None = None,
    links: list[PromLink] | None = None,
) -> dict:
    """A copy of `doc` where each Prometheus query and variable with `id` None whose text needs
    an exporter (`needs_of`) names the first link a read proved holds them all (`pick_for`);
    everything else is unchanged. Only when the project links two or more Prometheus sources
    (`read_prometheus_links`, once). `ready_key`: `doc` is a copy of that ready-made view, whose
    ids are first kept only where a read proved the link holds the view's needs. `links`: the
    project's Prometheus links as this request already read them (`read_prometheus_links`)."""
    [filled] = await fill_all(services, project, configs, [doc], ready_key=ready_key, links=links)
    return filled
