"""A save names the stamp it started from; a save from an older stamp changes nothing (X149).
No OpenTofu: only the definitions are saved, never planned."""

import asyncio
import uuid

import pytest
from sqlalchemy import select

from omnikrux.infra.models import Environment, Plan
from tests.infra.test_api_v1 import token
from tests.infra.test_environments import AZURE, StandIn, new_env, vm

PUT = "/api/infra/environments/{}/definitions"
CHANGED = "Someone else saved this environment since you opened it. Your last change is not saved."


@pytest.fixture
async def made(infra):
    infra.hub.lend["az1"] = AZURE
    await infra.synced()
    infra.app.state.codegen = StandIn()
    return infra.client, await new_env(infra.client)


async def save(client, env_id, blocks, version="skip"):
    body = {"definitions": blocks}
    if version != "skip":
        body["version"] = version
    return await client.put(PUT.format(env_id), json=body)


async def test_second_saver_from_one_stamp_is_refused(made):
    client, env = made
    start = env["version"]
    first = await save(client, env["id"], [vm("one", size="s")], start)
    assert first.status_code == 200 and first.json()["version"] != start
    second = await save(client, env["id"], [vm("two", size="s")], start)
    assert second.status_code == 409
    assert second.json()["detail"] == {"code": "changed", "message": CHANGED}
    stored = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert [d["key"] for d in stored["definitions"]] == ["one"]
    assert stored["version"] == first.json()["version"]  # the page reads the same stamp


async def test_each_answer_carries_the_next_stamp(made):
    client, env = made
    stamp = env["version"]
    for size in ("a", "b", "c"):  # quick edits in a row never conflict with themselves
        answer = await save(client, env["id"], [vm("web", size=size)], stamp)
        assert answer.status_code == 200, answer.text
        stamp = answer.json()["version"]
    assert (await client.get(f"/api/infra/environments/{env['id']}")).json()["version"] == stamp


async def test_refused_save_keeps_a_ready_plan(made, infra):
    client, env = made
    first = await save(client, env["id"], [vm("one", size="s")], env["version"])
    async with infra.app.state.sessionmaker() as session:
        session.add(Plan(id=uuid.uuid4().hex, environment_id=env["id"], status="ready",
                         definitions=[], created_at=infra.app.state.clock()))  # fmt: skip
        await session.commit()
    refused = await save(client, env["id"], [vm("two", size="s")], env["version"])
    assert refused.status_code == 409
    async with infra.app.state.sessionmaker() as session:
        assert await session.scalar(select(Plan.status)) == "ready"
    assert first.status_code == 200


async def test_same_list_with_an_old_stamp_is_fine(made):
    client, env = made
    first = await save(client, env["id"], [vm("one", size="s")], env["version"])
    again = await save(client, env["id"], [vm("one", size="s")], env["version"])
    assert again.status_code == 200 and again.json()["version"] == first.json()["version"]


async def test_two_saves_at_once_one_wins(made):
    client, env = made
    answers = await asyncio.gather(
        save(client, env["id"], [vm("one", size="s")], env["version"]),
        save(client, env["id"], [vm("two", size="s")], env["version"]),
    )
    assert sorted(a.status_code for a in answers) == [200, 409]


async def test_no_stamp_saves_as_before(made):
    client, env = made
    await save(client, env["id"], [vm("one", size="s")])
    answer = await save(client, env["id"], [vm("two", size="s")], None)
    assert answer.status_code == 200
    v1 = await client.put(
        f"/api/infra/v1/environments/{env['id']}/definitions",
        json={"definitions": [vm("three", size="s")]},
        headers=token(("operator", None)),
    )
    assert v1.status_code == 200 and v1.json()["version"], v1.text
    read = await client.get(
        f"/api/infra/v1/environments/{env['id']}", headers=token(("operator", None))
    )
    assert read.json()["version"] == v1.json()["version"], read.text


async def test_environment_stored_before_the_stamp_saves_without_conflict(made, infra):
    client, env = made
    async with infra.app.state.sessionmaker() as session:
        row = await session.get(Environment, env["id"])
        row.definitions = [{k: v for k, v in vm("old", size="s").items()}]  # no adopted_from
        await session.commit()
    stored = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    answer = await save(client, env["id"], [vm("old", size="b")], stored["version"])
    assert answer.status_code == 200, answer.text
