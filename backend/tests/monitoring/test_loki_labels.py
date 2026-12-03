"""Loki label discovery: which label set (OpenTelemetry or classic) a Loki's streams carry, which
labels name a line's level and group its streams, and how a project's labels are read: under its
filter, over the last 7 days, saying why when they can't be."""

from omnikrux.monitoring.dashboards.loki_labels import (
    CLASSIC,
    OTEL,
    LokiFacts,
    group_label,
    log_group,
    pick_label_set,
    read_loki_facts,
)
from omnikrux.monitoring.projects.types import Matcher
from omnikrux.monitoring.sources.connector import LOKI_LABEL_WINDOW
from omnikrux.monitoring.sources.loki import (
    GROUP_FALLBACK,
    POD_LABEL_PAIRS,
    LokiConnector,
    sample_selector,
)
from omnikrux.monitoring.sources.transport import SourceUnreachable
from tests.monitoring.test_loki import lines_of

API = "/api/monitoring"
NOW = 1_800_000_000.0
NS = 1_000_000_000


def labels(*names: str) -> frozenset[str]:
    return frozenset(names)


def test_label_set_needs_both_labels():
    # The test cluster: `namespace` only on old lines, the full OpenTelemetry set on new ones.
    assert pick_label_set(labels("namespace", "k8s_namespace_name", "k8s_pod_name")) == OTEL
    assert pick_label_set(labels("namespace", "job")) is None
    assert pick_label_set(labels("namespace", "pod")) == CLASSIC
    both = labels("namespace", "pod", "k8s_namespace_name", "k8s_pod_name")
    assert pick_label_set(both) == OTEL
    assert pick_label_set(labels("k8s_namespace_name", "pod")) is None
    assert pick_label_set(labels()) is None
    assert OTEL.style == "otel" and OTEL.container == "k8s_container_name"
    assert OTEL.app == "service_name"
    assert (CLASSIC.style, CLASSIC.namespace, CLASSIC.pod) == ("classic", "namespace", "pod")
    assert (CLASSIC.container, CLASSIC.app) == ("container", "app")


def test_group_labels():
    assert GROUP_FALLBACK == ("service_name", "app", "job", "container", "k8s_container_name")
    every = labels(*GROUP_FALLBACK)
    for name in GROUP_FALLBACK:
        assert group_label(every) == name
        every = every - {name}
    # None of them: the first label by name that isn't Loki's own (`__…`).
    assert group_label(labels("__stream_shard__", "zone", "host")) == "host"
    assert group_label(labels("__stream_shard__")) is None
    assert group_label(labels()) is None
    # The group the log views select by: the Pod label set's namespace label, else the above.
    assert log_group(labels("namespace", "k8s_namespace_name", "k8s_pod_name", "job")) == (
        "k8s_namespace_name"
    )
    assert log_group(labels("namespace", "pod", "app")) == "namespace"
    assert log_group(labels("namespace", "job")) == "job"
    assert log_group(labels()) is None
    # The connector's group rule names the same Pod label sets.
    assert POD_LABEL_PAIRS == ((OTEL.namespace, OTEL.pod), (CLASSIC.namespace, CLASSIC.pod))
    # The catalog's level sample reads the same group's streams.
    for names in (
        labels("namespace", "k8s_namespace_name", "k8s_pod_name", "job"),
        labels("namespace", "pod", "app"),
        labels("namespace", "job"),
        labels("zone", "host"),
    ):
        assert sample_selector(sorted(names)) == f'{{{log_group(names)}=~".+"}}'


async def loki_project(http, loki_url: str, filter: str | None = 'cluster="a"') -> str:
    source = await http.post(
        f"{API}/sources",
        json={"type": "loki", "reach": "url", "url": loki_url, "name": "Shop logs"},
    )
    assert source.status_code == 201, source.text
    sources = [{"source_id": source.json()["id"], "filter": filter or ""}]
    project = await http.post(
        f"{API}/setup", json={"name": "Shop web", "kind": "custom", "sources": sources}
    )
    assert project.status_code == 201, project.text
    return project.json()["id"]


async def facts_of(app, pid: str, with_level: bool = True) -> LokiFacts | None:
    services = app.state.monitoring
    project = await services.projects.get(pid)
    configs = [await services.sources.get(link.source_id) for link in project.links]
    return await read_loki_facts(services, project, configs, NOW, with_level=with_level)


async def test_read_facts_uses_the_filter_and_the_window(monitoring_app, fake_loki):
    http, app = monitoring_app
    pid = await loki_project(http, fake_loki.url)
    fake_loki.series = [
        {"k8s_namespace_name": "shop", "k8s_pod_name": "api-1", "level": "info"},
        {"namespace": "shop", "job": "shop/api", "__stream_shard__": "1"},
    ]
    fake_loki.requests.clear()
    facts = await facts_of(app, pid)
    assert facts == LokiFacts(
        labels("job", "k8s_namespace_name", "k8s_pod_name", "level", "namespace"), None
    )
    series = fake_loki.requests[0]
    assert series.path == "/loki/api/v1/series"
    assert series.params["match[]"] == ['{cluster="a"}']
    assert LOKI_LABEL_WINDOW == 604800
    assert int(series.params["start"][0]) == int((NOW - 86400) * NS)  # filtered: one day
    assert int(series.params["end"][0]) == int(NOW * NS)


async def test_read_facts_without_a_filter_lists_the_labels(monitoring_app, fake_loki):
    http, app = monitoring_app
    pid = await loki_project(http, fake_loki.url, filter=None)
    fake_loki.labels = ["__name__", "pod", "namespace"]
    fake_loki.requests.clear()
    facts = await facts_of(app, pid)
    assert facts == LokiFacts(labels("namespace", "pod"), None)
    listed = fake_loki.requests[0]
    assert listed.path == "/loki/api/v1/labels" and "match[]" not in listed.params
    assert int(listed.params["start"][0]) == int((NOW - 604800) * NS)


async def test_read_facts_reports_an_unreachable_loki(monitoring_app):
    http, app = monitoring_app
    pid = await loki_project(http, "http://127.0.0.1:1")
    facts = await facts_of(app, pid)
    assert facts is not None and facts.labels is None
    assert facts.message is not None and facts.message.startswith("Can't reach Shop logs")


async def test_read_facts_reports_a_refusal_and_is_none_without_loki(
    monitoring_app, fake_loki, linked_project
):
    http, app = monitoring_app
    pid = await loki_project(http, fake_loki.url)
    fake_loki.fail_paths["/loki/api/v1/series"] = 500
    facts = await facts_of(app, pid)
    assert facts == LokiFacts(None, "The source answered HTTP 500. Try again, or check the tool.")
    # A project with no Loki has no Loki facts at all.
    assert await facts_of(app, linked_project.project_id) is None


async def test_label_names_drop_lokis_own_labels(fake_loki, direct):
    fake_loki.series = [{"b": "1", "__stream_shard__": "2"}, {"a": "1"}]
    found = await LokiConnector().label_names(
        direct(fake_loki.url, type="loki"),
        matchers=(Matcher("cluster", "=", "a"),),
        start=NOW - 60,
        end=NOW,
    )
    assert found == ["a", "b"]


async def test_label_names_ignore_names_a_query_cant_use(fake_loki, direct):
    # Written into LogQL as they are: only `[a-zA-Z_][a-zA-Z0-9_]*` names are kept.
    fake_loki.series = [
        {"ok_name": "1", "_x9": "1", "bad-name": "1", "9lives": "1", "naïve": "1"},
        {'a"}': "1", "sp ace": "1", "": "1", "Level": "1"},
    ]
    t = direct(fake_loki.url, type="loki")
    found = await LokiConnector().label_names(
        t, matchers=(Matcher("cluster", "=", "a"),), start=NOW - 60, end=NOW
    )
    assert found == ["Level", "_x9", "ok_name"]
    fake_loki.labels = ["k8s_pod_name", "k8s.pod.name", "pod{"]
    assert await LokiConnector().label_names(t, matchers=(), start=NOW - 60, end=NOW) == [
        "k8s_pod_name"
    ]


# --- The level field the log views read ---------------------------------------------------------

OTEL_SAMPLE = '{k8s_namespace_name=~".+"}'
UNION = ["job", "k8s_namespace_name", "k8s_pod_name", "level", "namespace"]


async def test_read_facts_samples_the_group_streams_for_the_level(monitoring_app, fake_loki):
    http, app = monitoring_app
    pid = await loki_project(http, fake_loki.url, filter=None)
    fake_loki.labels = UNION
    fake_loki.results[OTEL_SAMPLE] = lines_of(
        {"k8s_namespace_name": "shop", "k8s_pod_name": "api-1", "detected_level": "info"}
    )
    fake_loki.requests.clear()
    facts = await facts_of(app, pid)
    assert facts == LokiFacts(labels(*UNION), None, "detected_level")
    [sample] = [r for r in fake_loki.requests if r.path == "/loki/api/v1/query_range"]
    assert sample.params["query"] == [OTEL_SAMPLE]
    assert sample.params["limit"] == ["50"] and sample.params["direction"] == ["backward"]
    assert int(sample.params["start"][0]) == int((NOW - 604800) * NS)
    assert int(sample.params["end"][0]) == int(NOW * NS)
    # Without `with_level` (every view but the Logs overview) there is no sample.
    fake_loki.requests.clear()
    assert await facts_of(app, pid, with_level=False) == LokiFacts(labels(*UNION), None, None)
    assert [r.path for r in fake_loki.requests] == ["/loki/api/v1/labels"]


async def test_a_union_level_label_is_never_used(monitoring_app, fake_loki):
    http, app = monitoring_app
    pid = await loki_project(http, fake_loki.url, filter=None)
    # `level` is among every stream's labels (old test streams), not on the lines selected.
    fake_loki.labels = UNION
    fake_loki.results[OTEL_SAMPLE] = lines_of({"k8s_namespace_name": "shop", "k8s_pod_name": "a"})
    facts = await facts_of(app, pid)
    assert facts == LokiFacts(labels(*UNION), None, None)


async def test_a_failed_level_sample_leaves_the_text_filter(monitoring_app, fake_loki, monkeypatch):
    http, app = monitoring_app
    pid = await loki_project(http, fake_loki.url, filter=None)
    fake_loki.labels = UNION
    fake_loki.fail_paths["/loki/api/v1/query_range"] = 500
    facts = await facts_of(app, pid)
    assert facts == LokiFacts(labels(*UNION), None, None)

    async def unreachable(*args, **kwargs):
        raise SourceUnreachable("unreachable", "Can't reach Shop logs: the connection was refused.")

    monkeypatch.setattr(LokiConnector, "level_field", unreachable)
    facts = await facts_of(app, pid)
    assert facts is not None and facts.labels == labels(*UNION)
    assert facts.level is None and facts.message is None


async def test_a_filtered_label_read_keeps_a_capped_number_of_streams(fake_loki, direct):
    fake_loki.series = [{"a": str(i)} for i in range(50000)] + [{"late": "1"}]
    found = await LokiConnector().label_names(
        direct(fake_loki.url, type="loki"),
        matchers=(Matcher("cluster", "=", "a"),),
        start=NOW - 7 * 86400,
        end=NOW,
    )
    assert found == ["a"]  # the last stream is past the cap
