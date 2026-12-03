from omnikrux.monitoring.query.promql_text import metric_names


def test_an_aggregation_is_not_a_metric():
    assert metric_names("sum by (job) (up)") == ["up"]
    assert metric_names("sum without (job) (kube_pod_info)") == ["kube_pod_info"]
    assert metric_names("quantile by (x) (0.9, rate(a_total[5m]))") == ["a_total"]
    assert metric_names("sum(up) by (job)") == ["up"]
