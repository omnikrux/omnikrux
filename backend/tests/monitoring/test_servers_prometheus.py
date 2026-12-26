"""Servers from a connected Prometheus (M27): two rows for one machine, a slow source alone, the
first 200 with the count, a search over all, and quotes escaped in every link."""

from omnikrux.monitoring.servers import prometheus
from omnikrux.monitoring.servers.prometheus import QUERIES, escaped, logs_query
from tests.monitoring.fakes import serve_fake_prometheus
from tests.monitoring.test_query_api import add_source

URL = "/api/monitoring/servers/from-sources"


def vector(*rows: tuple[dict, float]) -> dict:
    return {
        "resultType": "vector",
        "result": [{"metric": m, "value": [1700000000, str(v)]} for m, v in rows],
    }


def seed(fake, names: list[str]) -> None:
    ids = [{"instance": f"{n}:9100", "job": "node", "nodename": n} for n in names]
    plain = [{k: i[k] for k in ("instance", "job")} for i in ids]
    fake.results[QUERIES["name"]] = vector(*((i, 1) for i in ids))
    fake.results[QUERIES["up"]] = vector(*((i, 1) for i in plain))
    fake.results[QUERIES["cpu"]] = vector(*((i, 12.5) for i in plain))


async def test_a_machine_in_prometheus_and_in_our_list_is_a_row_with_its_source(
    monitoring_app, fake_prometheus
):
    http, _ = monitoring_app
    await add_source(http, fake_prometheus.url, name="Prod")
    seed(fake_prometheus, ["shop-1"])
    [source] = (await http.get(URL)).json()["sources"]
    [row] = source["servers"]
    assert (source["name"], source["error"], source["total"]) == ("Prod", None, 1)
    assert (row["host"], row["up"], row["cpu"], row["memory"], row["failed_services"]) == (
        "shop-1", True, 12.5, None, None,
    )  # fmt: skip
    assert row["dashboard"] is None and row["logs"] is None and row["grafana"] is None


async def test_a_slow_source_does_not_hold_the_others(monitoring_app, fake_prometheus, monkeypatch):
    http, _ = monitoring_app
    monkeypatch.setattr(prometheus, "SOURCE_SECONDS", 4.0)
    async with serve_fake_prometheus() as slow:
        slow.mode = "hang"
        await add_source(http, slow.url, name="Slow")
        await add_source(http, fake_prometheus.url, name="Fast")
        seed(fake_prometheus, ["a"])
        got = {s["name"]: s for s in (await http.get(URL)).json()["sources"]}
        slow.release.set()
    assert got["Slow"]["error"] == "Slow did not answer in 6 seconds."
    assert got["Slow"]["servers"] == []
    assert got["Fast"]["error"] is None and got["Fast"]["total"] == 1


async def test_two_thousand_servers_show_the_first_200_and_search_finds_the_rest(
    monitoring_app, fake_prometheus
):
    http, _ = monitoring_app
    await add_source(http, fake_prometheus.url, name="Big")
    seed(fake_prometheus, [f"host-{n:04d}" for n in range(2000)])
    [source] = (await http.get(URL)).json()["sources"]
    assert source["total"] == 2000 and len(source["servers"]) == 200
    assert source["servers"][0]["host"] == "host-0000"
    [found] = (await http.get(URL, params={"find": "host-1999"})).json()["sources"]
    assert found["total"] == 1 and found["servers"][0]["host"] == "host-1999"


async def test_a_machine_without_a_name_series_is_not_a_server(monitoring_app, fake_prometheus):
    http, _ = monitoring_app
    await add_source(http, fake_prometheus.url)
    fake_prometheus.results[QUERIES["cpu"]] = vector(({"instance": "x:1", "job": "j"}, 5))
    assert (await http.get(URL)).json()["sources"][0]["servers"] == []


def test_a_host_name_with_quotes_is_escaped():
    assert escaped('a"b\\c') == 'a\\"b\\\\c'
    assert logs_query("host", 'a"}') == '{host="a\\"}"}'


async def test_a_search_is_short(monitoring_app):
    http, _ = monitoring_app
    assert (await http.get(URL, params={"find": "x" * 101})).status_code == 422


async def test_a_hanging_loki_costs_the_logs_link_not_the_servers(
    monitoring_app, fake_prometheus, monkeypatch
):
    from tests.monitoring.fakes import serve_fake_loki

    http, _ = monitoring_app
    monkeypatch.setattr(prometheus, "LINKS_SECONDS", 0.5)
    async with serve_fake_loki() as loki:
        loki.mode = "hang"
        await add_source(http, fake_prometheus.url, name="Prod")
        await add_source(http, loki.url, name="Logs", type="loki")
        seed(fake_prometheus, ["a"])
        [source] = (await http.get(URL)).json()["sources"]
        loki.release.set()
    assert source["error"] is None and source["total"] == 1
    assert source["servers"][0]["logs"] is None
