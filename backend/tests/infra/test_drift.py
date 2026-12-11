"""The automatic drift check and the history of plans, applies and checks, with real OpenTofu
runs of `terraform_data` (see test_environments). Drift is made by changing the saved state
behind OmniKrux's back, the way a cloud change looks to a plan."""

# ruff: noqa: F811 (imported fixtures)

import asyncio
import json
from datetime import timedelta

from sqlalchemy import func, select

from omnikrux.infra import drift, history
from omnikrux.infra.models import Environment, History, Secret
from tests.infra.test_environments import (  # noqa: F401  (build is a fixture)
    applied,
    build,
    define,
    ended,
    new_env,
    planned,
    pytestmark,
    vm,
)


async def made(client, size="s") -> dict:
    env = await new_env(client)
    await define(client, env["id"], [vm("web", size=size)])
    await applied(client, await planned(client, env["id"]))
    return env


async def tamper(state, env_id: str, size: str = "m") -> None:
    async with state.sessionmaker() as session:
        env = await session.get(Environment, env_id)
        doc = json.loads(state.box.decrypt(env.state))
        doc["resources"][0]["instances"][0]["attributes"]["input"]["value"]["size"] = size
        env.state = state.box.encrypt(json.dumps(doc).encode())
        await session.commit()


async def history_of(client, env_id: str) -> list[dict]:
    answer = await client.get(f"/api/infra/environments/{env_id}/history")
    assert answer.status_code == 200, answer.text
    return answer.json()["items"]


async def test_history_lists_plans_applies_and_a_cancelled_wait(build):
    client = build.client
    env = await made(client)
    rows = await history_of(client, env["id"])
    assert [(r["kind"], r["result"], r["actor"]) for r in rows] == [
        ("apply", "done", "tester"),
        ("plan", "done", "tester"),
    ]
    assert (rows[1]["added"], rows[1]["changed"], rows[1]["removed"]) == (1, 0, 0)
    opened = (await client.get(f"/api/infra/history/{rows[0]['id']}")).json()
    assert any("Apply complete" in line for line in opened["output"])
    assert opened["changes"][0]["action"] == "create"

    await define(client, env["id"], [])
    plan = await planned(client, env["id"])
    waiting = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert waiting.json()["status"] == "waiting"
    assert (await client.post(f"/api/infra/plans/{plan['id']}/cancel")).status_code == 200
    rows = await history_of(client, env["id"])
    assert [(r["kind"], r["result"], r["removed"]) for r in rows[:2]] == [
        ("apply", "cancelled", 1),
        ("plan", "done", 1),
    ]
    missing = await client.get("/api/infra/history/nope")
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "not_found"


async def test_history_hides_secrets_and_keeps_the_newest_hundred(build):
    state = build.app.state
    env = await new_env(build.client)
    start = state.clock()
    async with state.sessionmaker() as session:
        session.add(Secret(id="s1", environment_id=env["id"], variable="db__password",
                           value=state.box.encrypt(b"hunter2-secret"), created_at=start))  # fmt: skip
        for minute in range(103):
            state.clock = lambda m=minute: start + timedelta(minutes=m)
            row = await history.record(
                state, session, environment_id=env["id"], kind="plan", actor="local",
                started=start, result="failed", changes=[], output=["said hunter2-secret"],
                message="refused hunter2-secret",
            )  # fmt: skip
        await session.commit()
        assert row.output == ["said (secret)"] and row.message == "refused (secret)"
        count = await session.scalar(select(func.count()).select_from(History))
        oldest = await session.scalar(select(func.min(History.finished_at)))
    assert count == history.KEEP
    assert oldest.replace(tzinfo=None) == (start + timedelta(minutes=3)).replace(tzinfo=None)

    removed = await build.client.delete(f"/api/infra/environments/{env['id']}")
    assert removed.status_code == 204, removed.text
    async with state.sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(History)) == 0


async def test_drift_is_found_noticed_once_and_cleared_by_an_apply(build):
    client, state, hub = build.client, build.app.state, build.hub
    env = await made(client)
    await drift.check_soon(state, env["id"])
    got = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert got["drift"]["status"] == "in_sync" and got["status"] == "in_sync"
    assert hub.notices == []

    await tamper(state, env["id"])
    for _ in range(2):  # still drifted at the next check: no second notice
        await drift.check_soon(state, env["id"])
    got = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert got["status"] == "drift"
    assert got["drift"]["status"] == "drifted" and got["drift"]["noticed"] is True
    assert sum(got["drift"]["counts"].values()) > 0 and got["drift"]["found_at"]
    assert len(hub.notices) == 1
    notice = hub.notices[0]
    assert notice["app"] == "infra" and notice["link"] == f"/#/infra/build/{env['id']}"
    assert "drifted" in notice["title"] and notice["level"] == "warning"
    rows = await history_of(client, env["id"])
    assert rows[0]["kind"] == "drift" and rows[0]["actor"] == "Automatic"
    assert rows[0]["id"] == got["drift"]["history_id"]
    opened = (await client.get(f"/api/infra/history/{rows[0]['id']}")).json()
    assert opened["changes"] and opened["output"]

    await applied(client, await planned(client, env["id"]))  # puts it back
    got = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert got["drift"] is None and got["status"] == "in_sync"
    await drift.check_soon(state, env["id"])
    await tamper(state, env["id"])
    await drift.check_soon(state, env["id"])
    assert len(hub.notices) == 2, "back in sync in between: a new drift is a new notice"


async def test_a_plan_with_nothing_to_change_settles_drift_and_episodes_notify_once(build):
    client, state, hub = build.client, build.app.state, build.hub
    env = await made(client)
    await tamper(state, env["id"])
    for _ in range(3):
        await drift.check_soon(state, env["id"])
    assert len(hub.notices) == 1, "the first drifted check tells, the next ones do not"
    await define(client, env["id"], [vm("web", size="m")])  # an edit, planned: not the checked code
    await planned(client, env["id"])
    got = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert got["drift"]["status"] == "drifted", "a plan of edited code leaves the drift alone"
    await define(client, env["id"], [vm("web", size="s")])
    await tamper(state, env["id"], "s")  # the cloud is back as the code says
    plan = await planned(client, env["id"])
    assert plan["changes"] == [] or all(c["action"] == "none" for c in plan["changes"])
    got = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert got["drift"]["status"] == "in_sync" and got["status"] == "in_sync"
    await tamper(state, env["id"])
    await drift.check_soon(state, env["id"])
    assert len(hub.notices) == 2


async def test_a_cloud_that_cannot_be_read_is_not_drift_until_three_in_a_row(build):
    client, state, hub = build.client, build.app.state, build.hub
    env = await made(client)
    hub.refused.add("az1")
    for count in range(1, 5):
        state.hub_cloud.drop("az1")
        await drift.check_soon(state, env["id"])
        got = (await client.get(f"/api/infra/environments/{env['id']}")).json()
        assert got["status"] == "in_sync" and got["drift"]["status"] == "failed"
        assert got["drift"]["failures"] == count and got["drift"]["message"]
        assert len(hub.notices) == (1 if count >= 3 else 0)
    assert "3 times in a row: " in hub.notices[0]["title"]  # and why
    rows = await history_of(client, env["id"])
    assert rows[0]["result"] == "failed" and rows[0]["message"]

    hub.refused.clear()
    state.hub_cloud.drop("az1")
    await drift.check_soon(state, env["id"])
    got = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert got["drift"]["status"] == "in_sync" and got["drift"]["failures"] == 0


async def test_a_round_that_cannot_read_the_cloud_tells_once_for_all_its_environments(build):
    client, state, hub = build.client, build.app.state, build.hub
    first = await made(client)
    env = await new_env(client, "prod")
    await define(client, env["id"], [vm("api")])
    await applied(client, await planned(client, env["id"]))
    hub.refused.add("az1")
    for _ in range(3):
        state.hub_cloud.drop("az1")
        state.drift_asked = "local"
        await drift.tick(state)
    assert len(hub.notices) == 1, hub.notices  # not one per environment
    title = hub.notices[0]["title"]
    assert title.startswith("2 environments could not be checked for drift: ") and len(title) > 50
    hub.notices.clear()
    await drift.tell_warned(
        state, [("a", "a/dev", "Can't reach Azure."), ("b", "b/dev", "Sign in.")]
    )
    assert hub.notices[0]["title"] == "2 environments could not be checked for drift."
    got = (await client.get(f"/api/infra/environments/{first['id']}")).json()
    assert got["drift"]["warned"] is True


async def test_a_run_wins_over_a_check(build):
    client, state = build.client, build.app.state
    env = await made(client)
    runs = state.runs
    runs.claim(env["id"])
    await drift.check_soon(state, env["id"])  # skipped: a run goes there
    runs.release(env["id"])
    assert [r["kind"] for r in await history_of(client, env["id"])] == ["apply", "plan"]

    checking = asyncio.create_task(drift.check_soon(state, env["id"]))
    while env["id"] not in runs.checks:
        await asyncio.sleep(0)
    plan = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert plan.status_code == 201, plan.text  # the check gives way
    await checking
    await ended(client, plan.json()["id"])
    kinds = [r["kind"] for r in await history_of(client, env["id"])]
    assert kinds == ["plan", "apply", "plan"], "a cancelled check leaves no line"


async def test_settings_say_when_and_a_round_checks_what_was_applied(build):
    client, state = build.client, build.app.state
    got = (await client.get("/api/infra/drift/settings")).json()
    assert got == {"hours": 6, "checked_at": None, "next_at": "2026-12-07T10:00:00+00:00",
                   "checking": False,
                   "watch": True, "watched_at": None, "watch_problems": []}  # fmt: skip
    bad = await client.put("/api/infra/drift/settings", json={"hours": 5})
    assert bad.status_code == 422
    off = (await client.put("/api/infra/drift/settings", json={"hours": 0})).json()
    assert off["hours"] == 0 and off["next_at"] is None

    env = await made(client)
    await new_env(client, "test")  # nothing applied: never checked
    await drift.tick(state)  # off and not asked: no round
    assert [r["kind"] for r in await history_of(client, env["id"])] == ["apply", "plan"]
    asked = await client.post("/api/infra/drift/check")
    assert asked.status_code == 202 and asked.json()["checking"] is True
    await drift.tick(state)
    first = (await history_of(client, env["id"]))[0]
    assert first["kind"] == "drift" and first["actor"] == "tester"  # who pressed Check now

    got = (await client.put("/api/infra/drift/settings", json={"hours": 12})).json()
    assert got["checked_at"] == "2026-12-07T10:00:00+00:00"
    assert got["next_at"] == "2026-12-07T22:00:00+00:00" and got["checking"] is False
    await drift.tick(state)  # not due yet
    assert len(await history_of(client, env["id"])) == 3


def test_a_bare_import_is_not_drift():
    listed = [
        {"action": "import", "fields": []},
        {"action": "import", "fields": [{"name": "tags"}]},
    ]
    assert history.counts(listed) == (0, 1, 0)
    row = History(id="h", result="done", added=0, changed=0, removed=0, changes=listed[:1])
    assert drift.advance(None, row, "now")[0]["status"] == "in_sync"
