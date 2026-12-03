"""X21 security fixes: SA-11 (a new address asks for its secrets again), SA-19 (metadata and
link-local addresses are refused), SA-20 (a trailing newline is not a name), SA-21 (an oversized
body is refused before it is read)."""

import pytest

from omnikrux.monitoring import addresses
from omnikrux.monitoring.sources import transport
from omnikrux.monitoring.sources.rules import moved
from tests.monitoring.test_grafana_api import GRAFANA, by_url
from tests.monitoring.test_sources_api import BASE, bearer_body


async def test_a_moved_source_must_get_its_token_again(monitoring_app, fake_prometheus):
    http, _ = monitoring_app
    created = (await http.post(BASE, json=bearer_body(fake_prometheus.url))).json()
    elsewhere = fake_prometheus.url.replace("127.0.0.1", "localhost")
    refused = await http.patch(f"{BASE}/{created['id']}", json={"url": elsewhere})
    assert refused.status_code == 422
    # Headers carry secrets too.
    only_token = {"url": elsewhere, "auth": {"type": "bearer", "token": "new-token"}}
    assert (await http.patch(f"{BASE}/{created['id']}", json=only_token)).status_code == 422
    both = only_token | {"headers": [{"name": "X-Scope-OrgID", "value": "v"}]}
    assert (await http.patch(f"{BASE}/{created['id']}", json=both)).status_code == 200
    # The same address, or a path change, still keeps what is stored.
    same = await http.patch(f"{BASE}/{created['id']}", json={"name": "Renamed"})
    assert same.status_code == 200 and same.json()["auth"]["has_token"] is True


async def test_a_moved_grafana_must_get_its_token_again(monitoring_app, fake_grafana_auth):
    http, _ = monitoring_app
    body = by_url(fake_grafana_auth.url) | {"auth": {"type": "bearer", "token": "t-SECRET"}}
    created = await http.post(GRAFANA, json=body)
    assert created.status_code in (200, 201), created.text
    gid = created.json()["id"]
    elsewhere = fake_grafana_auth.url.replace("127.0.0.1", "localhost")
    assert (await http.patch(f"{GRAFANA}/{gid}", json={"url": elsewhere})).status_code == 422
    again = {"url": elsewhere, "auth": {"type": "bearer", "token": "new"}}
    assert (await http.patch(f"{GRAFANA}/{gid}", json=again)).status_code == 200


def test_moved_compares_scheme_host_and_port():
    assert not moved("http://a:80/x", "http://A/y")
    assert moved("http://a", "https://a") and moved("http://a", "http://b")
    assert moved("http://a:9090", "http://a:9091")


@pytest.mark.parametrize(
    "url",
    ["http://169.254.169.254/latest", "https://[fe80::1]/", "http://[::ffff:169.254.169.254]/"],
)
def test_metadata_and_link_local_addresses_are_refused(url):
    assert addresses.literal_blocked(url)
    with pytest.raises(ValueError):
        transport.validate_url(url)


def test_private_and_loopback_addresses_stay_allowed():
    for url in ("http://10.0.0.5:9090", "http://127.0.0.1:9090", "http://prometheus.lan"):
        assert not addresses.literal_blocked(url)


async def test_a_source_at_a_metadata_address_is_refused(monitoring_app):
    http, _ = monitoring_app
    body = bearer_body("http://169.254.169.254/") | {"headers": []}
    assert (await http.post(BASE, json=body)).status_code == 422


async def test_a_webhook_at_a_metadata_address_is_refused(monitoring_app):
    http, _ = monitoring_app
    made = await http.post(
        "/api/monitoring/alerts/contact-points",
        json={"name": "Meta", "type": "webhook", "settings": {"url": "http://169.254.169.254/"}},
    )
    assert made.status_code == 422, made.text


async def test_a_name_that_resolves_to_a_blocked_address_is_refused(monkeypatch):
    async def lookup(self, host, port, **kw):
        return [(2, 1, 6, "", ("169.254.169.254", 0))]

    monkeypatch.setattr("asyncio.BaseEventLoop.getaddrinfo", lookup)
    assert await addresses.resolves_blocked("http://innocent.example/")


@pytest.mark.parametrize("name", ["ns\n", "svc\n"])
def test_a_trailing_newline_is_not_a_cluster_name(name):
    assert transport._DNS_LABEL.fullmatch(name) is None
    assert transport._PORT.fullmatch("80\n") is None
    assert transport._TOKEN.fullmatch("X-Header\n") is None


async def test_an_oversized_body_is_refused_before_it_is_read(monitoring_app):
    http, _ = monitoring_app
    big = b" " * (5 * 1024 * 1024)
    for path in ("/api/monitoring/query", "/api/monitoring/grafana/test"):
        got = await http.post(path, content=big, headers={"Content-Type": "application/json"})
        assert got.status_code == 413, (path, got.status_code)


@pytest.mark.parametrize("host", ["::ffff:169.254.169.254", "fd00:ec2::254", "fe80::1"])
def test_email_hosts_written_as_bare_ipv6_are_refused(host):
    assert addresses.literal_blocked(addresses.bare_host_url(host))
    assert not addresses.literal_blocked(addresses.bare_host_url("2001:db8::1"))
