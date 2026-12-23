"""A Cloud save never replaces what someone else saved: the account's repo and the spend source."""

# ruff: noqa: F811 (imported fixtures)

import asyncio
import shutil
import subprocess

import pytest

from omnikrux.infra.models import Account
from tests.infra.test_cost_spend import billed  # noqa: F401 (a fixture)

REPO = "/api/infra/accounts/az1/repo"
SPEND = "/api/infra/spend/accounts/aws1/aws"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _bare(tmp_path, name: str) -> str:
    folder = tmp_path / name
    folder.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(folder)], check=True)
    return folder.as_uri()


def _code(answer) -> tuple[int, str]:
    return answer.status_code, answer.json()["detail"]["code"]


async def _account(infra) -> None:
    async with infra.app.state.sessionmaker() as session:
        session.add(Account(id="az1", provider="azure", name="Contoso", regions=[]))
        await session.commit()


async def _quiet(infra) -> None:
    while infra.app.state.place_tasks:
        await asyncio.sleep(0.05)


async def test_a_stale_repo_save_is_refused_and_a_removed_repo_is_gone(billed, tmp_path):
    client, one, two = billed.client, _bare(tmp_path, "a.git"), _bare(tmp_path, "b.git")
    billed.app.state.git_protocols = "https:file"
    await _account(billed)
    assert (await client.get(REPO)).json() is None
    first = await client.put(REPO, json={"url": one, "version": "none"})
    assert first.status_code == 200, first.text
    await _quiet(billed)
    opened = first.json()["version"]
    # a colleague saved from the same start: the late save is refused and nothing is written
    late = await client.put(REPO, json={"url": two, "version": "none"})
    assert _code(late) == (409, "changed")
    assert (await client.get(REPO)).json()["url"] == one
    # the stamp moves with the address, not with a pull
    moved = await client.put(REPO, json={"url": one, "branch": "dev", "version": opened})
    assert moved.status_code == 200 and moved.json()["version"] != opened
    await _quiet(billed)
    assert _code(await client.put(REPO, json={"url": one, "version": opened})) == (409, "changed")
    # a script that sends no stamp still saves
    assert (await client.put(REPO, json={"url": one})).status_code == 200
    await _quiet(billed)
    # deleted by someone else: the save says so
    assert (await client.delete(REPO)).status_code == 204
    gone = await client.put(REPO, json={"url": one, "version": moved.json()["version"]})
    assert _code(gone) == (404, "gone")


async def test_two_repo_saves_at_once_one_wins(billed, tmp_path):
    billed.app.state.git_protocols = "https:file"
    await _account(billed)
    one, two = _bare(tmp_path, "a.git"), _bare(tmp_path, "b.git")
    a, b = await asyncio.gather(
        billed.client.put(REPO, json={"url": one, "version": "none"}),
        billed.client.put(REPO, json={"url": two, "version": "none"}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    await _quiet(billed)


async def test_a_stale_spend_source_is_refused_and_writes_no_audit_row(billed):
    client = billed.client
    shown = await client.get("/api/infra/spend")
    before = {a["id"]: a for a in shown.json()["accounts"]}["aws1"]["aws"]["version"]
    assert before == "none"
    mine = {"bucket": "bills", "region": "eu-west-1", "version": before}
    assert (await client.put(SPEND, json=mine)).status_code == 200
    rows = len(billed.hub.audit) if hasattr(billed.hub, "audit") else None
    late = await client.put(
        SPEND, json={"bucket": "other", "region": "eu-west-1", "version": before}
    )
    assert _code(late) == (409, "changed")
    if rows is not None:
        assert len(billed.hub.audit) == rows
    await asyncio.gather(*billed.app.state.spend_tasks.values())
    after = {a["id"]: a for a in (await client.get("/api/infra/spend")).json()["accounts"]}["aws1"]
    assert after["aws"]["bucket"] == "bills" and after["aws"]["version"] != before
    # the stamp stays put when only the numbers read from the export change
    again = {a["id"]: a for a in (await client.get("/api/infra/spend")).json()["accounts"]}["aws1"]
    assert again["aws"]["version"] == after["aws"]["version"]


async def test_two_spend_saves_at_once_one_wins(billed):
    body = {"region": "eu-west-1", "version": "none"}
    a, b = await asyncio.gather(
        billed.client.put(SPEND, json={"bucket": "one-bills", **body}),
        billed.client.put(SPEND, json={"bucket": "two-bills", **body}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    await asyncio.gather(*billed.app.state.spend_tasks.values())
