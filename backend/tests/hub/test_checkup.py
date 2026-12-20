"""Hub checkup fixes: a browser hanging up, gzip, HEAD, and who hears about a cluster."""

import asyncio
import logging

import aiohttp
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from omnikrux.joinkey import HEADER
from tests.fakekube import kubeconfig_for
from tests.hub.split import KEYS, bind, serving, split
from tests.hub.test_split import get, heartbeat


def fake_app(hits: list) -> FastAPI:
    api = FastAPI()

    @api.get("/api/calendar/big")
    async def big():
        return [{"name": f"item-{i}", "value": "x" * 40} for i in range(2000)]

    @api.get("/api/calendar/endless")
    async def endless():
        async def chunks():
            while True:
                yield b"x" * 1000
                await asyncio.sleep(0.01)

        return StreamingResponse(chunks())

    @api.get("/api/calendar/stuck")
    async def stuck():
        await asyncio.sleep(30)

    @api.post("/api/calendar/slow")
    async def slow(request: Request):
        hits.append(len(await request.body()))
        return {}

    @api.get("/internal/clusters/{cluster_id}/uses")
    async def uses(cluster_id: str):
        hits.append(("uses", cluster_id))
        return {"items": []}

    @api.post("/internal/clusters/{cluster_id}/forget")
    async def forget(cluster_id: str):
        hits.append(("forget", cluster_id))
        return {}

    return api


async def register(s, base: str) -> None:
    async with aiohttp.ClientSession() as http:
        beat = heartbeat("calendar", base)
        async with http.post(
            f"{s.internal}/internal/apps/heartbeat", json=beat, headers={HEADER: KEYS["calendar"]}
        ) as r:
            assert r.status == 200


async def test_gzip_head_and_a_browser_that_hangs_up(tmp_path, caplog):
    hits: list = []
    sock = bind()
    async with split(tmp_path, apps=()) as s, serving(fake_app(hits), [sock]):
        await register(s, f"http://127.0.0.1:{sock.getsockname()[1]}")
        async with aiohttp.ClientSession(auto_decompress=False) as http:
            async with http.get(
                f"{s.public}/api/calendar/big", headers={"Accept-Encoding": "gzip"}
            ) as r:
                assert r.headers["Content-Encoding"] == "gzip"
                assert len(await r.read()) < 20_000
            async with http.head(f"{s.public}/") as r:
                assert r.status == 200 or r.status == 404  # no static dir here: never 405
                assert r.status != 405
        # A POST that promises 1000 bytes, sends 10, then the browser goes away.
        host, port = s.public.removeprefix("http://").split(":")
        with caplog.at_level(logging.DEBUG, logger="omnikrux.hub.proxy"):
            _, writer = await asyncio.open_connection(host, int(port))
            writer.write(
                b"POST /api/calendar/slow HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                b"Content-Length: 1000\r\nContent-Type: application/json\r\n\r\n0123456789"
            )
            await writer.drain()
            await asyncio.sleep(0.2)
            writer.close()
            await asyncio.sleep(0.5)
        assert not [
            r
            for r in caplog.records
            if r.name == "omnikrux.hub.proxy" and r.levelno >= logging.WARNING
        ]
        assert (await get(f"{s.public}/api/hub/apps"))[0] == 200


async def test_only_cluster_apps_hear_about_a_cluster(tmp_path, fake_api):
    hits: list = []
    sock = bind()
    async with (
        split(tmp_path, kubeconfig_for(fake_api), apps=()) as s,
        serving(fake_app(hits), [sock]),
    ):
        await register(s, f"http://127.0.0.1:{sock.getsockname()[1]}")
        _, clusters = await get(f"{s.public}/api/clusters")
        cluster_id = clusters[0]["id"]
        assert (await get(f"{s.public}/api/clusters/{cluster_id}/uses"))[0] == 200
        await s.hub.state.directory.call_all("POST", f"/internal/clusters/{cluster_id}/forget")
        assert hits == []  # Calendar keeps nothing on a cluster: never asked


async def test_upstream_released_when_client_disconnects(tmp_path, monkeypatch):
    released: list[int] = []
    original = aiohttp.ClientResponse.release
    monkeypatch.setattr(
        aiohttp.ClientResponse, "release", lambda self: (released.append(1), original(self))[1]
    )
    sock = bind()
    async with split(tmp_path, apps=()) as s, serving(fake_app([]), [sock]):
        await register(s, f"http://127.0.0.1:{sock.getsockname()[1]}")
        host, port = s.public.removeprefix("http://").split(":")
        reader, writer = await asyncio.open_connection(host, int(port))
        writer.write(b"GET /api/calendar/endless HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        await writer.drain()
        await reader.read(500)
        writer.close()  # the browser leaves mid-answer
        for _ in range(50):
            if released:
                break
            await asyncio.sleep(0.1)
        assert released


async def test_headers_deadline(tmp_path, monkeypatch):
    from omnikrux.hub import proxy

    monkeypatch.setattr(proxy, "HEADERS_SECONDS", 0.1)
    sock = bind()
    async with split(tmp_path, apps=()) as s, serving(fake_app([]), [sock]):
        await register(s, f"http://127.0.0.1:{sock.getsockname()[1]}")
        status, _ = await get(f"{s.public}/api/calendar/stuck")
        assert status == 502 or status == 503
