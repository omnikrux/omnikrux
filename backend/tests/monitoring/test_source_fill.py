"""A copy or an import into a project that links several Prometheus sources reads the one a read
proved holds its metrics; when no read proves one, the query keeps the project's default (`null`).
"""

from omnikrux.monitoring.dashboards.prometheus_pick import PromLink
from omnikrux.monitoring.dashboards.source_fill import (
    fill_prometheus_ids,
    needs_of,
    pick_for,
)
from tests.monitoring.fakes import serve_fake_prometheus

API = "/api/monitoring"
DEAD = "http://127.0.0.1:1"
NODE = "node_cpu_seconds_total"
KUBE = "kube_pod_info"
CONTAINER = "container_cpu_usage_seconds_total"


def series(*names: str) -> list[dict]:
    return [{"__name__": name} for name in names]


async def add_prometheus(http, url: str, name: str) -> str:
    made = await http.post(
        f"{API}/sources", json={"type": "prometheus", "reach": "url", "url": url, "name": name}
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


async def project_over(http, source_ids: list[str], name: str = "Shop") -> str:
    made = await http.post(
        f"{API}/setup",
        json={
            "name": name,
            "kind": "custom",
            "sources": [{"source_id": s, "filter": ""} for s in source_ids],
        },
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


async def fill(app, project_id: str, doc: dict) -> dict:
    services = app.state.monitoring
    project = await services.projects.get(project_id)
    configs = [await services.sources.get(link.source_id) for link in project.links]
    return await fill_prometheus_ids(services, project, configs, doc)


def prom(expr: str, id: str | None = None) -> dict:
    return {"ref": "A", "source": {"type": "prometheus", "id": id}, "expr": expr, "legend": ""}


def node_doc() -> dict:
    """A saved Node health copy as P1 found it: every Prometheus query and the variable on null."""
    return {
        "schemaVersion": 1,
        "title": "Node health",
        "variables": [
            {
                "name": "node",
                "label": "Node",
                "type": "labelValues",
                "source": {"type": "prometheus", "id": None},
                "labelName": "nodename",
                "match": "node_uname_info",
                "multi": True,
                "includeAll": True,
                "default": "all",
            }
        ],
        "panels": [
            {
                "id": "p-1",
                "type": "timeseries",
                "title": "CPU busy",
                "queries": [prom(f'1 - avg(rate({NODE}{{mode="idle"}}[5m]))')],
            },
            {
                "id": "p-2",
                "type": "stat",
                "title": "Targets",
                "queries": [prom("count(up)")],
            },
            {
                "id": "p-3",
                "type": "logs",
                "title": "Logs",
                "queries": [
                    {"ref": "A", "source": {"type": "loki", "id": None}, "expr": "{a=~'.+'}"}
                ],
            },
        ],
    }


def ids(doc: dict) -> list:
    found = [v["source"]["id"] for v in doc["variables"]]
    for panel in doc["panels"]:
        found.extend(q["source"]["id"] for q in panel["queries"])
    return found


def test_needs_of_reads_metric_names_not_labels():
    assert needs_of("rate(node_collector_evictions_total[5m])") == frozenset()
    assert needs_of("container_runtime_crio_operations_total") == frozenset()
    assert needs_of("node_cpu_seconds_total") == {"node_exporter"}
    assert needs_of('node_uname_info{nodename=~"$node"}') == {"node_exporter"}
    assert needs_of('sum(rate(container_cpu_usage_seconds_total{container!=""}[5m]))') == {
        "cadvisor"
    }
    # A label inside `{…}` alone, a name inside a string, a grouping label: no need.
    assert needs_of('sum(up{container!=""})') == frozenset()
    assert needs_of('label_replace(up, "x", "node_cpu_seconds_total", "", "")') == frozenset()
    assert needs_of("sum by (node_name, kube_thing) (up)") == frozenset()
    assert needs_of(f"{NODE} * on (instance) group_left (container_id) {KUBE}") == {
        "node_exporter",
        "kube_state",
    }
    # A recording rule's name (it holds `:`) needs no exporter (G15).
    assert needs_of("node_namespace_pod_container:container_cpu_usage_seconds_total:sum_irate") == (
        frozenset()
    )
    assert needs_of("") == frozenset()
    # `$…` variables and functions are no metric names.
    assert needs_of("rate(node_x$suffix[5m]) + node_load1 offset $__interval") == {"node_exporter"}
    assert needs_of('{__name__="node_load1"}') == frozenset()


def test_pick_for_takes_only_a_proved_link():
    def link(name, has):
        return PromLink(name, name, "", None if has is None else frozenset(has), frozenset(), None)

    node, kube, both, unread = (
        link("node", {"node_exporter"}),
        link("kube", {"kube_state"}),
        link("both", {"node_exporter", "kube_state"}),
        link("unread", None),
    )
    assert pick_for(frozenset({"node_exporter"}), [kube, unread, node]) is node
    assert pick_for(frozenset({"node_exporter", "kube_state"}), [node, kube]) is None
    assert pick_for(frozenset({"node_exporter", "kube_state"}), [node, kube, both]) is both
    # Never "most of", never "first".
    assert pick_for(frozenset({"node_exporter"}), [kube, unread]) is None
    assert pick_for(frozenset({"node_exporter"}), []) is None


async def test_a_copy_reads_the_prometheus_that_has_its_metrics(monitoring_app, fake_prometheus):
    http, app = monitoring_app
    async with serve_fake_prometheus() as second:
        for fake in (fake_prometheus, second):
            fake.label_values_from_series = True
        fake_prometheus.series = series(CONTAINER, KUBE)
        second.series = series(NODE)
        first_id = await add_prometheus(http, fake_prometheus.url, "Operator Prometheus")
        second_id = await add_prometheus(http, second.url, "Prometheus")
        pid = await project_over(http, [first_id, second_id])

        doc = node_doc()
        doc["panels"][1]["queries"][0]["source"]["id"] = first_id  # chosen by hand: kept
        filled = await fill(app, pid, doc)
        # The variable and CPU busy read the second; the hand-picked one and Loki are unchanged.
        assert ids(filled) == [second_id, second_id, first_id, None]
        assert ids(doc) == [None, None, first_id, None]  # the input isn't changed


async def test_a_copy_keeps_the_default_when_no_link_is_proved(monitoring_app, fake_prometheus):
    http, app = monitoring_app
    fake_prometheus.label_values_from_series = True
    fake_prometheus.series = series(CONTAINER)
    first_id = await add_prometheus(http, fake_prometheus.url, "Operator Prometheus")
    # The one that might hold node-exporter's metrics can't be read.
    dead_id = await add_prometheus(http, DEAD, "Prometheus")
    pid = await project_over(http, [first_id, dead_id])
    assert ids(await fill(app, pid, node_doc())) == [None, None, None, None]

    # Neither holds them.
    async with serve_fake_prometheus() as second:
        second.label_values_from_series = True
        second.series = series(KUBE)
        second_id = await add_prometheus(http, second.url, "Prometheus two")
        other = await project_over(http, [first_id, second_id], name="Other")
        assert ids(await fill(app, other, node_doc())) == [None, None, None, None]


async def test_a_query_needing_two_exporters_needs_one_link_with_both(
    monitoring_app, fake_prometheus
):
    http, app = monitoring_app
    expr = f"{NODE} * on (instance) group_left {KUBE}"
    doc = node_doc()
    doc["panels"][0]["queries"][0]["expr"] = expr
    async with serve_fake_prometheus() as second, serve_fake_prometheus() as third:
        for fake in (fake_prometheus, second, third):
            fake.label_values_from_series = True
        fake_prometheus.series = series(NODE)
        second.series = series(KUBE)
        third.series = series(NODE, KUBE)
        a = await add_prometheus(http, fake_prometheus.url, "Nodes")
        b = await add_prometheus(http, second.url, "Kube")
        c = await add_prometheus(http, third.url, "Both")
        split = await project_over(http, [a, b], name="Split")
        # One link with each half proves nothing for the query; the variable needs only nodes.
        assert ids(await fill(app, split, doc)) == [a, None, None, None]
        whole = await project_over(http, [a, b, c], name="Whole")
        assert ids(await fill(app, whole, doc)) == [a, c, None, None]


async def test_one_prometheus_link_reads_nothing(monitoring_app, fake_prometheus, linked_project):
    _, app = monitoring_app
    fake_prometheus.requests.clear()
    filled = await fill(app, linked_project.project_id, node_doc())
    assert filled == node_doc()
    assert fake_prometheus.requests == []
