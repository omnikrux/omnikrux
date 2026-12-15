import httpx
import pytest

from omnikrux.secops.platforms import PlatformError, Repo
from omnikrux.secops.platforms.github import GitHub, _api_url

from .fakeweb import TOKEN, Web, ok

ROW = {
    "id": 7,
    "full_name": "acme/app",
    "default_branch": "main",
    "private": False,
    "archived": False,
    "html_url": "https://github.com/acme/app",
}
REPO = Repo("7", "acme/app", "main", "abc123", True, False, "https://github.com/acme/app")


def gh(web):
    return GitHub(TOKEN, transport=web.transport)


def test_enterprise_base_url():
    assert _api_url("https://ghe.example.com/") == "https://ghe.example.com/api/v3"
    assert _api_url("https://ghe.example.com/api/v3") == "https://ghe.example.com/api/v3"
    assert _api_url(None) == "https://api.github.com"


async def test_repos_pages_and_head():
    w = Web()
    second = {**ROW, "id": 8, "full_name": "acme/old", "archived": True, "private": True}
    w.on(
        "GET",
        "/user/repos",
        lambda r: (
            ok([ROW], headers={"Link": '<https://api.github.com/user/repos?page=2>; rel="next"'})
            if "page=2" not in str(r.url)
            else ok([second])
        ),
    )
    w.on("GET", "/repos/acme/app/commits/main", httpx.Response(200, text="abc123\n"))
    w.on(
        "GET",
        "/repos/acme/old/commits/main",
        httpx.Response(409, json={"message": "Git Repository is empty."}),
    )
    repos = await gh(w).repos()
    assert [(r.full_name, r.head, r.public, r.archived) for r in repos] == [
        ("acme/app", "abc123", True, False),
        ("acme/old", "", False, True),
    ]
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in w.seen)


async def test_paging_never_leaves_our_host():
    w = Web()
    w.on(
        "GET",
        "/user/repos",
        lambda r: (
            ok([], headers={"Link": '<https://evil.example/user/repos?page=2>; rel="next"'})
            if "page=2" not in str(r.url)
            else ok([])
        ),
    )
    assert await gh(w).repos() == []
    assert {r.url.host for r in w.seen} == {
        "api.github.com"
    }  # the token never went to the other host


async def test_endless_paging_stops():
    w = Web()
    w.on(
        "GET",
        "/user/repos",
        ok([], headers={"Link": '<https://api.github.com/user/repos>; rel="next"'}),
    )
    with pytest.raises(PlatformError) as e:
        await gh(w).repos()
    assert e.value.code == "unreachable"


async def test_answer_that_is_not_json_is_a_platform_error():
    w = Web()
    w.on("GET", "/user/repos", httpx.Response(200, text="<html>portal " + TOKEN))
    with pytest.raises(PlatformError) as e:
        await gh(w).repos()
    assert e.value.code == "unreachable" and TOKEN not in repr(e.value) + str(e.value.__context__)


async def test_one_locked_repo_does_not_hide_the_rest():
    w = Web()
    w.on("GET", "/user/repos", ok([ROW, {**ROW, "id": 9, "full_name": "acme/locked"}]))
    w.on("GET", "/repos/acme/app/commits/main", httpx.Response(200, text="abc123"))
    w.on("GET", "/repos/acme/locked/commits/main", httpx.Response(403, json={"message": "blocked"}))
    assert [r.full_name for r in await gh(w).repos()] == ["acme/app"]


async def test_tree_and_read():
    w = Web()
    w.on(
        "GET",
        "/repos/acme/app/git/trees/abc123",
        ok({"tree": [{"path": "a", "type": "tree"}, {"path": ".github/w.yml", "type": "blob"}]}),
    )
    w.on(
        "GET", "/repos/acme/app/contents/.github/w.yml", httpx.Response(200, content=b"on: push\n")
    )
    w.on("GET", "/repos/acme/app/contents/gone", httpx.Response(404))
    w.on(
        "GET",
        "/repos/acme/app/contents/big",
        httpx.Response(403, json={"errors": [{"code": "too_large"}]}),
    )
    w.on("GET", "/repos/acme/app/contents/bin", httpx.Response(200, content=b"\xff\xfe\x00"))
    w.on("GET", "/repos/acme/app/contents/huge", httpx.Response(200, content=b"x" * 1_000_001))
    w.on("GET", "/repos/acme/app/contents/denied", httpx.Response(403, json={"message": "no"}))
    p = gh(w)
    assert await p.tree(REPO) == [".github/w.yml"]
    assert await p.read(REPO, ".github/w.yml") == "on: push\n"
    assert [await p.read(REPO, x) for x in ("gone", "big", "bin", "huge")] == [None] * 4
    with pytest.raises(PlatformError) as e:
        await p.read(REPO, "denied")
    assert e.value.code == "forbidden"
    assert await p.tree(Repo("1", "a/b", "main", "", True, False, "u")) == []


async def test_can_write():
    w = Web()
    w.on("GET", "/repos/acme/app", ok({"permissions": {"push": True}}))
    assert await gh(w).can_write(REPO) is True
    w.on("GET", "/repos/acme/app", ok({"permissions": {"push": False}}))
    assert await gh(w).can_write(REPO) is False
    assert await gh(w).can_write(Repo("7", "acme/app", "main", "abc", True, True, "u")) is False


def fix_routes(w):
    w.on("GET", "/repos/acme/app/commits/main", httpx.Response(200, text="abc123"))
    w.on("GET", "/repos/acme/app/git/commits/abc123", ok({"tree": {"sha": "t0"}}))
    w.on("POST", "/repos/acme/app/git/trees", ok({"sha": "t1"}))
    w.on("POST", "/repos/acme/app/git/commits", ok({"sha": "c1"}))
    w.on("POST", "/repos/acme/app/git/refs", ok({}))
    w.on(
        "POST",
        "/repos/acme/app/pulls",
        ok({"number": 12, "html_url": "https://github.com/acme/app/pull/12"}),
    )


async def test_open_fix():
    w = Web()
    fix_routes(w)
    pr = await gh(w).open_fix(
        REPO, "omnikrux/fix-x-abc123", "Security fix: t", "body", {"Dockerfile": "FROM a\n"}
    )
    assert (pr.number, pr.url) == ("12", "https://github.com/acme/app/pull/12")
    assert w.bodies("POST", "/repos/acme/app/git/trees")[0] == {
        "base_tree": "t0",
        "tree": [{"path": "Dockerfile", "mode": "100644", "type": "blob", "content": "FROM a\n"}],
    }
    assert w.bodies("POST", "/repos/acme/app/git/commits")[0]["parents"] == ["abc123"]
    assert w.bodies("POST", "/repos/acme/app/git/refs")[0] == {
        "ref": "refs/heads/omnikrux/fix-x-abc123",
        "sha": "c1",
    }
    assert w.bodies("POST", "/repos/acme/app/pulls")[0]["base"] == "main"


async def test_open_fix_conflict_when_branch_exists():
    w = Web()
    fix_routes(w)
    w.on(
        "POST",
        "/repos/acme/app/git/refs",
        httpx.Response(422, json={"message": "Reference already exists"}),
    )
    with pytest.raises(PlatformError) as e:
        await gh(w).open_fix(REPO, "b", "t", "b", {"a": "b"})
    assert e.value.code == "conflict"


async def test_conflict_when_the_default_branch_moved():
    w = Web()
    fix_routes(w)
    w.on("GET", "/repos/acme/app/commits/main", httpx.Response(200, text="newer"))
    with pytest.raises(PlatformError) as e:
        await gh(w).open_fix(REPO, "b", "t", "b", {"a": "b"})
    assert e.value.code == "conflict"
    assert not [r for r in w.seen if r.method == "POST"]


async def test_cleanup_encodes_the_branch_name():
    w = Web()
    fix_routes(w)
    w.on("POST", "/repos/acme/app/pulls", httpx.Response(403))
    w.on("DELETE", "/repos/acme/app/git/refs/heads/a%23b/c", httpx.Response(204))
    with pytest.raises(PlatformError):
        await gh(w).open_fix(REPO, "a#b/c", "t", "b", {"a": "b"})
    assert [r.url.raw_path.decode() for r in w.seen if r.method == "DELETE"] == [
        "/repos/acme/app/git/refs/heads/a%23b/c"
    ]


async def test_failed_pr_removes_the_branch():
    w = Web()
    fix_routes(w)
    w.on("POST", "/repos/acme/app/pulls", httpx.Response(403, json={"message": "no"}))
    w.on("DELETE", "/repos/acme/app/git/refs/heads/br", httpx.Response(204))
    with pytest.raises(PlatformError):
        await gh(w).open_fix(REPO, "br", "t", "b", {"a": "b"})
    assert any(r.method == "DELETE" for r in w.seen)


@pytest.mark.parametrize(
    "body,state",
    [
        ({"state": "open"}, "open"),
        ({"state": "closed", "merged": True}, "merged"),
        ({"state": "closed", "merged": False}, "closed"),
    ],
)
async def test_fix_state(body, state):
    w = Web()
    w.on("GET", "/repos/acme/app/pulls/12", ok(body))
    assert await gh(w).fix_state(REPO, "12") == state


@pytest.mark.parametrize(
    "resp,code,wait",
    [
        (httpx.Response(401), "auth", None),
        (httpx.Response(404), "not_found", None),
        (httpx.Response(403, json={"message": "x"}), "forbidden", None),
        (httpx.Response(429, headers={"Retry-After": "17"}), "rate_limited", 17.0),
        (
            httpx.Response(403, headers={"x-ratelimit-remaining": "0", "retry-after": "5"}),
            "rate_limited",
            5.0,
        ),
        (httpx.Response(500), "unreachable", None),
    ],
)
async def test_errors(resp, code, wait):
    w = Web()
    w.on("GET", "/repos/acme/app", resp)
    with pytest.raises(PlatformError) as e:
        await gh(w).can_write(REPO)
    assert e.value.code == code
    assert e.value.retry_after == wait


async def test_network_failure_is_unreachable():
    def boom(request):
        raise httpx.ConnectError("cannot connect to https://api.github.com/x", request=request)

    with pytest.raises(PlatformError) as e:
        await GitHub(TOKEN, transport=httpx.MockTransport(boom)).can_write(REPO)
    assert e.value.code == "unreachable" and "api.github.com" not in str(e.value)
