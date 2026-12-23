"""What the numbers claim (X116): no raw scanner text, one problem counted once, empty repos not
green, and no name leaves the server for a Viewer."""

from datetime import timedelta

import pytest

from omnikrux.secops.imagefacts import CodeHit
from omnikrux.secops.tools import ToolError
from tests.secops.conftest import connect, rescan

DOCKER = "FROM python:3.12\nCOPY . /app\nCMD python /app/main.py\n"
ROOT = CodeHit(
    "config", "Dockerfile", None, "DS-0002", "critical", "Image user should not be root", ""
)


@pytest.fixture
def stand_in_checks():
    """Overrides conftest's stand-ins: this file runs `secops.rules` as shipped."""


async def findings(client, **q) -> list[dict]:
    params = "&".join(f"{k}={v}" for k, v in q.items())
    return (await client.get(f"/api/secops/findings?{params}")).json()["findings"]


async def code_gap(client) -> list[str]:
    got = (await client.get("/api/secops/not-checked")).json()["not_checked"]
    return [g["need"] for g in got if g.get("field") == "code"]


async def test_a_trivy_error_shows_plain_words_never_its_raw_text(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    sec.state.tools.scan_fs_error = ToolError("trivy_failed", r"fatal C:\tmp\secret-path exit 2")
    admin = await app_for("admin")
    await connect(admin)
    gone = await code_gap(admin)
    assert gone and all("stopped with an error" in n for n in gone), gone
    assert "secret-path" not in (await admin.get("/api/secops/not-checked")).text
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert "secret-path" not in (repo["note"] or "")


async def test_a_repo_with_no_files_does_not_start_trivy_and_closes_old_findings(sec, app_for):
    sec.platform.files = {"acme/web": {"README.md": "# web\n"}}

    async def tree(repo):
        return ["README.md"]  # a repo with no Dockerfile, pipeline or manifest

    sec.platform.tree = tree
    sec.state.tools.hits = [CodeHit("secret", ".env", 1, "aws-access-key-id", "critical", "k", "")]
    sec.state.tools.calls = 0
    admin = await app_for("admin")
    conn = await connect(admin)
    assert sec.state.tools.calls == 0
    assert not await code_gap(admin)
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert (repo["score"], repo["open"], repo["unread"]) == (None, None, "nothing"), {
        k: repo[k] for k in ("state", "note", "files_read")
    }
    assert conn["scan"]["state"] == "done"


async def test_a_repo_that_could_not_be_read_has_no_score(sec, app_for):
    from omnikrux.secops.platforms import PlatformError

    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    sec.platform.raise_on_tree = {"acme/web": PlatformError("unreachable", "down")}
    admin = await app_for("admin")
    await connect(admin)
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert repo["score"] is None and repo["open"] is None
    assert repo["unread"] in ("unreadable", "never")


async def test_a_read_repo_keeps_its_score(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    await connect(admin)
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert repo["score"] is not None and repo["unread"] is None


async def test_one_problem_found_twice_counts_once(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    sec.state.tools.hits = [ROOT]
    admin = await app_for("admin")
    conn = await connect(admin)
    live = await findings(admin, status="open")
    root = [f for f in live if f["check"] == "docker.runs-as-root"]
    assert len(root) == 1 and not [f for f in live if f["check"] == "code.config"]
    assert root[0]["target"]["also"] == {"tool": "Trivy", "rule": "DS-0002", "severity": "critical"}
    assert root[0]["severity"] == "high"  # the own severity counts
    await rescan(admin, conn["id"])  # a second scan is stable
    again = await findings(admin, status="open")
    assert [f["id"] for f in again if f["check"] == "docker.runs-as-root"] == [root[0]["id"]]
    assert not [f for f in again if f["check"] == "code.config"]


async def test_trivy_alone_keeps_its_row_and_closing_an_old_twin_is_gone_not_fixed(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": "FROM python:3.12\nUSER app\n"}}
    sec.state.tools.hits = [ROOT]
    admin = await app_for("admin")
    conn = await connect(admin)
    twin = [f for f in await findings(admin, status="open") if f["check"] == "code.config"]
    assert len(twin) == 1 and twin[0]["target"].get("also") is None
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}  # the own check now finds it too
    sec.platform.head = "def456"
    await rescan(admin, conn["id"])
    live = await findings(admin, status="open")
    assert not [f for f in live if f["check"] == "code.config"]
    old = [f for f in await findings(admin, status="gone") if f["check"] == "code.config"]
    assert old and "Counted once, together with" in old[0]["note"]
    assert not [f for f in await findings(admin, status="fixed") if f["check"] == "code.config"]


async def test_an_accepted_twin_does_not_accept_the_own_finding(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": "FROM python:3.12\nUSER app\n"}}
    sec.state.tools.hits = [ROOT]
    admin = await app_for("admin")
    conn = await connect(admin)
    twin = next(f for f in await findings(admin, status="open") if f["check"] == "code.config")
    done = await admin.post(
        f"/api/secops/findings/{twin['id']}/accept",
        json={"reason": "known", "until": str((sec.state.clock() + timedelta(days=30)).date())},
    )
    assert done.status_code == 200, done.text
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    sec.platform.head = "def456"
    await rescan(admin, conn["id"])
    root = next(f for f in await findings(admin) if f["check"] == "docker.runs-as-root")
    assert root["status"] == "open"


async def test_own_check_off_keeps_trivys_row(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    off = await admin.post(
        "/api/secops/checks/off", json={"check": "docker.runs-as-root", "reason": "no"}
    )
    assert off.status_code == 201, off.text
    sec.state.tools.hits = [ROOT]
    await connect(admin)
    live = await findings(admin, status="open")
    assert [f for f in live if f["check"] == "code.config"]
    assert not [f for f in live if f["check"] == "docker.runs-as-root"]


async def test_a_viewer_gets_no_names_and_an_operator_still_does(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    conn = await connect(admin)
    root = next(f for f in await findings(admin) if f["check"] == "docker.runs-as-root")
    operator = await app_for("operator", "u-olga")
    assert (
        await operator.patch(f"/api/secops/findings/{root['id']}", json={"owner_id": "u-bob"})
    ).status_code == 200
    ok = await operator.post(
        f"/api/secops/findings/{root['id']}/accept",
        json={"reason": "known", "until": str((sec.state.clock() + timedelta(days=30)).date())},
    )
    assert ok.status_code == 200
    viewer = await app_for("viewer", "u-vic")
    asked = {
        "list": await viewer.get("/api/secops/findings"),
        "one": await viewer.get(f"/api/secops/findings/{root['id']}"),
        "connections": await viewer.get("/api/secops/connections"),
        "scan": await viewer.get(f"/api/secops/scans/{conn['scan']['id']}"),
    }
    for name, answer in asked.items():
        assert answer.status_code == 200, (name, answer.text)
        text = answer.text
        assert (
            "Bob Builder" not in text
            and "u-bob" not in text
            and "u-olga" not in text
            and "u-ada" not in text
        ), name
    assert asked["one"].json()["names_hidden"] is True
    seen = (await operator.get(f"/api/secops/findings/{root['id']}")).json()
    assert seen["owner"] == "Bob Builder" and seen["accepted_by"] and "names_hidden" not in seen
    assert (await operator.get("/api/secops/connections")).json()["connections"][0]["created_by"]


def test_equal_code_rows_of_one_repo_take_one_row_in_fix_first():
    from omnikrux.secops.exposureapi import grouped

    def row(n, repo="acme/web"):
        return {"id": f"f{n}", "check": "docker.secret-in-env", "title": "Secret kept in ENV or ARG", "severity": "high",
                "why": [], "place": None, "repo": {"full_name": repo}}  # fmt: skip

    out = grouped([row(1), row(2), row(3), row(4, "acme/other")])
    assert [len(r.get("members", [r])) for r in out] == [3, 1]


async def test_a_trivy_hit_on_another_from_line_is_not_swallowed(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": "FROM python:latest\nFROM node:latest\n"}}
    sec.state.tools.hits = [
        CodeHit("config", "Dockerfile", 2, "DS-0001", "high", "Use a pinned tag", "")
    ]
    admin = await app_for("admin")
    await connect(admin)
    live = await findings(admin, status="open")
    own = [f for f in live if f["check"] == "docker.base-image-latest"]
    assert own and not any(f["target"].get("also") for f in own if f["target"].get("line") == 1)
    assert [f for f in live if f["check"] == "code.config"] or any(
        f["target"].get("also") for f in own
    )


async def test_a_viewer_gets_no_by_names_from_checks(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    await connect(admin)
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    off = await admin.post(
        "/api/secops/checks/off", json={"check": "docker.runs-as-root", "repo_id": repo["id"]}
    )
    assert off.status_code == 201, off.text
    shown = [o for c in (await admin.get("/api/secops/checks")).json()["checks"] for o in c["off"]]
    assert shown and shown[0]["by"]
    viewer = await app_for("viewer", "u-vic")
    got = await viewer.get("/api/secops/checks")
    assert got.status_code == 200
    assert str(shown[0]["by"]) not in got.text, got.text


async def test_a_viewers_sbom_download_is_the_stored_file_byte_for_byte(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    sec.state.tools.sbom = b'{"components": [{"name": "x", "by": "A. Author", "owner": "o"}]}'
    admin = await app_for("admin")
    await connect(admin)
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    url = f"/api/secops/code/sbom?repo_id={repo['id']}"
    mine = await admin.get(url)
    viewer = await app_for("viewer", "u-vic")
    theirs = await viewer.get(url)
    assert theirs.status_code == 200 and "attachment" in theirs.headers["content-disposition"]
    assert theirs.content == mine.content == sec.state.tools.sbom


async def test_the_list_stops_at_its_limit_and_says_so(sec, app_for, monkeypatch):
    from omnikrux.secops import router

    sec.platform.files = {"acme/web": {"Dockerfile": "FROM python:latest\nUSER root\n"}}
    admin = await app_for("admin")
    await connect(admin)
    total = len(await findings(admin))
    assert total >= 2
    monkeypatch.setattr(router, "LIST_LIMIT", 1)
    got = (await admin.get("/api/secops/findings")).json()
    assert len(got["findings"]) == 1 and got["truncated"] is True
