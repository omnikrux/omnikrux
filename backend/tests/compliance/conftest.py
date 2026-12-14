"""Compliance's served app against the fake hub."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx
import pytest_asyncio
from fastapi import FastAPI

from omnikrux.compliance.app import create_app
from omnikrux.config import Settings
from tests.compliance.fakehub import FakeHub
from tests.hub.split import KEYS, bind, serving
from tests.signin import as_person

KEY = KEYS["compliance"]


@dataclass
class Comp:
    hub: FakeHub
    app: FastAPI
    base: str


async def start(stack: AsyncExitStack, tmp_path) -> Comp:
    hub = FakeHub()
    hub_sock = bind()
    await stack.enter_async_context(serving(hub.app(), [hub_sock]))
    sock = bind()
    port = sock.getsockname()[1]
    settings = Settings(
        data_dir=tmp_path / "compliance",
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
    return Comp(hub, app, f"http://127.0.0.1:{port}")


@pytest_asyncio.fixture
async def comp(tmp_path) -> AsyncIterator[Comp]:
    async with AsyncExitStack() as stack:
        yield await start(stack, tmp_path)


@pytest_asyncio.fixture
async def app_for(comp):
    """A client signed in with one role on Compliance."""
    async with AsyncExitStack() as stack:

        async def make(
            role: str = "admin", email: str | None = None, person: str = "u-ada"
        ) -> httpx.AsyncClient:
            client = httpx.AsyncClient(
                base_url=comp.base,
                headers={
                    "X-OmniKrux-Join-Key": KEY,
                    "Origin": comp.base,
                    **as_person("compliance", role=role, person=person, email=email),
                },
                timeout=30,
            )
            stack.push_async_callback(client.aclose)
            return client

        yield make
