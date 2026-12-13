"""A hub on a TestClient: the public port at http://testserver, the internal one at
`INTERNAL` (pass `internal=True` paths through `hub.internal`). Its calls to the outside
(providers, channels) go to `hub.outside`, a fake that answers only what a test routes."""

import base64
import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from omnikrux.config import Settings
from omnikrux.hub import APP_PREFIXES
from omnikrux.hub.main import create_app
from omnikrux.joinkey import HEADER
from tests.hub.split import HUB_KEYS, KEYS
from tests.signin import sign_in

DEFAULT = object()
INTERNAL = "http://hub:8081"
MS_TOKEN = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"


class FakeOutside:
    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.routes: list[tuple[str, str, Callable[[httpx.Request], httpx.Response]]] = []

    def on(self, method: str, url: str, answer: Callable[[httpx.Request], httpx.Response]):
        self.routes.insert(0, (method, url, answer))  # the newest route wins

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        for method, url, answer in self.routes:
            if request.method == method and str(request.url).startswith(url):
                return answer(request)
        raise httpx.ConnectError(f"no fake answers {request.method} {request.url}")

    def to(self, url: str) -> list[httpx.Request]:
        return [call for call in self.calls if str(call.url).startswith(url)]


class HubClient(TestClient):
    outside: FakeOutside

    def internal(
        self, method: str, path: str, *, app: str = "email", key: object = DEFAULT, **options
    ):
        """A call from `app` with its own join key (or `key`: None sends none)."""
        key = KEYS[app] if key is DEFAULT else key
        headers = ({HEADER: key} if key else {}) | options.pop("headers", {})
        return self.request(method, INTERNAL + path, headers=headers, **options)

    def run(self, coroutine):
        """Run a coroutine in the hub's own event loop (its stores live there)."""
        return self.portal.call(lambda: coroutine)

    def register(self, app_id: str, needs: list[str] | None = None) -> None:
        extra = {"needs": needs} if needs is not None else {}
        answer = self.internal(
            "POST", "/internal/apps/heartbeat", app=app_id, json=beat(app_id, **extra)
        )
        assert answer.status_code == 200, answer.text


def beat(app_id: str, **extra) -> dict:
    return {
        "id": app_id,
        "title": app_id.title(),
        "version": "0.1.0",
        "needs_hub": "0.2.0",
        "base_url": "http://127.0.0.1:8085",
        "prefixes": [APP_PREFIXES.get(app_id, (f"/api/{app_id}",))[0]],
        "ui_entry": f"/apps/{app_id}/entry.js",
        "started_at": datetime(2026, 12, 2, tzinfo=UTC).isoformat(),
        **extra,
    }


def id_token(claims: dict) -> str:
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
    return f"e30.{part}.sig"


def token_answer(
    email: str = "ana@example.com",
    refresh: str | None = "rt-1",
    access: str = "at-1",
    scope: str | None = None,
    expires_in: int = 3600,
) -> httpx.Response:
    body = {
        "access_token": access,
        "expires_in": expires_in,
        "id_token": id_token({"email": email}),
    }
    if refresh:
        body["refresh_token"] = refresh
    if scope is not None:
        body["scope"] = scope
    return httpx.Response(200, json=body)


def _hub(tmp_path, signed_in: bool):
    settings = Settings(data_dir=tmp_path, kubeconfig="", in_container=False, **HUB_KEYS)
    outside = FakeOutside()
    client = httpx.AsyncClient(transport=httpx.MockTransport(outside.handle))
    with HubClient(create_app(settings, internal_port=8081, outside_http=client)) as test_client:
        test_client.outside = outside
        if signed_in:
            sign_in(test_client)
        yield test_client


@pytest.fixture
def hub(tmp_path):
    """Signed in as the break-glass administrator."""
    yield from _hub(tmp_path, signed_in=True)


@pytest.fixture
def fresh_hub(tmp_path):
    """Just installed: not set up, nobody signed in."""
    yield from _hub(tmp_path, signed_in=False)
