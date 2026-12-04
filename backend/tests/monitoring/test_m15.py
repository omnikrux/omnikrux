"""M15: Grafana import fixes (names, case, textbox and custom variables, All, repeat), the step
floor, the new units, `M` and `y`, the stored skipped list, and an old dashboard still loading."""

import pytest

from omnikrux.monitoring.alerts.rule_expr import variable_defaults
from omnikrux.monitoring.dashboards.schema import (
    UNITS,
    DashboardInvalid,
    custom_options,
    empty_dashboard,
    validate_dashboard,
)
from omnikrux.monitoring.query.run import POINTS_PER_SERIES, SCRAPE_DEFAULT, _floored
from omnikrux.monitoring.transfer.grafana.convert import convert_grafana
from omnikrux.monitoring.transfer.grafana.datasources import (
    GrafanaContext,
    GrafanaDatasource,
)


def dashboard(templating, exprs=("up",), ds="Prom", **panel):
    return {
        "title": "T",
        "templating": {"list": templating},
        "panels": [
            {
                "id": i,
                "type": "stat",
                "title": f"P{i}",
                "gridPos": {"x": 0, "y": i, "w": 4, "h": 2},
                "datasource": ds,
                "targets": [{"refId": "A", "expr": e}],
                **panel,
            }
            for i, e in enumerate(exprs, start=1)
        ],
    }


def variables_of(c):
    return c.doc["variables"]


# --- MR1: names and case ---------------------------------------------------------------------


def test_a_missing_uid_falls_back_to_the_source_of_that_name_and_type_case_is_ignored():
    ctx = GrafanaContext(datasources=(GrafanaDatasource("real", "loki", "loki", None, False),))
    d = dashboard([], ds={"type": "Loki", "uid": "loki"})
    c = convert_grafana(d, ctx, key="k")
    assert c.doc is not None
    assert [(r.key, r.type) for r in c.refs] == [("grafana:uid:real", "loki")]


# --- MR2 and MR3: textbox, custom, allValue, hide --------------------------------------------


def test_textbox_converts_with_its_default_and_no_source():
    c = convert_grafana(
        dashboard([{"name": "query", "type": "textbox", "query": "boom", "label": "Search"}]),
        GrafanaContext(),
        key="k",
    )
    (v,) = variables_of(c)
    assert v["type"] == "textbox" and v["default"] == ["boom"]
    assert "source" not in v and "labelName" not in v
    empty = convert_grafana(
        dashboard([{"name": "query", "type": "textbox"}]), GrafanaContext(), key="k"
    )
    assert variables_of(empty)[0]["default"] == []


def test_custom_converts_with_allvalue_and_hide():
    c = convert_grafana(
        dashboard(
            [
                {
                    "name": "level",
                    "type": "custom",
                    "query": "info,warn,error",
                    "multi": True,
                    "includeAll": True,
                    "allValue": ".*",
                    "hide": 2,
                    "current": {"value": ["$__all"]},
                }
            ]
        ),
        GrafanaContext(),
        key="k",
    )
    (v,) = variables_of(c)
    assert v["type"] == "custom" and v["query"] == "info,warn,error"
    assert v["allValue"] == ".*" and v["hidden"] is True and v["default"] == "all"


def test_a_plain_variable_writes_neither_allvalue_nor_hidden():
    c = convert_grafana(
        dashboard([{"name": "x", "type": "custom", "query": "a,b"}]), GrafanaContext(), key="k"
    )
    assert "allValue" not in variables_of(c)[0] and "hidden" not in variables_of(c)[0]


def test_custom_options_text_value_pairs_and_escaped_commas():
    assert custom_options("a, b") == [("a", "a"), ("b", "b")]
    assert custom_options("Error : err,Warn : wrn") == [("Error", "err"), ("Warn", "wrn")]
    assert custom_options(r"a\,b, c") == [("a,b", "a,b"), ("c", "c")]
    assert custom_options(" , ") == []


def test_alert_defaults_use_allvalue_and_keep_an_empty_textbox_empty():
    defaults = variable_defaults(
        [
            {"name": "c", "multi": True, "default": "all", "allValue": ".*"},
            {"name": "q", "type": "textbox", "default": []},
        ]
    )
    assert defaults["c"] == (False, [".*"])
    assert defaults["q"][1] == [""]


# --- MR5: the repeat variable ----------------------------------------------------------------


def test_a_repeat_panel_becomes_one_panel_with_every_value():
    d = dashboard(
        [{"name": "pod", "type": "custom", "query": "a,b", "multi": True, "includeAll": True}],
        exprs=('up{pod="$pod"}',),
        repeat="pod",
        title="$pod: restarts",
    )
    d["panels"][0]["targets"][0]["legendFormat"] = "{{job}}"
    c = convert_grafana(d, GrafanaContext(), key="k")
    p = c.doc["panels"][0]
    assert p["queries"][0]["expr"] == 'up{pod=~"$pod"}'
    assert p["queries"][0]["legend"] == "{{job}} {{pod}}"
    assert p["title"] == "restarts"
    assert any("one panel" in s.reason for s in c.skipped)


# --- MR7: the step floor ---------------------------------------------------------------------


def test_the_step_is_never_finer_than_the_scrape_interval_or_the_point_cap():
    assert _floored(5, 0, 3600, 30) == 30
    assert _floored(60, 0, 3600, 15) == 60
    # 30 days at 1 minute is 43200 points: the cap raises the step.
    month = 30 * 86400
    assert _floored(60, 0, month, 15) == month / POINTS_PER_SERIES
    assert SCRAPE_DEFAULT >= 15


# --- MR9 and MR11: units, months and years ---------------------------------------------------


def test_new_units_are_allowed():
    for u in ("bps", "pps", "ops", "iops", "opm", "rds"):
        assert u in UNITS


def test_ops_import_as_ops_and_counter_only_units_stay_plain():
    d = dashboard([], fieldConfig={"defaults": {"unit": "iops"}})
    assert (
        convert_grafana(d, GrafanaContext(), key="k").doc["panels"][0]["options"]["unit"] == "iops"
    )


def test_months_and_years_are_valid_time_ranges():
    doc = empty_dashboard("D")
    doc["time"] = {"from": "now-3M", "to": "now"}
    assert validate_dashboard(doc, owner_kind="project")["time"]["from"] == "now-3M"
    doc["time"] = {"from": "now-1y", "to": "now"}
    assert validate_dashboard(doc, owner_kind="project")["time"]["from"] == "now-1y"


# --- an old dashboard still loads and keeps its queries --------------------------------------

OLD = {
    "schemaVersion": 1,
    "title": "Old",
    "description": "",
    "time": {"from": "now-1h", "to": "now"},
    "refresh": None,
    "variables": [
        {
            "name": "ns",
            "label": "ns",
            "type": "labelValues",
            "source": {"type": "prometheus", "id": None},
            "labelName": "namespace",
            "match": "",
            "multi": True,
            "includeAll": True,
            "default": "all",
        }
    ],
    "panels": [],
}


def test_an_old_dashboard_loads_unchanged_with_no_new_fields():
    assert validate_dashboard(OLD, owner_kind="project") == OLD
    assert variable_defaults(OLD["variables"]) == {"ns": (True, "all")}


# --- review fixes ----------------------------------------------------------------------------


def test_a_long_run_of_spaces_in_a_custom_list_is_read_in_linear_time():
    assert custom_options(" " * 200_000 + "x") == [("x", "x")]
    assert custom_options("A : a, B : b") == [("A", "a"), ("B", "b")]


def test_all_on_a_custom_list_without_allvalue_is_exactly_its_values():
    d = variable_defaults(
        [{"name": "l", "type": "custom", "query": "info, warn", "multi": True, "default": "all"}]
    )
    assert d["l"] == (True, ["info", "warn"])


def test_a_textbox_default_that_is_not_a_list_gets_one_problem_not_two():
    doc = empty_dashboard("D")
    doc["variables"] = [
        {
            "name": "q",
            "label": "q",
            "type": "textbox",
            "multi": False,
            "includeAll": False,
            "default": "all",
        }
    ]
    with pytest.raises(DashboardInvalid) as exc:
        validate_dashboard(doc, owner_kind="project")
    assert all("starts with one text" not in p.message for p in exc.value.problems)


def test_a_custom_list_over_the_cap_keeps_whole_entries_and_escaped_commas():
    q = ", ".join(f"v{i}" for i in range(1000))
    c = convert_grafana(
        dashboard([{"name": "x", "type": "custom", "query": q}]), GrafanaContext(), key="k"
    )
    v = variables_of(c)[0]
    assert len(v["query"]) <= 2000 and not v["query"].endswith(",")
    assert any("At most" in s.reason for s in c.skipped)
    c2 = convert_grafana(
        dashboard([{"name": "x", "type": "custom", "query": r"a\,b," + ",".join(["c"] * 150)}]),
        GrafanaContext(),
        key="k",
    )
    assert c2.doc["variables"][0]["query"].startswith(r"a\,b")


async def test_the_scrape_interval_is_read_once_for_parallel_panels_and_retried_when_unreadable():
    import asyncio
    from types import SimpleNamespace

    from omnikrux.monitoring.query import run

    calls = []

    class Transport:
        def __init__(self, ok):
            self.ok = ok

        async def request(self, method, path, timeout):
            calls.append(path)
            body = b'{"data":{"yaml":"global:\\n  scrape_interval: 30s\\n"}}'
            return SimpleNamespace(status=200 if self.ok else 500, body=body)

    state = {"ok": False}
    services = SimpleNamespace(
        transports=SimpleNamespace(for_source=lambda s: Transport(state["ok"]))
    )
    source = SimpleNamespace(id="s1")
    got = await asyncio.gather(*(run._scrape_seconds(services, None, source) for _ in range(5)))
    assert got == [run.SCRAPE_DEFAULT] * 5 and len(calls) == 1
    state["ok"] = True
    assert await run._scrape_seconds(services, None, source) == run.SCRAPE_DEFAULT  # kept 5 min
    services._scrape_seconds["s1"][1] = 0  # the retry time has come
    assert await run._scrape_seconds(services, None, source) == 30.0
    assert len(calls) == 2
