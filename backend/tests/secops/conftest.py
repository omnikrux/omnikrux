"""Security's served app against the fake hub, a fake platform and stand-in checks."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI

from omnikrux.config import Settings
from omnikrux.secops import rules
from omnikrux.secops.app import create_app
from tests.hub.split import KEYS, bind, serving
from tests.secops import fakes
from tests.secops.fakehub import FakeHub
from tests.signin import as_person

KEY = KEYS["secops"]


@dataclass
class Sec:
    hub: FakeHub
    app: FastAPI
    base: str
    platform: fakes.FakePlatform

    @property
    def state(self):
        return self.app.state


@pytest.fixture
def stand_in_checks(monkeypatch):
    real = {
        k: v
        for k, v in rules.CHECKS.items()
        if k.startswith(("img.", "code.", "clusters.", "exposure.", "siem."))
    }
    monkeypatch.setattr(rules, "CHECKS", {**fakes.CHECKS, **real})
    monkeypatch.setattr(rules, "wanted", fakes.wanted)
    monkeypatch.setattr(rules, "scan", fakes.scan)


@pytest_asyncio.fixture
async def sec(tmp_path, stand_in_checks) -> AsyncIterator[Sec]:
    async with AsyncExitStack() as stack:
        hub = FakeHub()
        hub_sock = bind()
        await stack.enter_async_context(serving(hub.app(), [hub_sock]))
        sock = bind()
        port = sock.getsockname()[1]
        settings = Settings(
            data_dir=tmp_path / "secops",
            kubeconfig="",
            in_container=False,
            join_key=KEY,
            hub_url=f"http://127.0.0.1:{hub_sock.getsockname()[1]}",
            app_url=f"http://127.0.0.1:{port}",
        )
        app = create_app(settings, port=port, daily=False)
        await stack.enter_async_context(serving(app, [sock]))
        for _ in range(200):
            if hub.heartbeats:
                break
            await asyncio.sleep(0.02)
        platform = fakes.FakePlatform(events=hub.events)
        app.state.make_platform = platform.make
        app.state.tools = fakes.FakeTools(app.state)
        app.state.fetch = fakes.no_download
        yield Sec(hub, app, f"http://127.0.0.1:{port}", platform)


@pytest_asyncio.fixture
async def app_for(sec):
    """A client signed in with one role on Security."""
    async with AsyncExitStack() as stack:

        async def make(role: str = "admin", person: str = "u-ada") -> httpx.AsyncClient:
            client = httpx.AsyncClient(
                base_url=sec.base,
                headers={"X-OmniKrux-Join-Key": KEY, "Origin": sec.base,
                         **as_person("secops", role=role, person=person)},
                timeout=30,
            )  # fmt: skip
            stack.push_async_callback(client.aclose)
            return client

        yield make


async def settled(client, scan_id: str) -> dict:
    """The scan once it is no longer running."""
    for _ in range(250):
        scan = (await client.get(f"/api/secops/scans/{scan_id}")).json()
        if scan["state"] != "running":
            return scan
        await asyncio.sleep(0.02)
    raise AssertionError(f"scan still running: {scan}")


async def connect(client, **extra) -> dict:
    """An admin adds a GitHub connection; its first scan has settled."""
    body = {"kind": "github", "name": "Acme", "token": fakes.TOKEN, **extra}
    answer = await client.post("/api/secops/connections", json=body)
    assert answer.status_code == 201, answer.text
    conn = answer.json()
    conn["scan"] = await settled(client, conn["scan"]["id"])
    return conn


async def rescan(client, connection_id: str) -> dict:
    answer = await client.post("/api/secops/scans", json={"connection_id": connection_id})
    assert answer.status_code == 202, answer.text
    return await settled(client, answer.json()["scans"][0]["id"])
