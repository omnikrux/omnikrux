"""The Assistant's served app against the fake hub and a fake model provider."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from dataclasses import dataclass

import httpx
import pytest_asyncio
from fastapi import FastAPI

from omnikrux.assistant.app import create_app
from omnikrux.config import Settings
from tests.assistant.fakehub import FakeHub
from tests.fakellm import FakeLLM
from tests.hub.split import KEYS, bind, serving
from tests.signin import as_person

KEY = KEYS["assistant"]


@dataclass
class Asst:
    hub: FakeHub
    app: FastAPI
    base: str
    llm: FakeLLM
    llm_url: str

    @property
    def state(self):
        return self.app.state


@pytest_asyncio.fixture
async def asst(tmp_path) -> AsyncIterator[Asst]:
    async with AsyncExitStack() as stack:
        hub, llm = FakeHub(), FakeLLM()
        hub_sock, llm_sock, sock = bind(), bind(), bind()
        await stack.enter_async_context(serving(hub.app(), [hub_sock]))
        await stack.enter_async_context(serving(llm.app(), [llm_sock]))
        port = sock.getsockname()[1]
        settings = Settings(
            data_dir=tmp_path / "assistant",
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
        yield Asst(hub, app, f"http://127.0.0.1:{port}", llm,
                   f"http://127.0.0.1:{llm_sock.getsockname()[1]}/v1")  # fmt: skip


@pytest_asyncio.fixture
async def as_role(asst):
    """A client signed in with one role on the Assistant."""
    async with AsyncExitStack() as stack:

        async def make(role: str = "admin", person: str = "u-ada") -> httpx.AsyncClient:
            client = httpx.AsyncClient(
                base_url=asst.base,
                headers={"X-OmniKrux-Join-Key": KEY, "Origin": asst.base,
                         **as_person("assistant", role=role, person=person)},
                timeout=30,
            )  # fmt: skip
            stack.push_async_callback(client.aclose)
            return client

        yield make
