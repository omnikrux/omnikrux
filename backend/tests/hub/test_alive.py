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


def test_a_call_that_never_finishes_times_out(hub, monkeypatch):
    import asyncio

    from omnikrux.hub import alive

    hub.put("/api/hub/alive", json={"url": URL})

    async def trickle(*args, **options):
        await asyncio.sleep(60)  # an answer that keeps a read alive forever

    monkeypatch.setattr(alive, "_post", trickle)
    monkeypatch.setattr(alive, "SEND_SECONDS", 0.05)
    _run(hub)
    assert hub.get("/api/hub/alive").json()["last_message"] == "Timed out"


def test_the_loop_goes_on_after_a_failure(hub, monkeypatch):
    import asyncio

    from omnikrux.hub import alive

    state = hub.app.state.alive
    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(state, "call_once", flaky)
    monkeypatch.setattr(alive, "EVERY_SECONDS", 0.01)

    async def go():
        task = asyncio.create_task(state.run())
        await asyncio.sleep(0.2)
        task.cancel()

    hub.run(go())
    assert len(calls) >= 2


def test_an_unreadable_saved_address_can_be_replaced(hub):
    from omnikrux.hub.models import HubSetting

    hub.put("/api/hub/alive", json={"url": URL})

    async def spoil():
        async with hub.app.state.sessionmaker() as session:
            await session.merge(HubSetting(key="alive_url", value="not-encrypted"))
            await session.commit()

    hub.run(spoil())
    out = hub.get("/api/hub/alive")
    assert (
        out.status_code == 200
        and out.json()["set"]
        and "can't be read" in out.json()["last_message"]
    )
    assert hub.put("/api/hub/alive", json={"url": URL}).json()["host"] == "hc-ping.example.com"
