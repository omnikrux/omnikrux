"""The Loki connector, against the real local fake through a direct transport."""

import pytest

from omnikrux.monitoring.query.filters import Matcher
from omnikrux.monitoring.query.series import TRUNCATED_WARNING
from omnikrux.monitoring.sources.connector import (
    NOTE_STREAM_SERIES_TRUNCATED,
    ConnectorQuery,
    QueryRejected,
    TestResult,
)
from omnikrux.monitoring.sources.loki import (
    LEVEL_LABELS,
    LEVEL_SAMPLE,
    LokiConnector,
    level_field_of,
    sample_selector,
)
from tests.monitoring.fakes import Canned

NAME = "Loki · test"
A = [Matcher("cluster", "=", "a")]


async def test_loki_test_reports_version(fake_loki, direct):
    connector, t = LokiConnector(), direct(fake_loki.url, "loki", NAME)
    assert await connector.test(t, NAME) == TestResult(True, "3.3.0", None)
    fake_loki.mode = "no_buildinfo"
    assert await connector.test(t, NAME) == TestResult(True, None, None)
    fake_loki.mode = "not_prometheus"
    got = await connector.test(t, NAME)
    assert got == TestResult(
        False, None, f"{NAME} answered, but not like a Loki server. Check the address and its path."
    )


async def test_loki_streams_and_metrics(fake_loki, direct):
    fake_loki.results['{app="x"}'] = {
        "resultType": "streams",
        "result": [{"stream": {"app": "x"}, "values": [["1700000000000000000", "hello"]]}],
    }
    fake_loki.results['rate({app="x"}[1m])'] = {
        "resultType": "matrix",
        "result": [{"metric": {"app": "x"}, "values": [[1_700_000_000, "0.5"]]}],
    }
    connector, t = LokiConnector(), direct(fake_loki.url, "loki", NAME)
    query = ConnectorQuery(
        "range", '{app="x"}', start=1, end=2, step=1, limit=50, direction="forward"
    )
    logs = await connector.query(t, query, NAME)
    assert logs.result_type == "streams"
    assert logs.streams[0].labels == {"app": "x"}
    assert logs.streams[0].entries == [("1700000000000000000", "hello")]
    sent = fake_loki.requests[-1]
    assert sent.path == "/loki/api/v1/query_range"
    assert sent.params["limit"] == ["50"] and sent.params["direction"] == ["forward"]
    metric = await connector.query(t, ConnectorQuery("range", 'rate({app="x"}[1m])'), NAME)
    assert metric.result_type == "matrix"
    assert metric.series[0].labels == {"app": "x"}
    assert metric.series[0].points == [(1_700_000_000.0, 0.5)]


async def test_loki_fields_with_and_without_matchers(fake_loki, direct):
    fake_loki.labels = ["app", "namespace"]
    connector, t = LokiConnector(), direct(fake_loki.url, "loki", NAME)
    plain = await connector.describe_fields(t, matchers=())
    assert plain.metrics == () and plain.labels == ("app", "namespace")
    assert fake_loki.requests[-1].path == "/loki/api/v1/labels"
    filtered = await connector.describe_fields(t, matchers=A)
    assert fake_loki.requests[-1].path == "/loki/api/v1/series"
    assert fake_loki.requests[-1].params["match[]"] == ['{cluster="a"}']
    assert filtered.metrics == ()


async def test_loki_series_labels_are_collected():
    body = b'{"status":"success","data":[{"app":"x","pod":"p1"},{"app":"y","env":"e"}]}'
    got = await LokiConnector().describe_fields(Canned(200, body), matchers=A)
    assert got.labels == ("app", "env", "pod")


async def test_loki_label_values(fake_loki, direct):
    fake_loki.label_values["app"] = ["x", "y", "z"]
    got = await LokiConnector().label_values(
        direct(fake_loki.url, "loki", NAME), "app", matchers=A, limit=2
    )
    assert got == ["x", "y"]
    assert fake_loki.requests[-1].params["query"] == ['{cluster="a"}']


async def test_loki_alerting_follows_ruler(fake_loki, direct):
    connector, t = LokiConnector(), direct(fake_loki.url, "loki", NAME)
    on = await connector.alerting(t, cluster=None)
    assert (on.omnikrux_engine, on.tool_engine, on.reason) == (True, "loki_ruler", None)
    fake_loki.ruler = False
    off = await connector.alerting(t, cluster=None)
    assert (off.omnikrux_engine, off.tool_engine, off.reason) == (
        True,
        None,
        "This Loki doesn't have its ruler turned on.",
    )


async def test_loki_alerting_counts_an_empty_ruler_as_on(fake_loki, direct):
    """Loki answers a list of rules with 404 "no rule groups found" while its ruler holds none."""
    fake_loki.ruler_empty_404 = True
    got = await LokiConnector().alerting(direct(fake_loki.url, "loki", NAME), cluster=None)
    assert (got.omnikrux_engine, got.tool_engine, got.reason) == (True, "loki_ruler", None)


@pytest.mark.parametrize("status", [400, 422])
async def test_loki_refuses_with_plain_text(status):
    with pytest.raises(QueryRejected) as caught:
        await LokiConnector().query(
            Canned(status, b"parse error at line 1, col 1: bad"),
            ConnectorQuery("instant", "{"),
            NAME,
        )
    assert caught.value.code == "bad_query"
    assert caught.value.message == "parse error at line 1, col 1: bad"


async def test_streams_beyond_2000_are_truncated(fake_loki, direct):
    fake_loki.results['{app=~".+"}'] = {
        "resultType": "streams",
        "result": [
            {"stream": {"i": str(i)}, "values": [["1700000000000000000", "x"]]} for i in range(2001)
        ],
    }
    got = await LokiConnector().query(
        direct(fake_loki.url, "loki", NAME), ConnectorQuery("instant", '{app=~".+"}'), NAME
    )
    assert len(got.streams) == 2000
    assert got.truncated is True
    assert got.warnings == [TRUNCATED_WARNING]


@pytest.mark.parametrize("status", [401, 403])
async def test_loki_test_names_rejected_credentials(status):
    got = await LokiConnector().test(Canned(status), NAME)
    assert got == TestResult(
        False,
        None,
        f"{NAME} rejected the credentials (HTTP {status}). Check the source's authentication.",
    )


# --- The level field (which field holds a line's level, read from the lines themselves) -----------

NS = 1_000_000_000
NOW = 1_800_000_000.0
OTEL_SAMPLE = '{k8s_namespace_name=~".+"}'


def lines_of(*label_sets: dict[str, str]) -> dict:
    """A `query_range` answer: one line per label set, each its own stream (as Loki 3 answers
    when structured metadata such as `detected_level` is merged into the labels)."""
    return {
        "resultType": "streams",
        "result": [
            {"stream": labels, "values": [[str(1_700_000_000_000_000_000 + i), f"line {i}"]]}
            for i, labels in enumerate(label_sets)
        ],
    }


def test_level_field_prefers_detected_level():
    sample = [
        {"k8s_namespace_name": "a", "level": "info", "detected_level": "info"},
        {"k8s_namespace_name": "a", "level": "warn", "detected_level": "warn"},
        {"k8s_namespace_name": "a", "level": "info"},
    ]
    assert level_field_of(sample) == "detected_level"
    # An empty value doesn't count as having it.
    assert level_field_of([{"detected_level": ""}, {"level": "x"}]) is None


def test_level_field_takes_a_level_label_only_when_every_line_has_it():
    three_of_four = [{"level": "info"}, {"level": "error"}, {"level": "warn"}, {"app": "x"}]
    assert level_field_of(three_of_four) is None
    assert level_field_of([{"level": "info"}] * 4) == "level"
    assert level_field_of([{"severity": "INFO"}, {"severity": "ERROR"}]) == "severity"
    assert level_field_of([{"lvl": "i", "severity": "s"}, {"lvl": "e"}]) == "lvl"
    assert LEVEL_LABELS == ("level", "severity", "lvl")
    assert LEVEL_SAMPLE == 50


def test_level_field_of_no_lines_is_none():
    assert level_field_of([]) is None


async def test_level_field_reads_fifty_newest_lines_under_the_filter(fake_loki, direct):
    t = direct(fake_loki.url, "loki", NAME)
    fake_loki.results[OTEL_SAMPLE] = lines_of({"k8s_namespace_name": "a", "detected_level": "x"})
    found = await LokiConnector().level_field(t, OTEL_SAMPLE, matchers=(), start=NOW - 60, end=NOW)
    assert found == "detected_level"
    fake_loki.requests.clear()
    assert (
        await LokiConnector().level_field(t, OTEL_SAMPLE, matchers=A, start=NOW - 60, end=NOW)
        is None
    )
    [sent] = fake_loki.requests
    assert sent.path == "/loki/api/v1/query_range"
    assert sent.params["direction"] == ["backward"] and sent.params["limit"] == ["50"]
    [text] = sent.params["query"]
    assert 'k8s_namespace_name=~".+"' in text and 'cluster="a"' in text
    assert int(sent.params["start"][0]) == int((NOW - 60) * NS)
    assert int(sent.params["end"][0]) == int(NOW * NS)
    # A malformed answer is a refusal, as for the newest line.
    fake_loki.results[OTEL_SAMPLE] = {"resultType": "matrix", "result": []}
    with pytest.raises(QueryRejected):
        await LokiConnector().level_field(t, OTEL_SAMPLE, matchers=(), start=NOW - 60, end=NOW)


def test_the_sample_selector_takes_the_log_views_group():
    # The same rule as the Logs overview's group (`loki_labels.log_group`).
    assert sample_selector(["app", "k8s_namespace_name", "k8s_pod_name", "level"]) == OTEL_SAMPLE
    assert sample_selector(["namespace", "pod", "app"]) == '{namespace=~".+"}'
    # No Pod label set: the group fallback, never a namespace label alone.
    assert sample_selector(["job", "namespace"]) == '{job=~".+"}'
    assert sample_selector(["zone", "host", "__stream_shard__"]) == '{host=~".+"}'
    assert sample_selector(["k8s.pod.name"]) is None
    assert sample_selector([]) is None


async def test_catalog_names_its_level_field(fake_loki, direct):
    fake_loki.labels = ["k8s_namespace_name", "level"]
    fake_loki.label_values = {"k8s_namespace_name": ["shop"], "level": ["error"]}
    fake_loki.results[OTEL_SAMPLE] = lines_of(
        {"k8s_namespace_name": "shop", "detected_level": "info"},
        {"k8s_namespace_name": "shop", "detected_level": "error"},
    )
    cat = await LokiConnector().catalog(direct(fake_loki.url, type="loki"), matchers=(), now=NOW)
    assert cat.level_field == "detected_level"
    [sample] = [r for r in fake_loki.requests if r.path == "/loki/api/v1/query_range"]
    assert sample.params["query"] == [OTEL_SAMPLE] and sample.params["limit"] == ["50"]
    assert int(sample.params["start"][0]) == int((NOW - 604800) * NS)
    # The union of labels has `level`, but the lines this Loki selects don't carry it.
    fake_loki.results[OTEL_SAMPLE] = lines_of({"k8s_namespace_name": "shop"})
    cat = await LokiConnector().catalog(direct(fake_loki.url, type="loki"), matchers=(), now=NOW)
    assert cat.level_field is None


async def test_catalog_answers_when_the_level_sample_fails(fake_loki, direct):
    fake_loki.labels = ["k8s_namespace_name"]
    fake_loki.label_values = {"k8s_namespace_name": ["shop"]}
    fake_loki.fail_paths["/loki/api/v1/query_range"] = 500
    cat = await LokiConnector().catalog(direct(fake_loki.url, type="loki"), matchers=(), now=NOW)
    assert cat.level_field is None
    assert [s.name for s in cat.streams] == ["k8s_namespace_name"] and cat.notes == ()


async def test_catalog_says_when_streams_beyond_the_cap_were_left_out(fake_loki, direct):
    fake_loki.series = [{"job": "a"}] * 5000 + [{"job": "a", "late": "x"}]
    t = direct(fake_loki.url, type="loki")
    cat = await LokiConnector().catalog(t, matchers=(Matcher("job", "=", "a"),), now=NOW)
    assert NOTE_STREAM_SERIES_TRUNCATED in cat.notes
    assert "late" not in [s.name for s in cat.streams]
    fake_loki.series = [{"job": "a"}] * 5000
    cat = await LokiConnector().catalog(t, matchers=(Matcher("job", "=", "a"),), now=NOW)
    assert NOTE_STREAM_SERIES_TRUNCATED not in cat.notes
