"""M18 source and query fixes: a hostile or slow answer never freezes the console."""

import asyncio
import threading
import time
from types import SimpleNamespace

import pytest

from omnikrux.monitoring import addresses
from omnikrux.monitoring.dashboards.schema import DashboardInvalid, validate_dashboard
from omnikrux.monitoring.query import api as query_api
from omnikrux.monitoring.query import run
from omnikrux.monitoring.sources import connector, transport
from tests.monitoring.test_panel_alerts import board, panel
from tests.monitoring.test_query_batch import BATCH


async def test_big_answer_parsed_off_loop():
    main = threading.get_ident()
    where = []

    def work():
        where.append(threading.get_ident())

    await connector.off_loop(10, work)
    await connector.off_loop(connector.BIG_ANSWER + 1, work)
    assert where[0] == main and where[1] != main


async def test_slow_dns_is_bounded_and_cached(monkeypatch):
    calls = []

    async def slow(*args, **kwargs):
        calls.append(1)
        await asyncio.sleep(10)

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", slow)
    monkeypatch.setattr(addresses, "LOOKUP_SECONDS", 0.05)
    addresses._cache.clear()
    started = time.monotonic()
    assert await addresses.resolves_blocked("http://slow.example.test/") is False
    assert time.monotonic() - started < 1

    async def metadata(*args, **kwargs):
        calls.append(1)
        return [(2, 1, 6, "", ("169.254.169.254", 0))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", metadata)
    calls.clear()
    for _ in range(2):
        assert await addresses.resolves_blocked("http://meta.example.test/") is True
    assert len(calls) == 1  # the second answer came from the cache
    addresses._cache.clear()


def test_too_many_panels_stops_before_layout():
    spec = board(*[panel(f"p-{i}", f"P{i}", x=0) for i in range(5000)])
    started = time.monotonic()
    with pytest.raises(DashboardInvalid) as caught:
        validate_dashboard(spec, owner_kind="project")
    assert time.monotonic() - started < 2
    assert [p.path for p in caught.value.problems] == ["panels"]


class _Source:
    def __init__(self, body: bytes):
        self.body = body

    def request(self, method, path, **kwargs):
        async def answer():
            return SimpleNamespace(status=200, body=self.body)

        return answer()


def _services(body: bytes):
    return SimpleNamespace(transports=SimpleNamespace(for_source=lambda source: _Source(body)))


@pytest.mark.parametrize(
    "yaml, expected",
    [
        ("global:\n  scrape_interval: 30s\n", (30.0, True)),
        ("\n" * 300_000, (run.SCRAPE_DEFAULT, False)),
        ("scrape_interval: " + "9" * 400 + "s", (run.SCRAPE_DEFAULT, False)),
        ("scrape_interval: " + "9" * 5000 + "s", (run.SCRAPE_DEFAULT, False)),
    ],
)
async def test_scrape_read_survives_a_hostile_config(yaml, expected):
    import json

    body = json.dumps({"data": {"yaml": yaml}}).encode()
    started = time.monotonic()
    assert await run._read_scrape(_services(body), None) == expected
    assert time.monotonic() - started < 1


async def test_batch_stops_at_total_point_budget(monitoring_app, monkeypatch):
    http, _ = monitoring_app
    from omnikrux.monitoring.query.series import QueryResponse, Series

    big = QueryResponse(
        result_type="matrix",
        series=[Series(labels={}, points=[(0.0, 1.0)] * 30_000)],
        source_id="s",
        source_name="s",
        source_type="prometheus",
        project_id="p",
        applied_filter="",
        query="up",
        took_ms=1,
    )

    async def fake_run(services, q, lookups):
        return big

    monkeypatch.setattr(query_api, "run_query", fake_run)
    items = [{"source_id": "s", "project_id": "p", "kind": "instant", "query": "up"}] * 10
    response = await http.post(BATCH, json={"queries": items})
    assert response.status_code == 200, response.text
    results = response.json()["results"]
    assert [r["ok"] for r in results] == [True] * 6 + [False] * 4
    assert results[6]["error"]["code"] == "too_large"


async def test_close_closes_idle_leases():
    closed = []

    class Stack:
        async def aclose(self):
            closed.append(1)

    connections = type("Connections", (), {})()
    lease = transport._Lease(Stack(), None)
    transport._leases[connections] = {"c1": lease}
    factory = transport.TransportFactory.__new__(transport.TransportFactory)
    factory._connections, factory._session, factory._contexts = connections, None, {}
    await factory.close()
    assert closed == [1] and transport._leases[connections] == {}
