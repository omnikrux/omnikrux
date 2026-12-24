"""X167: changes in any app. A third app's POST, PATCH and DELETE changes are prepared with the
routes the pack names, `then` never reaches the app, and the person's own agent reads what became
of each draft (`change_status`), never someone else's."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from omnikrux.assistant.models import Draft
from omnikrux.assistant.packs import checked
from tests.assistant.test_mcp import agent, rpc, switches  # noqa: F401  (agent: a fixture)

pytestmark = pytest.mark.asyncio


def change(kind, plan, apply, props, destructive=False):
    return {"kind": kind, "description": f"{kind}.", "destructive": destructive,
            "args_schema": {"type": "object", "properties": {p: {"type": "string"} for p in props},
                            "required": list(props), "additionalProperties": False},
            "plan": {"method": "POST", "path": plan}, "apply": apply}  # fmt: skip


THIRD = {
    "app": "calendar", "version": "1.0.0", "summary": "Tasks.", "instructions": "", "tools": [],
    "changes": [
        change("board_create", "/api/calendar/boards/plan",
               {"method": "POST", "path": "/api/calendar/boards"}, ["name"]),
        change("task_rename", "/api/calendar/tasks/{id}/plan",
               {"method": "PATCH", "path": "/api/calendar/tasks/{id}"}, ["id", "title"]),
        change("task_delete", "/api/calendar/tasks/{id}/delete/plan",
               {"method": "DELETE", "path": "/api/calendar/tasks/{id}"}, ["id"], True),
    ],
}  # fmt: skip


def plan(kind, name, **extra):
    return (200, {"kind": kind, "title": f"{kind} {name}", "target": {"kind": "task", "id": "t9",
                  "name": name}, "changes": [{"path": "title", "before": None, "after": name}],
                  "before": None, "after": {"title": name}, "base_version": None,
                  "affects": {"boards": 1}, **extra})  # fmt: skip


def serve(asst):
    a = asst.hub.answers
    a[("calendar", "GET", "/api/calendar/assistant/pack")] = (200, THIRD)
    a[("calendar", "POST", "/api/calendar/boards/plan")] = plan("board_create", "Ops")
    a[("calendar", "POST", "/api/calendar/tasks/t9/plan")] = plan("task_rename", "Renamed")
    a[("calendar", "POST", "/api/calendar/tasks/t9/delete/plan")] = plan(
        "task_delete", "Old", confirm_text="Old", warnings=["Its notes go too."]
    )


async def call(client, name, args):
    r = await rpc(client, "tools/call", {"name": name, "arguments": args})
    assert r.status_code == 200, r.text
    return r.json()["result"]


async def status(client, draft_id):
    found = await call(client, "change_status", {"id": draft_id})
    return found, found["content"][0]["text"]


async def test_an_apply_of_another_app_or_kubernetes_is_dropped():
    bad = {**THIRD, "changes": [
        change("x", "/api/calendar/x/plan", {"method": "PATCH", "path": "/api/monitoring/x"}, []),
        change("y", "/api/calendar/y/plan", {"method": "GET", "path": "/api/calendar/y"}, []),
        change("z", "/api/calendar/z/plan", {"method": "PUT", "path": "/api/calendar/{z}"}, []),
        change("w", "/api/calendar/w/plan", {"method": "PUT", "path": "/api/hub/people"}, []),
    ]}  # fmt: skip
    assert [c["apply"] for c in checked("calendar", bad)["changes"]] == [None] * 4
    assert [c["apply"] for c in checked("calendar", THIRD)["changes"]] == [
        c["apply"] for c in THIRD["changes"]]  # fmt: skip
    kube = {**THIRD, "app": "kubernetes"}
    assert all(c["apply"] is None for c in checked("kubernetes", kube)["changes"])
    with_then = {**THIRD, "changes": [change("v", "/api/calendar/v/plan", None, ["then"])]}
    assert checked("calendar", with_then)["changes"] == []


async def test_third_app_changes_prepare_apply_and_report_their_state(asst, agent, as_role):  # noqa: F811
    serve(asst)
    client, window, other = agent(), await as_role("operator"), await as_role("operator", "u-bob")
    init = await rpc(client, "initialize", {"clientInfo": {"name": "Desk Agent"}})
    assert "Prepare changes switch" in init.json()["result"]["instructions"]  # off by default
    await switches(asst, ["read:calendar", "changes"])
    init = await rpc(client, "initialize", {})
    assert "change_status" in init.json()["result"]["instructions"]
    listed = {t["name"]: t for t in (await rpc(client, "tools/list")).json()["result"]["tools"]}
    assert "change_status" in listed
    assert listed["calendar__prepare_board_create"]["inputSchema"]["properties"]["then"]

    made = await call(client, "calendar__prepare_board_create",
                      {"name": "Ops", "then": "Add the first task to Ops."})  # fmt: skip
    assert made["isError"] is False and "#/assistant" in made["content"][0]["text"]
    assert all("then" not in (c["body"] or {}) for c in asst.hub.relayed)  # never reaches the app
    await call(client, "calendar__prepare_task_rename", {"id": "t9", "title": "Renamed"})
    await call(client, "calendar__prepare_task_delete", {"id": "t9"})

    waiting = (await window.get("/api/assistant/proposals")).json()
    assert [d["kind"] for d in waiting] == ["board_create", "task_rename", "task_delete"]
    create, rename, drop = waiting
    assert create["route"] == {"plan": "/api/calendar/boards/plan", "method": "POST",
                               "path": "/api/calendar/boards"}  # fmt: skip
    assert create["then"] == "Add the first task to Ops." and rename["then"] is None
    assert rename["route"]["method"] == "PATCH" and drop["route"]["method"] == "DELETE"
    assert drop["destructive"] and drop["confirm"] == "Old" and drop["warnings"]
    assert create["affects"] == {"boards": 1}

    found, text = await status(client, create["id"])
    assert '"state": "waiting"' in text and found["isError"] is False
    r = await window.post(f"/api/assistant/proposals/{create['id']}/applied",
                          json={"id": "b1", "name": "Ops"})  # fmt: skip
    assert r.status_code == 204
    _, text = await status(client, create["id"])
    assert '"state": "applied"' in text and '"id": "b1"' in text and '"name": "Ops"' in text
    assert (await window.delete(f"/api/assistant/proposals/{rename['id']}")).status_code == 204
    _, text = await status(client, rename["id"])
    assert '"state": "dismissed"' in text
    # a dismissed draft stays dismissed, whatever comes after
    await window.post(f"/api/assistant/proposals/{rename['id']}/applied", json={})
    assert '"state": "dismissed"' in (await status(client, rename["id"]))[1]
    assert [d["id"] for d in (await window.get("/api/assistant/proposals")).json()] == [drop["id"]]

    async with asst.state.sessionmaker() as session:  # its 24 hours pass
        row = await session.get(Draft, drop["id"])
        row.expires_at -= timedelta(hours=25)
        await session.commit()
    assert '"state": "expired"' in (await status(client, drop["id"]))[1]
    assert (await window.get("/api/assistant/proposals")).json() == []

    # another person's draft is never shown, applied or dismissed
    bobs = agent(owner="u-bob", token_id="t-2")
    await rpc(bobs, "ping")
    await switches(asst, ["read:calendar", "changes"], token_id="t-2", person="u-bob")
    found, text = await status(bobs, create["id"])
    assert found["isError"] is True and "Ops" not in text
    assert (await other.post(f"/api/assistant/proposals/{drop['id']}/applied",
                             json={})).status_code == 404  # fmt: skip
    assert (await other.delete(f"/api/assistant/proposals/{drop['id']}")).status_code == 404


async def test_then_is_one_sentence_and_change_status_follows_the_switch(asst, agent):  # noqa: F811
    serve(asst)
    client = agent()
    await rpc(client, "ping")
    await switches(asst, ["read:calendar", "changes"])
    long = await call(client, "calendar__prepare_board_create", {"name": "Ops", "then": "x" * 201})
    assert long["isError"] is True
    async with asst.state.sessionmaker() as session:
        assert (await session.scalars(select(Draft))).all() == []
    await switches(asst, ["read:calendar"])
    off = await rpc(client, "tools/call", {"name": "change_status", "arguments": {"id": "x"}})
    assert off.status_code == 403
    viewer = agent(role="viewer", token_id="t-3")
    await rpc(viewer, "ping")
    await switches(asst, ["read:calendar", "changes"], token_id="t-3")
    init = await rpc(viewer, "initialize", {})
    assert "only reads" in init.json()["result"]["instructions"]


async def test_a0004_keeps_old_drafts_waiting_and_goes_back(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    from omnikrux.db import ASSISTANT_CHAIN, upgrade_chain

    engine = create_engine(f"sqlite:///{tmp_path / 'a.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, ASSISTANT_CHAIN, "a0003")
        conn.execute(text(
            "INSERT INTO assistant_drafts (id, person, app, kind, title, ref, args, plan, "
            "destructive, production, prepared_after, created_at, expires_at) VALUES ('d1', 'u', "
            "'monitoring', 'k', 't', '{}', '{}', '{}', 0, 0, '[]', '2026-12-20', '2026-12-21')"
        ))  # fmt: skip
        upgrade_chain(conn, ASSISTANT_CHAIN)
        row = conn.execute(text("SELECT state, made, route, next_step FROM assistant_drafts"))
        assert row.one() == ("waiting", None, None, None)
        conn.execute(text(
            "INSERT INTO assistant_drafts (id, person, app, kind, title, ref, args, plan, destructive, "
            "production, prepared_after, created_at, expires_at, state) VALUES ('d2', 'u', 'monitoring', "
            "'k', 't', '{}', '{}', '{}', 0, 0, '[]', '2026-12-20', '2026-12-21', 'applied')"
        ))  # fmt: skip
        config = Config()
        config.set_main_option("script_location", str(ASSISTANT_CHAIN))
        config.attributes["connection"] = conn
        command.downgrade(config, "a0003")
        assert conn.execute(text("SELECT id FROM assistant_drafts")).scalars().all() == [
            "d1"
        ]  # applied is gone
    engine.dispose()


async def test_an_agents_draft_goes_to_the_hub_which_alone_decides(asst, agent, as_role):  # noqa: F811
    serve(asst)
    client, window = agent(), await as_role("operator")
    await rpc(client, "ping")
    await switches(asst, ["read:calendar", "changes"])

    made = await call(client, "calendar__prepare_board_create", {"name": "Ops"})
    text = made["content"][0]["text"]
    assert "Nothing changed. It asks first." in text and '"applied"' not in text
    [sent] = asst.hub.applies
    assert sent["body"] == b""  # only the id goes; the hub reads the draft and the pack itself
    async with asst.state.sessionmaker() as session:
        row = await session.get(Draft, sent["id"])
        assert (row.token_id, row.state) == ("t-1", "waiting")
    # the hub reads it as stored, at full precision for the switch's moment
    seen = (await window.get(f"/internal/hub/drafts/{sent['id']}")).json()
    assert seen["token_id"] == "t-1" and seen["state"] == "waiting"
    assert seen["route"]["path"] == "/api/calendar/boards" and seen["args"] == {"name": "Ops"}
    assert seen["created_at"].endswith("Z") and "." in seen["created_at"]
    assert (await window.get("/internal/hub/drafts/nope")).status_code == 404

    asst.hub.apply_answer = (200, {"outcome": "applied", "message": "Applied.",
                                   "made": {"id": "b1", "name": "Ops"}})  # fmt: skip
    made = await call(client, "calendar__prepare_board_create", {"name": "Ops"})
    text = made["content"][0]["text"]
    assert '"applied"' in text and '"id": "b1"' in text and "audit log" in text
    _, text = await status(client, asst.hub.applies[-1]["id"])
    assert '"state": "applied"' in text and '"name": "Ops"' in text
    assert [d["id"] for d in (await window.get("/api/assistant/proposals")).json()] == [
        sent["id"]]  # the applied one is no longer waiting  # fmt: skip

    asst.hub.apply_answer = (403, {"detail": {"message": "This connection can't make changes."}})
    made = await call(client, "calendar__prepare_board_create", {"name": "Ops"})
    assert "Nothing changed. This connection can't make changes." in made["content"][0]["text"]
    # no answer: the hub may still have written, so it never says nothing changed (nor applied)
    asst.hub.apply_answer = (503, {"detail": {"message": "The hub is not responding."}})
    made = await call(client, "calendar__prepare_board_create", {"name": "Ops"})
    said = made["content"][0]["text"]
    assert "It is not known whether it was applied" in said and "Check Calendar" in said
    assert "Nothing changed" not in said and '"applied"' not in said
    _, text = await status(client, asst.hub.applies[-1]["id"])
    assert '"state": "waiting"' in text
    # the app may have written and not answered: said on the draft too, above the Apply button
    asst.hub.apply_answer = (200, {"outcome": "unknown", "message": "Calendar did not answer."})
    made = await call(client, "calendar__prepare_board_create", {"name": "Ops"})
    said = made["content"][0]["text"]
    assert "It is not known whether it was applied" in said and "Nothing changed" not in said
    waiting = (await window.get("/api/assistant/proposals")).json()
    [mine] = [d for d in waiting if d["id"] == asst.hub.applies[-1]["id"]]
    assert "Check Calendar before applying it again" in mine["warnings"][0]
    _, text = await status(client, mine["id"])
    assert "Check Calendar before applying it again" in text
    # a change that only started is told as started
    asst.hub.apply_answer = (200, {"outcome": "applied", "message": "Started: Ops. Check it."})
    made = await call(client, "calendar__prepare_board_create", {"name": "Ops"})
    assert "Started: Ops." in made["content"][0]["text"]


async def test_a0005_adds_the_token_and_goes_back(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect

    from omnikrux.db import ASSISTANT_CHAIN, upgrade_chain

    engine = create_engine(f"sqlite:///{tmp_path / 'a.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, ASSISTANT_CHAIN)
        assert "token_id" in {c["name"] for c in inspect(conn).get_columns("assistant_drafts")}
        config = Config()
        config.set_main_option("script_location", str(ASSISTANT_CHAIN))
        config.attributes["connection"] = conn
        command.downgrade(config, "a0004")
        assert "token_id" not in {c["name"] for c in inspect(conn).get_columns("assistant_drafts")}
    engine.dispose()
