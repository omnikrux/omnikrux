"""X36 SA-15: one body size limit for every app, before a route reads the body."""

import httpx
import pytest

from omnikrux.config import Settings
from omnikrux.email.app import create_app as create_email
from omnikrux.monitoring.app import create_app as create_monitoring
from tests.signin import as_person

KEY = "k" * 40
HEADERS = {"x-omnikrux-join-key": KEY} | as_person("email", "operator")


def client(make, tmp_path) -> httpx.AsyncClient:
    app = make(Settings(data_dir=tmp_path, join_key=KEY, in_container=False))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://app")


@pytest.mark.parametrize(
    ("make", "path", "size", "status"),
    [
        (create_monitoring, "/api/monitoring/sources", 6 * 1024 * 1024, 413),
        (create_email, "/api/email/drafts", 31 * 1024 * 1024, 413),
        # Under its own limit the request reaches the route (which has its own answer).
        (create_email, "/api/email/drafts", 6 * 1024 * 1024, 422),
    ],
)
async def test_a_body_over_the_limit_is_413_by_content_length(tmp_path, make, path, size, status):
    async with client(make, tmp_path) as http:
        answer = await http.post(path, content=b"x" * size, headers=HEADERS)
    assert answer.status_code == status


async def test_a_chunked_body_over_the_limit_is_413(tmp_path):
    async def chunks():
        for _ in range(6):
            yield b"x" * (1024 * 1024)

    async with client(create_monitoring, tmp_path) as http:
        answer = await http.post("/api/monitoring/sources", content=chunks(), headers=HEADERS)
    assert answer.status_code == 413
    assert answer.json()["detail"]["code"] == "too_large"


async def test_a_monitoring_import_keeps_its_larger_limit(tmp_path):
    async with client(create_monitoring, tmp_path) as http:
        answer = await http.post(
            "/api/monitoring/import/preview", content=b"x" * (6 * 1024 * 1024), headers=HEADERS
        )
    assert answer.status_code != 413
