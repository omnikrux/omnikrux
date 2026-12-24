"""Scans: findings found, kept, closed only when their file was read; partly checked repos;
rate limits wait and resume; accept; checks turned off; the critical notice."""

import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest

from omnikrux.secops import scanner
from omnikrux.secops.platforms import PlatformError
from tests.secops.conftest import connect, rescan, settled
from tests.secops.rules.test_yaml_bounds import merges
from tests.secops.test_clusters import APP

DOCKER = "FROM node:latest\nRUN npm ci\n"
WORKFLOW = "on: push\nenv:\n  PASSWORD=hunter2\n"


async def findings(client, query: str = "") -> list[dict]:
    return (await client.get(f"/api/secops/findings{query}")).json()["findings"]


async def test_scan_finds_scores_and_closes(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER, ".github/workflows/ci.yml": WORKFLOW,
                                       "README.md": "PASSWORD=not read"}}  # fmt: skip
    admin = await app_for("admin")
    conn = await connect(admin)
    assert conn["scan"]["state"] == "done" and conn["scan"]["new_findings"] == 2
    found = await findings(admin)
    assert [(f["check"], f["severity"], f["path"], f["line"]) for f in found] == [
        ("gha.secret", "critical", ".github/workflows/ci.yml", 3),
        ("docker.latest", "high", "Dockerfile", 1),
    ]
    assert found[0]["target"] == {"kind": "file"}
    today = sec.state.clock().date()
    assert found[0]["due"] == (today + timedelta(days=7)).isoformat()
    assert found[1]["due"] == (today + timedelta(days=30)).isoformat()
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert (repo["state"], repo["score"], repo["files_read"]) == ("checked", 65, 2)
    assert sec.hub.notices == [{"title": "Security: 1 new critical finding",
                                "link": "/#/secops", "level": "critical"}]  # fmt: skip

    # Fixed in one file, the other file deleted: fixed and gone, and nothing new to notify.
    sec.platform.files["acme/web"] = {"Dockerfile": "FROM node:22\n"}
    await rescan(admin, conn["id"])
    closed = {f["check"]: (f["status"], f["note"]) for f in await findings(admin, "?status=all")}
    assert closed == {"docker.latest": ("fixed", None),
                      "gha.secret": ("gone", "The file is no longer there.")}  # fmt: skip
    assert (await admin.get("/api/secops/repos")).json()["repos"][0]["score"] == 100
    assert len(sec.hub.notices) == 1

    # Found again: open once more, with a note.
    sec.platform.files["acme/web"] = {"Dockerfile": DOCKER}
    await rescan(admin, conn["id"])
    again = await findings(admin)
    assert [(f["check"], f["note"]) for f in again] == [
        ("docker.latest", "Found again after it was closed.")
    ]

    # The repo answers not_found: its findings are gone, and open again once it is back.
    sec.platform.raise_on_tree["acme/web"] = PlatformError("not_found")
    await rescan(admin, conn["id"])
    assert [(f["status"], f["note"]) for f in await findings(admin, "?status=all")] == [
        ("gone", "The file is no longer there."),
        ("gone", "The repo is no longer there."),
    ]
    await rescan(admin, conn["id"])
    assert [f["check"] for f in await findings(admin)] == ["docker.latest"]


async def test_files_not_read_are_not_checked(sec, app_for, monkeypatch):
    sec.platform.files = {"acme/web": {"a/Dockerfile": DOCKER, "b/Dockerfile": DOCKER}}
    admin = await app_for("admin")
    conn = await connect(admin)
    assert len(await findings(admin)) == 2
    monkeypatch.setattr(scanner, "MAX_FILES", 1)
    sec.platform.files["acme/web"] = {"a/Dockerfile": "FROM node:22\n", "b/Dockerfile": "x"}
    await rescan(admin, conn["id"])
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert repo["state"] == "partly" and "first 1 of 2" in repo["note"]
    left = {f["path"]: f["status"] for f in await findings(admin, "?status=all")}
    assert left == {"a/Dockerfile": "fixed", "b/Dockerfile": "open"}  # b was not read


async def test_a_line_left_out_closes_nothing_in_its_file(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    conn = await connect(admin)
    sec.platform.files["acme/web"] = {"Dockerfile": "FROM node:22\n# " + "a" * 3000 + "\n"}
    await rescan(admin, conn["id"])
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert repo["state"] == "partly" and "Dockerfile has 1 line" in repo["note"]
    assert [f["status"] for f in await findings(admin, "?status=all")] == ["open"]


@pytest.mark.parametrize("path", [".github/workflows/ci.yml", "argocd/app.yaml"])
async def test_a_yaml_file_that_grows_too_much_is_partly_checked(sec, app_for, path):
    sec.platform.files = {"acme/web": {path: WORKFLOW if path.startswith(".git") else APP}}
    admin = await app_for("admin")
    conn = await connect(admin)
    before = [f["status"] for f in await findings(admin, "?status=all")]
    assert before and set(before) == {"open"}
    sec.platform.files["acme/web"] = {path: merges(7)}
    await rescan(admin, conn["id"])
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert repo["state"] == "partly" and f"{path} repeats too much" in repo["note"]
    assert [f["status"] for f in await findings(admin, "?status=all")] == before


async def test_a_rate_limit_waits_and_resumes(sec, app_for):
    sec.platform.files = {"acme/a": {"Dockerfile": DOCKER}, "acme/b": {"Dockerfile": DOCKER}}
    sec.platform.raise_on_tree["acme/b"] = PlatformError("rate_limited", "slow down", 30)
    admin = await app_for("admin")
    conn = await connect(admin)
    scan = conn["scan"]
    assert scan["state"] == "waiting" and scan["repos_done"] == 1 and scan["resume_at"]
    assert sec.platform.trees == ["acme/a", "acme/b"]

    await scanner.tick(sec.state)  # too early: still waiting
    assert (await admin.get(f"/api/secops/scans/{scan['id']}")).json()["state"] == "waiting"
    real = sec.state.clock
    sec.state.clock = lambda: real() + timedelta(minutes=1)
    await scanner.tick(sec.state)
    while (await admin.get(f"/api/secops/scans/{scan['id']}")).json()["state"] == "waiting":
        await asyncio.sleep(0.02)  # the resumed scan starts in the background
    done = await settled(admin, scan["id"])
    assert done["state"] == "done" and done["repos_done"] == 2
    assert sec.platform.trees == ["acme/a", "acme/b", "acme/b"]  # acme/a was not read twice
    assert len(await findings(admin)) == 2


async def test_one_scan_at_a_time_and_archived_repos_drop_out(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    conn = await connect(admin)
    both = await asyncio.gather(*(admin.post("/api/secops/scans", json={}) for _ in range(2)))
    ids = {a.json()["scans"][0]["id"] for a in both}
    assert len(ids) == 1  # a double click is one scan
    await settled(admin, ids.pop())

    archived = sec.platform.repo
    sec.platform.repo = lambda name: replace(archived(name), archived=True)
    await rescan(admin, conn["id"])
    assert [f["status"] for f in await findings(admin, "?status=all")] == ["gone"]


async def test_accept_for_at_most_a_year(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    await connect(admin)
    operator = await app_for("operator")
    finding = (await findings(operator))[0]
    url = f"/api/secops/findings/{finding['id']}/accept"
    too_far = (sec.state.clock().date() + timedelta(days=366)).isoformat()
    assert (await operator.post(url, json={"reason": "ok", "until": too_far})).status_code == 422
    past = sec.state.clock().date().isoformat()
    assert (await operator.post(url, json={"reason": "ok", "until": past})).status_code == 422
    until = (sec.state.clock().date() + timedelta(days=30)).isoformat()
    sec.hub.audit_down = True
    refused = await operator.post(
        url, json={"reason": "Base image pinned upstream", "until": until}
    )
    assert refused.status_code == 503
    assert (await findings(operator))[0]["status"] == "open"  # no audit, no change
    sec.hub.audit_down = False
    accepted = await operator.post(url, json={"reason": "Base image pinned upstream",
                                              "until": until})  # fmt: skip
    assert accepted.status_code == 200 and accepted.json()["status"] == "accepted"
    record = sec.hub.audit[-1]
    assert record["action"] == "secops_accept" and record["details"]["until"] == until
    assert record["details"]["reason"] == "Base image pinned upstream"
    viewer = await app_for("viewer")
    assert (await viewer.post(url, json={"reason": "x", "until": until})).status_code == 403

    # A scan keeps it accepted; its end date passing brings it back.
    real = sec.state.clock
    sec.state.clock = lambda: real() + timedelta(days=31)
    await scanner.look_at_fixes(sec.state)
    back = (await findings(operator))[0]
    assert (back["status"], back["note"]) == ("open", "The acceptance ended.")


async def test_a_check_turned_off_and_on(sec, app_for):
    sec.platform.files = {"acme/a": {"Dockerfile": DOCKER}, "acme/b": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    conn = await connect(admin)
    repo_a = next(
        f["repo"]["id"] for f in await findings(admin) if f["repo"]["full_name"] == "acme/a"
    )
    off = await admin.post(
        "/api/secops/checks/off", json={"check": "docker.latest", "repo_id": repo_a}
    )
    assert off.status_code == 201
    assert (await admin.post("/api/secops/checks/off", json={"check": "docker.latest",
                                                             "repo_id": repo_a})).status_code == 409  # fmt: skip
    assert [f["repo"]["full_name"] for f in await findings(admin)] == ["acme/b"]
    await rescan(admin, conn["id"])
    assert [f["repo"]["full_name"] for f in await findings(admin)] == ["acme/b"]
    checks = (await admin.get("/api/secops/checks")).json()["checks"]
    assert next(c for c in checks if c["id"] == "docker.latest")["off"][0]["repo_id"] == repo_a
    assert (await admin.delete(f"/api/secops/checks/off/{off.json()['id']}")).status_code == 204
    await rescan(admin, conn["id"])
    assert len(await findings(admin)) == 2
    assert [a["action"] for a in sec.hub.audit][-2:] == ["secops_check_off", "secops_check_on"]


async def test_an_accepted_finding_survives_a_day_the_token_cannot_read_its_repo(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    conn = await connect(admin)
    finding = (await findings(admin))[0]
    until = (sec.state.clock().date() + timedelta(days=30)).isoformat()
    url = f"/api/secops/findings/{finding['id']}/accept"
    assert (await admin.post(url, json={"reason": "r", "until": until})).status_code == 200
    sec.platform.skipped = ["acme/web"]  # an expired single sign-on, for one day
    await rescan(admin, conn["id"])
    held = (await findings(admin, "?status=all"))[0]
    assert held["status"] == "accepted"  # left as it was, not closed as gone
    repo = (await admin.get("/api/secops/repos")).json()["repos"][0]
    assert repo["state"] == "error" and "may not read" in repo["note"]
    sec.platform.skipped = []
    await rescan(admin, conn["id"])
    assert (await findings(admin, "?status=all"))[0]["status"] == "accepted"
    # A repo that really vanished and returns also gets its acceptance back.
    sec.platform.raise_on_tree["acme/web"] = PlatformError("not_found")
    await rescan(admin, conn["id"])
    assert (await findings(admin, "?status=all"))[0]["status"] == "gone"
    await rescan(admin, conn["id"])
    assert (await findings(admin, "?status=all"))[0]["status"] == "accepted"


async def test_one_odd_repo_does_not_stop_the_scan_of_the_others(sec, app_for):
    sec.platform.files = {"acme/a": {"Dockerfile": DOCKER}, "acme/b": {"Dockerfile": DOCKER}}
    sec.platform.raise_always["acme/a"] = ValueError("day is out of range for month")
    admin = await app_for("admin")
    conn = await connect(admin)
    assert conn["scan"]["state"] == "done"
    by_name = {r["full_name"]: r for r in (await admin.get("/api/secops/repos")).json()["repos"]}
    assert by_name["acme/a"]["state"] == "error" and "unexpected error" in by_name["acme/a"]["note"]
    assert by_name["acme/b"]["state"] == "checked"
    assert [f["repo"]["full_name"] for f in await findings(admin)] == ["acme/b"]
