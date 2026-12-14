"""Delivery of a tool's rules, from the Alertmanager's counters; and what watches capacity."""

from datetime import UTC, datetime, timedelta

from omnikrux.monitoring.delivery import Counters, judge
from omnikrux.monitoring.evidence import watches_capacity

ONE = {"ops": {"email"}, "null": set()}
NOW = datetime(2026, 12, 14, 9, tzinfo=UTC)


def series(value, integration="email", job="am", **labels):
    return ({"integration": integration, "job": job, "namespace": "mon"} | labels, value)


def judged(receivers, sent, failed=(), receiver="ops", steps=169, failed_at=()):
    oldest = NOW.timestamp() - 7 * 86400 + 3600
    jobs = {(x[0]["namespace"], x[0]["job"]): x[0] for x in sent}
    counters = Counters(
        sent,
        failed,
        [(labels, oldest) for labels in jobs.values()],
        [(labels, steps) for labels in jobs.values()],
        failed_at,
    )
    return judge(receiver, receivers, counters, "mon", "Prom", NOW)


def zeros(sent):
    return [(labels, 0) for labels, _ in sent]


def state(receivers, sent, failed=None, receiver="ops"):
    return judged(receivers, sent, zeros(sent) if failed is None else failed, receiver).state


def test_delivery_from_the_counters():
    assert state(ONE, [series(3)], [series(0)]) == "ok"
    assert state(ONE, [series(3)], [series(1.01)]) == "failed"
    assert state(ONE, [series(3)], []) == "unknown"  # no failure counter
    assert state(ONE, [series(0)]) == "idle"
    assert state(ONE, []) == "unknown"
    shared = {"ops": {"email"}, "dev": {"email"}}
    assert state(shared, [series(3)]) == "unknown"
    named = [series(0, receiver_name="ops"), series(5, receiver_name="dev")]
    assert state(shared, named) == "idle"
    # two Alertmanagers scraped: only the linked one's namespace counts, else it can't be told
    other = ({"integration": "email", "job": "am2", "namespace": "other"}, 9)
    assert state(ONE, [series(0), other]) == "idle"
    assert state(ONE, [series(1), series(1, job="am2")]) == "unknown"


def test_the_history_reaches_only_as_far_as_the_counters():
    got = judged(ONE, [series(3)], [series(0)])
    assert got.since == NOW - timedelta(days=7) + timedelta(hours=1)
    assert judged(ONE, [series(3)], [series(0)], steps=100).state == "unknown"  # holes
    at = NOW - timedelta(days=2)
    got = judged(ONE, [series(3)], [series(2)], failed_at=[series(at.timestamp())])
    assert (got.state, got.failed_at) == ("failed", at)


def test_capacity_rules_are_found_by_metric_or_tag():
    yes = ("node_filesystem_avail_bytes / node_filesystem_size_bytes < 0.1",
           "sum(rate(container_cpu_usage_seconds_total[5m])) > 1",
           "kubelet_volume_stats_used_bytes > 1",
           "instance:node_memory_utilisation:ratio > 0.9")  # fmt: skip
    assert all(watches_capacity("x", e) for e in yes)
    assert not watches_capacity("High latency", "rate(http_requests_total[5m]) > 1")
    assert watches_capacity("Queue full [capacity]", "queue_depth > 9")
    assert not watches_capacity("Exporter down", 'up{job="node_disk_exporter"} == 0')
