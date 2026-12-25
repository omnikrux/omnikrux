"""The alive call: one outside address, called every minute, shown only as its host."""

import json

import httpx

URL = "https://hc-ping.example.com/ping/secret-key-123"


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="OK")


def _run(hub):
    return hub.run(hub.app.state.alive.call_once())


def test_save_shows_only_the_host_and_is_audited_without_the_address(hub):
    assert hub.get("/api/hub/alive").json()["set"] is False
    answer = hub.put("/api/hub/alive", json={"url": URL})
    assert answer.status_code == 200, answer.text
    assert answer.json()["host"] == "hc-ping.example.com"
    assert "secret-key" not in hub.get("/api/hub/alive").text
    assert "secret-key" not in json.dumps(hub.get("/api/audit").json())
    assert [r for r in hub.get("/api/audit").json()["records"] if r["action"] == "alive_change"]
    stored = hub.run(hub.app.state.alive.url())
    assert stored == URL
    assert hub.put("/api/hub/alive", json={"url": None}).json()["set"] is False


def test_refused_addresses(hub):
    for bad in ("http://example.com/x", "https://169.254.169.254/x", "nope"):
        assert hub.put("/api/hub/alive", json={"url": bad}).status_code == 422


def test_one_get_per_call_and_none_when_unset(hub):
    _run(hub)
    assert hub.outside.calls == []
    hub.put("/api/hub/alive", json={"url": URL})
    hub.outside.on("GET", URL, _ok)
    _run(hub)
    (call,) = hub.outside.calls
    assert call.method == "GET"
    assert hub.get("/api/hub/alive").json()["last_ok_at"]


def test_a_timeout_is_a_plain_message_and_never_raises(hub):
    hub.put("/api/hub/alive", json={"url": URL})

    def slow(request):
        raise httpx.ReadTimeout(f"slow {request.url}")

    hub.outside.on("GET", URL, slow)
    _run(hub)
    out = hub.get("/api/hub/alive").json()
    assert out["last_message"] == "Timed out" and out["last_ok_at"] is None
    assert "secret-key" not in json.dumps(out)
    hub.outside.on("GET", URL, _ok)  # the next call works: the state recovers
    _run(hub)
    assert hub.get("/api/hub/alive").json()["last_message"] is None
