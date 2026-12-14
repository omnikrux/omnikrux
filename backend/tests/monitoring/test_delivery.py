"""Delivery of a tool's rules, from the Alertmanager's counters; and what watches capacity."""

from omnikrux.monitoring.delivery import judge
from omnikrux.monitoring.evidence import watches_capacity

ONE = {"ops": {"email"}, "null": set()}


def series(value, integration="email", job="am", **labels):
    return ({"integration": integration, "job": job, "namespace": "mon"} | labels, value)


def state(receivers, sent, failed=(), receiver="ops"):
    return judge(receiver, receivers, sent, failed, "mon", "Prom")[0]


def test_delivery_from_the_counters():
    assert state(ONE, [series(3)], [series(0)]) == "ok"
    assert state(ONE, [series(3)], [series(1.01)]) == "failed"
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


def test_capacity_rules_are_found_by_metric_or_tag():
    yes = ("node_filesystem_avail_bytes / node_filesystem_size_bytes < 0.1",
           "sum(rate(container_cpu_usage_seconds_total[5m])) > 1",
           "kubelet_volume_stats_used_bytes > 1",
           "instance:node_memory_utilisation:ratio > 0.9")  # fmt: skip
    assert all(watches_capacity("x", e) for e in yes)
    assert not watches_capacity("High latency", "rate(http_requests_total[5m]) > 1")
    assert watches_capacity("Queue full [capacity]", "queue_depth > 9")
