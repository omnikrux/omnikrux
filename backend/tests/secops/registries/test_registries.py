import httpx
import pytest

from omnikrux.secops.registries import RegistryError, make_registry
from omnikrux.secops.registries.acr import Acr
from omnikrux.secops.registries.dockerhub import DockerHub
from omnikrux.secops.registries.ghcr import Ghcr
from omnikrux.secops.registries.harbor import Harbor

from ..platforms.fakeweb import TOKEN, Web, ok


async def test_ghcr_lists_user_and_org_packages_and_tags():
    w = Web()
    w.on("GET", "/user/orgs", ok([{"login": "acme"}]))
    w.on("GET", "/user/packages", ok([{"name": "Mine", "owner": {"login": "Bob"}}]))
    w.on("GET", "/orgs/acme/packages", ok([{"name": "api", "owner": {"login": "acme"}}]))
    w.on(
        "GET",
        "/orgs/acme/packages/container/api/versions",
        ok(
            [
                {
                    "name": "sha256:a",
                    "created_at": "2026-01-01T00:00:00Z",
                    "metadata": {"container": {"tags": ["1.0"]}},
                },
                {
                    "name": "sha256:b",
                    "created_at": "2026-02-01T00:00:00Z",
                    "metadata": {"container": {"tags": ["1.1", "latest"]}},
                },
                {
                    "name": "sha256:c",
                    "created_at": "2026-03-01T00:00:00Z",
                    "metadata": {"container": {"tags": []}},
                },
            ]
        ),
    )
    g = Ghcr(TOKEN, username="bob", transport=w.transport)
    assert await g.repositories() == ["bob/mine", "acme/api"]
    refs = await g.tags("acme/api")
    assert [r.tag for r in refs] == ["1.1", "latest", "1.0"]
    assert refs[0].digest == "sha256:b" and refs[0].registry == "ghcr.io"
    assert g.auth() == ("bob", TOKEN)


async def test_ghcr_org_without_rights_is_skipped_but_user_error_raises():
    w = Web()
    w.on("GET", "/user/orgs", ok([{"login": "acme"}]))
    w.on("GET", "/user/packages", ok([]))
    w.on("GET", "/orgs/acme/packages", httpx.Response(403, json={}))
    assert await Ghcr(TOKEN, transport=w.transport).repositories() == []
    w.on("GET", "/user/packages", httpx.Response(403, json={}))
    with pytest.raises(RegistryError) as e:
        await Ghcr(TOKEN, transport=w.transport).repositories()
    assert e.value.code == "forbidden" and TOKEN not in str(e.value)


async def test_ghcr_cold_tags_try_org_then_user_and_records_skipped_org():
    w = Web()
    w.on("GET", "/orgs/bob/packages/container/app/versions", httpx.Response(404, json={}))
    w.on(
        "GET",
        "/users/bob/packages/container/app/versions",
        ok(
            [
                {
                    "name": "sha256:a",
                    "created_at": "2026-01-01T00:00:00Z",
                    "metadata": {"container": {"tags": ["1"]}},
                }
            ]
        ),
    )
    assert [r.tag for r in await Ghcr(TOKEN, transport=w.transport).tags("bob/app")] == ["1"]
    w.on("GET", "/users/bob/packages/container/app/versions", httpx.Response(404, json={}))
    with pytest.raises(RegistryError) as e:
        await Ghcr(TOKEN, transport=w.transport).tags("bob/app")
    assert e.value.code == "not_found"
    w.on("GET", "/user/orgs", ok([{"login": "acme"}]))
    w.on("GET", "/user/packages", ok([]))
    w.on("GET", "/orgs/acme/packages", httpx.Response(403, json={}))
    g = Ghcr(TOKEN, transport=w.transport)
    await g.repositories()
    assert g.skipped == ["acme"]


async def test_dockerhub_logs_in_and_pages():
    w = Web()
    w.on("POST", "/v2/users/login", ok({"token": "jwt1"}))
    w.on(
        "GET",
        "/v2/repositories/bob/",
        lambda r: (
            ok({"results": [{"name": "a"}], "next": "x"})
            if "page=1" in str(r.url)
            else ok({"results": [{"name": "b"}], "next": None})
        ),
    )
    w.on(
        "GET",
        "/v2/repositories/bob/a/tags",
        ok(
            {
                "results": [
                    {
                        "name": "old",
                        "digest": "sha256:1",
                        "tag_last_pushed": "2026-01-01T00:00:00Z",
                    },
                    {
                        "name": "new",
                        "digest": "sha256:2",
                        "tag_last_pushed": "2026-02-01T00:00:00Z",
                    },
                ],
                "next": None,
            }
        ),
    )
    d = DockerHub(TOKEN, "bob", transport=w.transport)
    assert await d.repositories() == ["bob/a", "bob/b"]
    assert [r.tag for r in await d.tags("bob/a")] == ["new", "old"]
    assert w.seen[1].headers["authorization"] == "JWT jwt1"
    assert len(w.bodies("POST", "/v2/users/login")) == 1


async def test_dockerhub_bad_token_is_auth():
    w = Web()
    w.on("POST", "/v2/users/login", httpx.Response(401, json={}))
    with pytest.raises(RegistryError) as e:
        await DockerHub(TOKEN, "bob", transport=w.transport).repositories()
    assert e.value.code == "auth"


async def test_harbor_projects_repos_artifacts():
    w = Web()
    w.on("GET", "/api/v2.0/projects", ok([{"name": "lib"}]))
    w.on("GET", "/api/v2.0/projects/lib/repositories", ok([{"name": "lib/web/app"}]))
    w.on(
        "GET",
        "/api/v2.0/projects/lib/repositories/web%252Fapp/artifacts",
        ok(
            [
                {
                    "digest": "sha256:z",
                    "tags": [{"name": "2", "push_time": "2026-02-01T00:00:00Z"}],
                },
                {"digest": "sha256:y", "tags": None},
            ]
        ),
    )
    h = Harbor(TOKEN, "https://harbor.acme.dev:8443/", "robot$x", transport=w.transport)
    assert await h.repositories() == ["lib/web/app"]
    refs = await h.tags("lib/web/app")
    assert [(r.registry, r.tag, r.digest) for r in refs] == [
        ("harbor.acme.dev:8443", "2", "sha256:z")
    ]
    assert h.auth() == ("robot$x", TOKEN)


async def test_acr_catalog_pages_and_tag_fallback():
    w = Web()
    w.on(
        "GET",
        "/v2/_catalog",
        lambda r: (
            ok({"repositories": ["b"]})
            if "last=a" in str(r.url)
            else ok(
                {"repositories": ["a"]}, headers={"Link": '</v2/_catalog?last=a&n=100>; rel="next"'}
            )
        ),
    )
    w.on(
        "GET",
        "/acr/v1/a/_tags",
        ok(
            {
                "tags": [
                    {"name": "1", "digest": "sha256:q", "lastUpdateTime": "2026-01-01T00:00:00Z"}
                ]
            }
        ),
    )
    a = Acr(TOKEN, "https://acme.azurecr.io", "tokname", transport=w.transport)
    assert await a.repositories() == ["a", "b"]
    assert [(r.registry, r.tag, r.digest) for r in await a.tags("a")] == [
        ("acme.azurecr.io", "1", "sha256:q")
    ]
    w.on("GET", "/acr/v1/b/_tags", httpx.Response(403, json={}))
    w.on("GET", "/v2/b/tags/list", ok({"name": "b", "tags": ["x", "y"]}))
    assert [(r.tag, r.digest) for r in await a.tags("b")] == [("x", None), ("y", None)]
    w.on("GET", "/acr/v1/c/_tags", httpx.Response(403, json={}))
    w.on("GET", "/v2/c/tags/list", ok({"name": "c", "tags": None}))
    assert await a.tags("c") == []


async def test_rate_limit_and_odd_answers():
    w = Web()
    w.on("GET", "/v2/_catalog", httpx.Response(429, headers={"Retry-After": "7"}))
    a = Acr(TOKEN, "https://acme.azurecr.io", "u", transport=w.transport)
    with pytest.raises(RegistryError) as e:
        await a.repositories()
    assert e.value.code == "rate_limited" and e.value.retry_after == 7
    w.on("GET", "/v2/_catalog", ok({"nope": 1}))
    with pytest.raises(RegistryError) as e:
        await a.repositories()
    assert e.value.code == "unreachable"


def test_make_registry_and_repr_hides_token():
    h = make_registry("harbor", TOKEN, "https://h.example.com", "u")
    assert TOKEN not in repr(h)
    with pytest.raises(ValueError):
        make_registry("harbor", TOKEN, None, "u")
    with pytest.raises(ValueError):
        make_registry("ecr", TOKEN)  # type: ignore[arg-type]
