"""Fix PRs: the plan shows the exact diff and sends nothing; apply writes the audit record first,
then opens a branch and a PR; the hourly look closes the loop."""

import re
import time

from sqlalchemy import select

from omnikrux.secops import scanner
from omnikrux.secops.models import Scan
from omnikrux.secops.rules.base import mask
from tests.secops.conftest import connect, settled

DOCKER = "FROM node:latest\nRUN npm ci\n"


async def planned(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    await connect(admin)
    operator = await app_for("operator")
    finding = (await operator.get("/api/secops/findings")).json()["findings"][0]
    answer = await operator.post(f"/api/secops/findings/{finding['id']}/fixes")
    assert answer.status_code == 201, answer.text
    return operator, finding, answer.json()


async def test_plan_then_apply(sec, app_for):
    operator, finding, fix = await planned(sec, app_for)
    assert fix["status"] == "planned" and fix["can_write"] is True
    assert fix["diff"] == (
        "--- a/Dockerfile\n+++ b/Dockerfile\n@@ -1,2 +1,2 @@\n"
        "-FROM node:latest\n+FROM node:22\n RUN npm ci\n"
    )
    assert re.fullmatch(r"omnikrux/fix-docker-latest-[0-9a-f]{6}", fix["branch"])
    assert sec.platform.opened == [] and sec.hub.events == ["audit:secops_connection_add"]

    applied = await operator.post(f"/api/secops/fixes/{fix['id']}/apply")
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "open" and applied.json()["url"].endswith("/pull/1")
    assert sec.hub.events[-2:] == ["audit:secops_fix_open", "platform:open_fix"]
    record = sec.hub.audit[-1]
    assert (record["kind"], record["name"]) == ("repo", "acme/web")
    assert (
        record["details"]["branch"] == fix["branch"]
        and sec.hub.finished[-1]["outcome"] == "succeeded"
    )
    pr = sec.platform.opened[0]
    assert pr["title"] == "Security fix: Image uses latest"
    assert "Dockerfile, line 1" in pr["body"] and pr["body"].endswith(
        "Opened from OmniKrux Security."
    )
    assert pr["files"] == {"Dockerfile": "FROM node:22\nRUN npm ci\n"}
    assert pr["repo"].head == "abc123"
    again = await operator.post(f"/api/secops/fixes/{fix['id']}/apply")
    assert again.status_code == 409  # a plan opens one PR
    assert (await operator.post(f"/api/secops/findings/{finding['id']}/fixes")).status_code == 409


async def test_no_audit_no_pr(sec, app_for):
    operator, _, fix = await planned(sec, app_for)
    sec.hub.audit_down = True
    refused = await operator.post(f"/api/secops/fixes/{fix['id']}/apply")
    assert refused.status_code == 503
    assert sec.platform.opened == []
    assert (await operator.get(f"/api/secops/fixes/{fix['id']}")).json()["status"] == "planned"


async def test_one_open_pr_per_finding_and_never_stuck_opening(sec, app_for):
    operator, finding, first = await planned(sec, app_for)
    second = (await operator.post(f"/api/secops/findings/{finding['id']}/fixes")).json()
    assert (await operator.post(f"/api/secops/fixes/{first['id']}/apply")).status_code == 200
    refused = await operator.post(f"/api/secops/fixes/{second['id']}/apply")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "fix_open"
    assert len(sec.platform.opened) == 1

    sec.platform.states["1"] = "closed"
    await scanner.look_at_fixes(sec.state)
    third = (await operator.post(f"/api/secops/findings/{finding['id']}/fixes")).json()

    async def broken(*_):
        raise RuntimeError("boom")

    sec.platform.open_fix = broken
    assert (await operator.post(f"/api/secops/fixes/{third['id']}/apply")).status_code == 500
    left = (await operator.get(f"/api/secops/fixes/{third['id']}")).json()
    assert left["status"] == "failed" and sec.hub.finished[-1]["outcome"] == "failed"


async def test_a_token_that_cannot_write(sec, app_for):
    sec.platform.writable = False
    operator, _, fix = await planned(sec, app_for)
    assert fix["can_write"] is False
    assert (await operator.post(f"/api/secops/fixes/{fix['id']}/apply")).status_code == 403
    viewer = await app_for("viewer")
    assert (await viewer.post(f"/api/secops/fixes/{fix['id']}/apply")).status_code == 403


async def test_a_file_changed_since_the_scan(sec, app_for):
    sec.platform.files = {"acme/web": {"Dockerfile": DOCKER}}
    admin = await app_for("admin")
    await connect(admin)
    finding = (await admin.get("/api/secops/findings")).json()["findings"][0]
    sec.platform.files["acme/web"]["Dockerfile"] = "FROM node:20\n"
    answer = await admin.post(f"/api/secops/findings/{finding['id']}/fixes")
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "scan_again"


async def test_merged_rechecks_and_closed_leaves_a_note(sec, app_for):
    operator, finding, fix = await planned(sec, app_for)
    await operator.post(f"/api/secops/fixes/{fix['id']}/apply")
    sec.platform.states["1"] = "closed"
    await scanner.look_at_fixes(sec.state)
    left = (await operator.get(f"/api/secops/findings/{finding['id']}")).json()
    assert (left["status"], left["note"]) == ("open", "The fix PR was closed without merging.")
    assert left["fix"]["status"] == "closed"

    missing = (await operator.post(f"/api/secops/findings/{finding['id']}/fixes")).json()
    await operator.post(f"/api/secops/fixes/{missing['id']}/apply")
    sec.platform.states["2"] = "not_found"
    await scanner.look_at_fixes(sec.state)
    left = (await operator.get(f"/api/secops/findings/{finding['id']}")).json()
    assert (left["status"], left["note"]) == ("open", "The fix PR was not found on the platform.")

    second = (await operator.post(f"/api/secops/findings/{finding['id']}/fixes")).json()
    await operator.post(f"/api/secops/fixes/{second['id']}/apply")
    sec.platform.files["acme/web"]["Dockerfile"] = "FROM node:22\nRUN npm ci\n"
    sec.platform.states["3"] = "merged"
    await scanner.look_at_fixes(sec.state)
    async with sec.state.sessionmaker() as session:
        again = (await session.scalars(select(Scan).where(Scan.repo_id.is_not(None)))).one()
    assert again.started_by == "Security, after a fix PR merged"  # the repo is checked again
    await settled(operator, again.id)
    closed = (await operator.get(f"/api/secops/findings/{finding['id']}")).json()
    assert closed["status"] == "fixed" and closed["fix"]["status"] == "merged"


def test_fix_diff_and_edits_mask_secrets_in_context_lines():
    from types import SimpleNamespace

    from omnikrux.secops.router import fix_out, masked_edits

    diff = "-FROM node:latest\n+FROM node:22\n password: hunter2hunter2\n"
    fix = SimpleNamespace(
        id="f", finding_id="g", status="planned", branch="b", title="t", diff=diff,
        can_write=True, number=None, url=None, error=None, created_at=None,
        created_by="x", opened_at=None, opened_by=None,
    )  # fmt: skip
    assert "hunter2" not in fix_out(fix)["diff"]
    [edit] = masked_edits([{"path": "ci.yml", "old": "password: hunter2hunter2\nx", "new": "y"}])
    assert "hunter2" not in edit["old"] and edit["new"] == "y"


def test_mask_hides_quoted_named_and_block_secrets():
    text = (
        '"password": "correct horse battery"\n'
        "- name: DB_PASSWORD\n  value: hunter22xyz\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc123\n-----END RSA PRIVATE KEY-----\n"
        "token: $ALREADY_A_VARIABLE\n"
    )
    shown = mask(text)
    for hidden in ("horse", "hunter22", "MIIEabc"):
        assert hidden not in shown, shown
    assert "$ALREADY_A_VARIABLE" in shown
    for text in (
        "password: abcd,secret9",
        "password: ab,secret9",
        'password: "secret9 and on',
        "private_key: -----BEGIN RSA PRIVATE KEY-----\nsecret9\n",
        "-----BEGIN RSA PRIVATE KEY-----\n-DEK-Info: AES-128-CBC\n-secret9",
        "name: DB_PASSWORD\r\n  value: secret9",
    ):
        assert "secret9" not in mask(text), mask(text)


def test_mask_hides_yaml_blocks_and_escaped_quotes():
    block = "password: |\n  hunter2abc\n  second9line\nnext: 1\n"
    diff = "+  api_key: >-\n+    hunter2abc\n+    second9line\n+  next: 1\n"
    for text in (block, diff, '"password": "a\\"bcdef"'):
        shown = mask(text)
        for hidden in ("hunter2", "second9", "bcdef"):
            assert hidden not in shown, shown
    assert "next: 1" in mask(block)
    for head in ("|\n\n", "|2-\n", "| # note\n"):
        assert "secretone" not in mask("password: " + head + "  secretone\n"), head
    assert "line2" not in mask("password: |\n  line1\n\n  line2secret\n")
    shown = mask('/p:SecretDir="C:\\keys\\" /p:ApiKey="realsecret1"')
    assert "realsecret1" not in shown, shown


def test_mask_stays_quick_on_one_long_line():
    # a scanned repository can hold such a line
    n = 200_000
    bad = ["a.", "password", "name: " + "password", "password" + " " * 20, "password: |\n "]
    bad += ['password: "\\']
    for piece in bad + ["name: "]:
        text = piece * (n // len(piece))
        start = time.monotonic()
        mask(text)
        assert time.monotonic() - start < 2, piece
    text = "password" + " " * n
    start = time.monotonic()
    mask(text)
    assert time.monotonic() - start < 2
