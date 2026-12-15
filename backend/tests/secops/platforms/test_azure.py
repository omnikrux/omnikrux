import httpx
import pytest

from omnikrux.secops.platforms import PlatformError, Repo, make_platform
from omnikrux.secops.platforms.azure import AzureDevOps

from .fakeweb import TOKEN, Web, ok

BASE = "https://dev.azure.com/acme"
ROW = {
    "id": "r1",
    "name": "app",
    "defaultBranch": "refs/heads/main",
    "isDisabled": False,
    "webUrl": f"{BASE}/Proj%20X/_git/app",
    "project": {"name": "Proj X", "visibility": "private"},
}
REPO = Repo("r1", "acme/Proj X/app", "main", "sha1", False, False, ROW["webUrl"])
R = "/acme/Proj%20X/_apis/git/repositories/r1"


def az(web):
    return AzureDevOps(TOKEN, BASE, transport=web.transport)


def test_needs_an_organization_address():
    with pytest.raises(ValueError):
        make_platform("azure", TOKEN)


async def test_repos_pages_projects_and_finds_head():
    w = Web()
    w.on(
        "GET",
        "/acme/_apis/projects",
        lambda r: (
            ok(
                {
                    "value": [{"name": "Proj X"}],
                },
                headers={"x-ms-continuationtoken": "t2"},
            )
            if "continuationToken" not in str(r.url)
            else ok({"value": [{"name": "Empty"}]})
        ),
    )
    w.on("GET", "/acme/Proj%20X/_apis/git/repositories", ok({"value": [ROW]}))
    empty = {
        **ROW,
        "id": "r2",
        "name": "none",
        "defaultBranch": None,
        "project": {"name": "Empty", "visibility": "public"},
    }
    w.on("GET", "/acme/Empty/_apis/git/repositories", ok({"value": [empty]}))
    w.on(
        "GET",
        f"{R}/refs",
        ok(
            {
                "value": [
                    {"name": "refs/heads/main-old", "objectId": "x"},
                    {"name": "refs/heads/main", "objectId": "sha1"},
                ]
            }
        ),
    )
    repos = await az(w).repos()
    assert [(r.id, r.full_name, r.default_branch, r.head, r.public) for r in repos] == [
        ("r1", "acme/Proj X/app", "main", "sha1", False),
        ("r2", "acme/Empty/none", "", "", True),
    ]
    assert all(r.url.query.decode().count("api-version=7.1") == 1 for r in w.seen)
    assert w.seen[0].headers["authorization"].startswith("Basic ")


async def test_tree_and_read():
    w = Web()
    w.on(
        "GET",
        f"{R}/items",
        lambda r: (
            ok(
                {
                    "value": [
                        {"path": "/", "isFolder": True},
                        {"path": "/azure-pipelines.yml", "isFolder": False},
                    ]
                }
            )
            if "recursionLevel" in str(r.url)
            else httpx.Response(200, content=b"trigger: none\n")
            if "gone" not in str(r.url)
            else httpx.Response(404)
        ),
    )
    p = az(w)
    assert await p.tree(REPO) == ["azure-pipelines.yml"]
    assert await p.read(REPO, "azure-pipelines.yml") == "trigger: none\n"
    assert await p.read(REPO, "gone") is None
    assert "versionDescriptor.version=sha1" in str(w.seen[-1].url)
    assert "scopePath=%2F" in str(w.seen[0].url)


async def test_can_write():
    w = Web()
    w.on("GET", R, ok({"project": {"id": "p1"}}))
    w.on(
        "GET",
        "/acme/_apis/permissions/2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87/16404",
        ok({"value": [True]}),
    )
    assert await az(w).can_write(REPO) is True
    w.on(
        "GET",
        "/acme/_apis/permissions/2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87/16404",
        ok({"value": [False]}),
    )
    assert await az(w).can_write(REPO) is False


def fix_routes(w):
    w.on("GET", f"{R}/refs", ok({"value": [{"name": "refs/heads/main", "objectId": "sha1"}]}))
    w.on("POST", f"{R}/refs", ok({"value": [{"success": True}]}))
    w.on("GET", f"{R}/items", lambda r: httpx.Response(404) if "new.yml" in str(r.url) else ok({}))
    w.on("POST", f"{R}/pushes", ok({}))
    w.on("POST", f"{R}/pullrequests", ok({"pullRequestId": 9}))


async def test_open_fix():
    w = Web()
    fix_routes(w)
    pr = await az(w).open_fix(
        REPO, "br", "Security fix: t", "body", {"Dockerfile": "FROM a\n", "new.yml": "x"}
    )
    assert (pr.number, pr.url) == ("9", f"{ROW['webUrl']}/pullrequest/9")
    assert w.bodies("POST", f"{R}/refs")[0] == [
        {"name": "refs/heads/br", "oldObjectId": "0" * 40, "newObjectId": "sha1"}
    ]
    push = w.bodies("POST", f"{R}/pushes")[0]
    assert push["refUpdates"] == [{"name": "refs/heads/br", "oldObjectId": "sha1"}]
    assert [(c["changeType"], c["item"]["path"]) for c in push["commits"][0]["changes"]] == [
        ("edit", "/Dockerfile"),
        ("add", "/new.yml"),
    ]
    assert w.bodies("POST", f"{R}/pullrequests")[0]["targetRefName"] == "refs/heads/main"


async def test_conflict_when_the_default_branch_moved():
    w = Web()
    fix_routes(w)
    w.on("GET", f"{R}/refs", ok({"value": [{"name": "refs/heads/main", "objectId": "other"}]}))
    with pytest.raises(PlatformError) as e:
        await az(w).open_fix(REPO, "br", "t", "b", {"Dockerfile": "x"})
    assert e.value.code == "conflict"


async def test_a_disabled_repo_is_listed_without_a_head_call():
    w = Web()
    w.on("GET", "/acme/_apis/projects", ok({"value": [{"name": "Proj X"}]}))
    w.on(
        "GET", "/acme/Proj%20X/_apis/git/repositories", ok({"value": [{**ROW, "isDisabled": True}]})
    )
    [r] = await az(w).repos()
    assert (r.archived, r.head) == (True, "")


async def test_open_fix_conflict_when_branch_exists():
    w = Web()
    fix_routes(w)
    w.on(
        "POST", f"{R}/refs", ok({"value": [{"success": False, "updateStatus": "staleOldObjectId"}]})
    )
    with pytest.raises(PlatformError) as e:
        await az(w).open_fix(REPO, "br", "t", "b", {"Dockerfile": "x"})
    assert e.value.code == "conflict"
    assert not w.bodies("POST", f"{R}/pushes")


async def test_failed_pr_removes_the_branch():
    w = Web()
    fix_routes(w)
    w.on("POST", f"{R}/pullrequests", httpx.Response(403))
    w.on(
        "GET",
        f"{R}/refs",
        ok({"value": [{"name": "refs/heads/main", "objectId": "sha1"}]}),
        ok({"value": [{"name": "refs/heads/br", "objectId": "c9"}]}),
    )
    w.on("POST", f"{R}/refs", ok({"value": [{"success": True}]}))
    with pytest.raises(PlatformError):
        await az(w).open_fix(REPO, "br", "t", "b", {"Dockerfile": "x"})
    assert w.bodies("POST", f"{R}/refs")[-1] == [
        {"name": "refs/heads/br", "oldObjectId": "c9", "newObjectId": "0" * 40}
    ]


@pytest.mark.parametrize(
    "raw,state", [("active", "open"), ("completed", "merged"), ("abandoned", "closed")]
)
async def test_fix_state(raw, state):
    w = Web()
    w.on("GET", f"{R}/pullrequests/9", ok({"status": raw}))
    assert await az(w).fix_state(REPO, "9") == state


@pytest.mark.parametrize(
    "resp,code,wait",
    [
        (httpx.Response(203, text="<html>sign in</html>"), "auth", None),
        (httpx.Response(302, headers={"Location": "https://login.example/"}), "auth", None),
        (httpx.Response(401), "auth", None),
        (httpx.Response(404), "not_found", None),
        (httpx.Response(429, headers={"Retry-After": "11"}), "rate_limited", 11.0),
    ],
)
async def test_errors(resp, code, wait):
    w = Web()
    w.on("GET", R, resp)
    with pytest.raises(PlatformError) as e:
        await az(w).can_write(REPO)
    assert (e.value.code, e.value.retry_after) == (code, wait)
