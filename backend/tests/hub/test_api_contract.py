"""X230: the addresses that stay. Each one on omnikrux.com/docs/user/api answers a read token
with the fields that page names (more fields may come); the generated API pages are gone."""

import aiohttp

from omnikrux.hub.people.gate import SESSION_COOKIE
from tests.fakekube import kubeconfig_for
from tests.hub.split import split
from tests.secops.fakes import no_download

APPS = ("kubernetes", "monitoring", "infra", "compliance", "secops")
# The address (with {cluster} for the first cluster) and the fields its answer keeps; for a
# list answer, the fields of each item.
KEPT = {
    "/api/health": {"status"},
    "/api/hub/me": {"user", "grants"},
    "/api/clusters": {"id", "name", "state", "kubernetes_version"},
    "/api/clusters/{cluster}/assistant/resources/pods": {"items", "more"},
    "/api/monitoring/alerts/overview": {"counts", "firing", "engine"},
    "/api/monitoring/incidents": {"items", "next"},
    "/api/monitoring/checks": {"id", "name", "kind", "state"},
    "/api/infra/grade/findings": {"items", "total", "saving"},
    "/api/infra/costs": {"environments"},
    "/api/compliance/process": {"on", "issues", "passed", "open_blockers"},
    "/api/secops/findings": {"findings"},
}
GENERATED = ("/docs", "/redoc", "/openapi.json")


async def call(http, method: str, url: str, **kwargs):
    async with http.request(method, url, **kwargs) as r:
        return r.status, await r.json(content_type=None)


async def test_each_kept_address_answers_a_read_token(tmp_path, fake_api, monkeypatch):
    monkeypatch.setattr("omnikrux.secops.exploits.download", no_download)
    async with split(tmp_path, kubeconfig_for(fake_api), apps=APPS) as s:
        cookie = {"Cookie": f"{SESSION_COOKIE}={s.session}"}
        async with aiohttp.ClientSession() as http:
            status, made = await call(
                http,
                "POST",
                s.public + "/api/hub/my-tokens",
                headers=cookie,
                json={"name": "script", "expires_in_days": 1, "apps": list(APPS)},
            )
            assert status == 201, made
            bearer = {"Authorization": f"Bearer {made['token']}"}
            status, clusters = await call(http, "GET", s.public + "/api/clusters", headers=bearer)
            cluster = clusters[0]["id"]
            for address, fields in KEPT.items():
                status, body = await call(
                    http, "GET", s.public + address.format(cluster=cluster), headers=bearer
                )
                assert status == 200, (address, body)
                for item in body if isinstance(body, list) else [body]:
                    assert fields <= item.keys(), (address, fields - item.keys())
            status, pods = await call(
                http,
                "GET",
                s.public + f"/api/clusters/{cluster}/assistant/resources/pods",
                headers=bearer,
            )
            assert {"namespace", "name", "status", "ready"} <= pods["items"][0].keys()


async def test_no_generated_api_pages(tmp_path, fake_api, monkeypatch):
    monkeypatch.setattr("omnikrux.secops.exploits.download", no_download)
    async with split(tmp_path, kubeconfig_for(fake_api), apps=("infra",)) as s:
        cookie = {"Cookie": f"{SESSION_COOKIE}={s.session}"}
        async with aiohttp.ClientSession() as http:
            for path in GENERATED:
                for headers in ({}, cookie):
                    async with http.get(s.public + path, headers=headers) as r:
                        text = await r.text()
                    assert r.status != 200 or "openapi" not in text.lower(), path
            # Cloud's own versioned API keeps its description.
            async with http.get(s.public + "/api/infra/v1/openapi.json", headers=cookie) as r:
                assert r.status == 200
                assert "openapi" in await r.json()
