import httpx
import pytest

from omnikrux.secops.platforms import PlatformError, Repo, _http
from omnikrux.secops.platforms.gitlab import GitLab

from .fakeweb import TOKEN, Web, ok

ROW = {
    "id": 5,
    "path_with_namespace": "grp/sub/app",
    "default_branch": "main",
    "visibility": "private",
    "archived": False,
    "web_url": "https://gitlab.com/grp/sub/app",
}
REPO = Repo("5", "grp/sub/app", "main", "sha1", False, False, "https://gitlab.com/grp/sub/app")
P = "/api/v4/projects/5"


def gl(web, base=None):
    return GitLab(TOKEN, base, transport=web.transport)


async def test_repos_pages_and_head():
    w = Web()
    nxt = '<https://gitlab.com/api/v4/projects?page=2>; rel="next"'
    empty = {
        **ROW,
        "id": 6,
        "path_with_namespace": "grp/empty",
        "default_branch": None,
        "visibility": "public",
    }
    w.on(
        "GET",
        "/api/v4/projects",
        lambda r: ok([ROW], headers={"Link": nxt}) if "page=2" not in str(r.url) else ok([empty]),
    )
    w.on("GET", f"{P}/repository/branches/main", ok({"commit": {"id": "sha1"}}))
    repos = await gl(w).repos()
    assert [(r.id, r.full_name, r.head, r.public) for r in repos] == [
        ("5", "grp/sub/app", "sha1", False),
        ("6", "grp/empty", "", True),
    ]
    assert w.seen[0].headers["private-token"] == TOKEN


async def test_self_managed_base_url():
    w = Web()
    w.on("GET", "/gl/api/v4/projects", ok([]))
    assert await gl(w, "https://git.example.com/gl").repos() == []
    assert str(w.seen[0].url).startswith("https://git.example.com/gl/api/v4/projects")


async def test_tree_and_read_encode_the_path():
    w = Web()
    w.on(
        "GET",
        f"{P}/repository/tree",
        ok([{"path": "Dockerfile", "type": "blob"}, {"path": "src", "type": "tree"}]),
    )
    w.on("GET", f"{P}/repository/files/.gitlab-ci.yml/raw", httpx.Response(200, content=b"a: 1\n"))
    w.on("GET", f"{P}/repository/files/ci%2Fb.yml/raw", httpx.Response(404))
    p = gl(w)
    assert await p.tree(REPO) == ["Dockerfile"]
    assert await p.read(REPO, ".gitlab-ci.yml") == "a: 1\n"
    assert await p.read(REPO, "ci/b.yml") is None


@pytest.mark.parametrize(
    "perms,want",
    [
        ({"project_access": {"access_level": 30}, "group_access": None}, True),
        ({"project_access": None, "group_access": {"access_level": 20}}, False),
        ({"project_access": None, "group_access": None}, False),
    ],
)
async def test_can_write(perms, want):
    w = Web()
    w.on("GET", P, ok({"permissions": perms}))
    assert await gl(w).can_write(REPO) is want


def fix_routes(w):
    w.on("GET", f"{P}/repository/branches/main", ok({"commit": {"id": "sha1"}}))
    w.on("GET", f"{P}/repository/files/Dockerfile", ok({}))
    w.on("GET", f"{P}/repository/files/new.yml", httpx.Response(404))
    w.on("POST", f"{P}/repository/commits", ok({"id": "c1"}))
    w.on(
        "POST",
        f"{P}/merge_requests",
        ok({"iid": 3, "web_url": "https://gitlab.com/grp/sub/app/-/merge_requests/3"}),
    )


async def test_open_fix():
    w = Web()
    fix_routes(w)
    mr = await gl(w).open_fix(
        REPO, "br", "Security fix: t", "body", {"Dockerfile": "FROM a\n", "new.yml": "x"}
    )
    assert (mr.number, mr.url) == ("3", "https://gitlab.com/grp/sub/app/-/merge_requests/3")
    c = w.bodies("POST", f"{P}/repository/commits")[0]
    assert c["start_sha"] == "sha1" and c["branch"] == "br"
    assert [(a["action"], a["file_path"]) for a in c["actions"]] == [
        ("update", "Dockerfile"),
        ("create", "new.yml"),
    ]
    assert w.bodies("POST", f"{P}/merge_requests")[0]["target_branch"] == "main"


async def test_conflict_when_the_default_branch_moved():
    w = Web()
    fix_routes(w)
    w.on("GET", f"{P}/repository/branches/main", ok({"commit": {"id": "other"}}))
    with pytest.raises(PlatformError) as e:
        await gl(w).open_fix(REPO, "br", "t", "b", {"Dockerfile": "x"})
    assert e.value.code == "conflict"


async def test_next_link_on_another_public_name_is_requested_on_our_host():
    w = Web()
    w.on(
        "GET",
        "/api/v4/projects",
        lambda r: (
            ok(
                [],
                headers={"Link": '<http://internal-name:8080/api/v4/projects?page=2>; rel="next"'},
            )
            if "page=2" not in str(r.url)
            else ok([])
        ),
    )
    assert await gl(w).repos() == []
    assert {r.url.host for r in w.seen} == {"gitlab.com"}


async def test_open_fix_conflict_when_branch_exists():
    w = Web()
    fix_routes(w)
    w.on(
        "POST",
        f"{P}/repository/commits",
        httpx.Response(400, json={"message": "A branch called 'br' already exists."}),
    )
    with pytest.raises(PlatformError) as e:
        await gl(w).open_fix(REPO, "br", "t", "b", {"Dockerfile": "x"})
    assert e.value.code == "conflict"


async def test_failed_mr_removes_the_branch():
    w = Web()
    fix_routes(w)
    w.on("POST", f"{P}/merge_requests", httpx.Response(403))
    w.on("DELETE", f"{P}/repository/branches/br", httpx.Response(204))
    with pytest.raises(PlatformError):
        await gl(w).open_fix(REPO, "br", "t", "b", {"Dockerfile": "x"})
    assert any(r.method == "DELETE" for r in w.seen)


@pytest.mark.parametrize(
    "raw,state",
    [("opened", "open"), ("locked", "open"), ("merged", "merged"), ("closed", "closed")],
)
async def test_fix_state(raw, state):
    w = Web()
    w.on("GET", f"{P}/merge_requests/3", ok({"state": raw}))
    assert await gl(w).fix_state(REPO, "3") == state


@pytest.mark.parametrize(
    "resp,code,wait",
    [
        (httpx.Response(401), "auth", None),
        (httpx.Response(404), "not_found", None),
        (httpx.Response(403), "forbidden", None),
        (httpx.Response(429, headers={"Retry-After": "30"}), "rate_limited", 30.0),
        (httpx.Response(429), "rate_limited", 60.0),
    ],
)
async def test_errors(resp, code, wait):
    w = Web()
    w.on("GET", P, resp)
    with pytest.raises(PlatformError) as e:
        await gl(w).can_write(REPO)
    assert (e.value.code, e.value.retry_after) == (code, wait)


async def test_an_answer_without_end_is_cut_off(monkeypatch):
    monkeypatch.setattr(_http, "MAX_ANSWER", 10_000)

    async def forever():
        while True:
            yield b"x" * 1000

    w = Web()
    w.on("GET", f"{P}/repository/files/a/raw", lambda r: httpx.Response(200, content=forever()))
    with pytest.raises(PlatformError) as e:
        await gl(w).call("GET", "projects/5/repository/files/a/raw")
    assert e.value.code == "unreachable" and "too large" in str(e.value)


async def test_an_answer_packed_twice_is_not_read():
    w = Web()
    w.on("GET", f"{P}/x", lambda r: httpx.Response(200, content=b"x", headers={"content-encoding": "gzip, gzip"}))  # fmt: skip
    with pytest.raises(PlatformError) as e:
        await gl(w).call("GET", "projects/5/x")
    assert e.value.code == "unreachable"
