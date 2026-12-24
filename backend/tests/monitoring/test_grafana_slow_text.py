"""A hostile shared dashboard must not stall Monitoring (audit S-9)."""

import time

import pytest

from omnikrux.monitoring.transfer.grafana.alerts import _seconds
from omnikrux.monitoring.transfer.grafana.expressions import convert_expr
from omnikrux.monitoring.transfer.grafana.layout import _px
from omnikrux.monitoring.transfer.grafana.panels import _one_panel_for_repeat


def test_hostile_dashboard_text_is_cheap_and_refused():
    started = time.monotonic()
    assert _seconds("1" * 40000 + "x") is None
    assert _px("1" + " " * 40000 + "x") is None
    queries = [{"expr": "a" * 40000 + "=" + " " * 100, "legend": ""}]
    _one_panel_for_repeat("env", queries, "t")
    assert time.monotonic() - started < 1
    assert _px("12 px") == 12.0 and _seconds("1h30m") == 5400


def test_repeat_still_swaps_the_label_compare():
    queries = [{"expr": 'up{env="$env"}', "legend": ""}]
    _one_panel_for_repeat("env", queries, "t")
    assert queries[0]["expr"] == 'up{env=~"$env"}'


@pytest.mark.parametrize("piece", ["[[a:", "${a:", "[["])
def test_unclosed_variables_are_cheap(piece):
    started = time.monotonic()
    convert_expr(piece * (200_000 // len(piece)), frozenset())
    assert time.monotonic() - started < 1
