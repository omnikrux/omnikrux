from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import pytest_asyncio

from omnikrux.config import Settings
from omnikrux.email.app import create_app
from omnikrux.email.providers import DEFAULT_ENDPOINTS
from tests.email.fakehub import KEY, FakeHub
from tests.signin import as_person


class Clock:
    def __init__(self) -> None:
        self.t = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.t

    def advance(self, **delta) -> None:
        self.t += timedelta(**delta)


@pytest.fixture(autouse=True)
def fresh_folder_lists():
    """Graph folder lists are reused for minutes; a test never inherits another's."""
    from omnikrux.email.providers import graph

    graph._folders.clear()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest_asyncio.fixture
async def fake_hub():
    async with FakeHub().serving() as hub:
        yield hub


@pytest.fixture
def start_email(tmp_path, fake_hub, clock):
    """`async with start_email(endpoints=...) as client`: the app with its lifespan run; the
    client carries the join key and a signed-in Email admin, `client.email` is the app."""

    @asynccontextmanager
    async def start(endpoints=DEFAULT_ENDPOINTS, now=clock, name="email"):
        settings = Settings(
            data_dir=tmp_path / name,
            kubeconfig="",
            in_container=False,
            join_key=KEY,
            hub_url=fake_hub.url,
        )
        app = create_app(settings, endpoints=endpoints, now=now)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://testserver",
                headers={"x-omnikrux-join-key": KEY, **as_person("email")},
            ) as client,
        ):
            client.email = app
            yield client

    return start


@pytest_asyncio.fixture
async def email_app(start_email):
    async with start_email() as client:
        yield client
