"""The scanner and fix PRs with the real checks, not the stand-ins."""

import pytest

from tests.secops.conftest import connect

DOCKER = "FROM python:3.12\nCOPY . /app\nEXPOSE 22 8080\nCMD python /app/main.py\n"


@pytest.fixture
def stand_in_checks():
    """Overrides conftest's stand-ins: this file runs `secops.rules` as shipped."""


async def test_real_checks_find_and_fix(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER, "README.md": "# web\n"}}
    admin = await app_for("admin")
    conn = await connect(admin)
    assert conn["scan"]["state"] == "done", conn["scan"]
    found = {f["check"]: f for f in (await admin.get("/api/secops/findings")).json()["findings"]}
    assert {"docker.ssh-exposed", "docker.copy-all-no-dockerignore", "docker.runs-as-root"} <= set(
        found
    )

    ssh = await admin.post(f"/api/secops/findings/{found['docker.ssh-exposed']['id']}/fixes")
    assert ssh.status_code == 201, ssh.text
    assert "-EXPOSE 22 8080\n+EXPOSE 8080\n" in ssh.json()["diff"]

    ignore = found["docker.copy-all-no-dockerignore"]["id"]
    plan = (await admin.post(f"/api/secops/findings/{ignore}/fixes")).json()
    assert plan["diff"].startswith("--- /dev/null\n+++ b/.dockerignore\n")
    applied = await admin.post(f"/api/secops/fixes/{plan['id']}/apply")
    assert applied.status_code == 200, applied.text
    assert set(sec.platform.opened[0]["files"]) == {".dockerignore"}
