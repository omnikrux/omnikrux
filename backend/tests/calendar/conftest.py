"""Calendar's served app against the fake hub."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import inspect

from omnikrux.calendar.app import create_app
from omnikrux.calendar.providers import Endpoints
from omnikrux.config import Settings
from tests.calendar.fakehub import FakeHub
from tests.hub.split import KEY, bind, serving
from tests.signin import as_person

NOW = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)


@dataclass
class Cal:
    client: httpx.AsyncClient
    hub: FakeHub
    app: FastAPI
    base: str


async def table_names(app: FastAPI) -> set[str]:
    async with app.state.engine.connect() as conn:
        return set(await conn.run_sync(lambda c: inspect(c).get_table_names()))


async def start_cal(
    stack: AsyncExitStack,
    tmp_path,
    *,
    endpoints: Endpoints = Endpoints(),  # noqa: B008
    scheduler: bool = False,
    accounts: list[dict] | None = None,
) -> Cal:
    hub = FakeHub(accounts=accounts or [])
    hub_sock = bind()
    await stack.enter_async_context(serving(hub.app(), [hub_sock]))
    sock = bind()
    port = sock.getsockname()[1]
    settings = Settings(
        data_dir=tmp_path / "calendar",
        kubeconfig="",
        in_container=False,
        join_key=KEY,
        hub_url=f"http://127.0.0.1:{hub_sock.getsockname()[1]}",
        app_url=f"http://127.0.0.1:{port}",
    )
    app = create_app(settings, port=port, endpoints=endpoints, scheduler=scheduler)
    await stack.enter_async_context(serving(app, [sock]))
    for _ in range(200):
        if hub.heartbeats:
            break
        await asyncio.sleep(0.02)
    base = f"http://127.0.0.1:{port}"
    client = httpx.AsyncClient(
        base_url=base,
        headers={"X-OmniKrux-Join-Key": KEY, "Origin": base, **as_person("calendar")},
        timeout=30,
    )
    stack.push_async_callback(client.aclose)
    app.state.clock = lambda: NOW
    return Cal(client, hub, app, base)


@pytest_asyncio.fixture
async def cal(tmp_path) -> AsyncIterator[Cal]:
    async with AsyncExitStack() as stack:
        yield await start_cal(stack, tmp_path)
