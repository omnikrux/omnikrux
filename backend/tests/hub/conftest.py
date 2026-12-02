"""A hub on a TestClient: the public port at http://testserver, the internal one at
`INTERNAL` (pass `internal=True` paths through `hub.internal`)."""

import pytest
from fastapi.testclient import TestClient

from omnikrux.config import Settings
from omnikrux.hub.main import create_app
from omnikrux.joinkey import HEADER

KEY = "k" * 40
INTERNAL = "http://hub:8081"


class HubClient(TestClient):
    def internal(self, method: str, path: str, *, key: str | None = KEY, **options):
        headers = {HEADER: key} if key else {}
        return self.request(method, INTERNAL + path, headers=headers, **options)

    def run(self, coroutine):
        """Run a coroutine in the hub's own event loop (its stores live there)."""
        return self.portal.call(lambda: coroutine)


@pytest.fixture
def hub(tmp_path):
    settings = Settings(data_dir=tmp_path, kubeconfig="", in_container=False, join_key=KEY)
    with HubClient(create_app(settings, internal_port=8081)) as client:
        yield client
