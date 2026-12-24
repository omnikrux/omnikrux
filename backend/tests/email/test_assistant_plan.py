"""X169: the assistant's plan steps for Email store nothing, send nothing, run the write route's
checks and need its role; the answer's `apply` is a body the write route takes."""

import json

import pytest
from sqlalchemy import inspect, select, text

from omnikrux.email.models import JobRow
from tests.email.test_mail import ADDRESS, graph_app, synced  # noqa: F401 (fixture)
from tests.signin import as_person

API = "/api/email"


async def _state(client) -> str:
    async with client.email.state.engine.connect() as conn:
        names = await conn.run_sync(lambda c: sorted(inspect(c).get_table_names()))
        rows = {
            n: [list(r) for r in (await conn.execute(text(f'select * from "{n}"'))).fetchall()]
            for n in names
        }
    graph = client.graph
    return json.dumps([rows, graph.messages, sorted(graph.folders), graph.log], default=str)


async def _plan(client, path, body, status=200, **kw):
    answer = await client.post(f"{API}{path}", json=body, **kw)
    assert answer.status_code == status, answer.text
    return answer.json()


@pytest.fixture
async def inbox(graph_app):  # noqa: F811
    mine = graph_app.graph.add("inbox", subject="Quote", conversationId="c1")
    other = graph_app.graph.add("inbox", subject="Lunch", conversationId="c2")
    await synced(graph_app)
    return graph_app, mine, other


async def test_a_draft_plan_shows_the_mail_and_saves_nothing(inbox):
    client, mid, _ = inbox
    before = await _state(client)
    new = await _plan(
        client,
        "/drafts/plan",
        {"account_id": "acc_1", "to": "bo@example.com", "subject": "Hi", "body": "Hello Bo"},
    )
    assert new["kind"] == "draft_save" and new["affects"] == {"sent": False}
    assert new["after"] == {
        "from": ADDRESS,
        "to": "bo@example.com",
        "cc": "",
        "subject": "Hi",
        "text": "Hello Bo",
    }
    assert "You send it yourself" in new["warnings"][0] and len(new["warnings"]) == 1

    reply = await _plan(
        client,
        "/drafts/plan",
        {
            "account_id": "acc_1",
            "mode": "reply",
            "reply_to": mid,
            "to": "ana@example.com, eve@example.com",
            "body": "Thanks",
        },
    )
    assert "ana@example.com" in reply["after"]["to"]
    assert reply["warnings"][1] == "eve@example.com is not in the conversation this answers."
    assert len(reply["warnings"]) == 2
    assert await _state(client) == before

    # the apply body is what the write route takes (as JSON), and it saves only a draft
    saved = await client.post(f"{API}/drafts", json=new["apply"])
    assert saved.status_code == 200
    placed = [m["_folder"] for m in client.graph.messages.values() if m["subject"] == "Hi"]
    assert placed == ["f-drafts"]


async def test_a_draft_plan_refuses_what_the_route_refuses(inbox):
    client, mid, _ = inbox
    before = await _state(client)
    bad = await _plan(client, "/drafts/plan", {"account_id": "acc_1", "to": "bo@@example.com"}, 422)
    assert bad["detail"]["code"] == "invalid_address"
    gone = await _plan(client, "/drafts/plan", {"account_id": "nope"}, 404)
    assert gone["detail"]["code"] == "account_not_found"
    assert (await _plan(client, "/drafts/plan", {"account_id": "acc_1", "mode": "reply"}))[
        "blocked"
    ]
    odd = await _plan(client, "/drafts/plan", {"account_id": "acc_1", "mode": "other"}, 422)
    assert odd["detail"]["code"] == "invalid"
    # a message that is not a draft cannot be replaced
    await _plan(client, "/drafts/plan", {"account_id": "acc_1", "draft_id": mid}, 409)
    assert await _state(client) == before


async def test_message_action_plans(inbox):
    client, mid, other = inbox
    before = await _state(client)
    one = {"account_id": "acc_1", "message_ids": [mid]}
    read = await _plan(client, "/messages/actions/plan", one | {"action": "read"})
    assert read["kind"] == "mail_organize" and read["after"]["mails"] == ["Quote from Ana"]
    assert read["apply"] == one | {"action": "read"}
    folders = (await client.get(f"{API}/accounts")).json()["accounts"][0]["folders"]
    archive = next(f for f in folders if f["role"] == "archive")
    moved = await _plan(
        client,
        "/messages/actions/plan",
        {
            "account_id": "acc_1",
            "message_ids": [mid, other],
            "action": "move",
            "folder_id": archive["folder_id"],
        },
    )
    assert moved["title"].startswith("Move to") and moved["affects"] == {"mails": 2}
    trash = await _plan(client, "/messages/actions/plan", one | {"action": "trash"})
    assert trash["kind"] == "mail_trash" and trash["confirm_text"] == "Quote from Ana"
    bin_ = next(f for f in folders if f["role"] == "trash")
    into_bin = one | {"action": "move", "folder_id": bin_["folder_id"]}
    assert (await _plan(client, "/messages/actions/plan", into_bin))["blocked"]
    assert (await _plan(client, "/messages/actions/plan", one | {"action": "delete"}))["blocked"]
    nowhere = one | {"action": "move", "folder_id": "nope"}
    await _plan(client, "/messages/actions/plan", nowhere, 409)
    empty = {"account_id": "acc_1", "message_ids": [], "action": "read"}
    await _plan(client, "/messages/actions/plan", empty, 422)
    assert await _state(client) == before
    done = await client.post(f"{API}/messages/actions", json=read["apply"])
    assert done.json() == {"done": 1} and client.graph.messages[mid]["isRead"]


async def test_snooze_plans(inbox):
    client, mid, _ = inbox
    before = await _state(client)
    body = {
        "account_id": "acc_1",
        "message_ids": [mid],
        "until": "2030-01-02T09:00:00",
        "tz": "UTC",
    }
    plan = await _plan(client, "/snooze/plan", body)
    assert plan["kind"] == "mail_snooze" and plan["after"]["back_at"] == "2030-01-02 09:00 UTC"
    berlin = await _plan(client, "/snooze/plan", body | {"tz": "Europe/Berlin"})
    assert berlin["after"]["back_at"] == "2030-01-02 09:00 Europe/Berlin"
    nowhere = await _plan(client, "/snooze/plan", body | {"tz": "Nowhere/City"})
    assert nowhere["after"]["back_at"] == "2030-01-02 09:00 UTC"
    past = await _plan(client, "/snooze/plan", body | {"until": "2020-01-02T09:00:00"}, 422)
    assert past["detail"]["code"] == "time_in_past"
    assert await _state(client) == before

    assert (await client.post(f"{API}/snooze", json=plan["apply"])).status_code == 200
    async with client.email.state.sessionmaker() as session:
        job = (await session.scalars(select(JobRow.id).where(JobRow.kind == "snooze"))).one()
    await synced(client)  # let the background sync settle before the snapshot
    after_snooze = await _state(client)
    end = await _plan(client, f"/snooze/{job}/delete/plan", {})
    assert end["kind"] == "snooze_end" and end["confirm_text"]
    assert (await _plan(client, "/snooze/9999/delete/plan", {}))["blocked"]
    assert await _state(client) == after_snooze
    assert (await client.delete(f"{API}/snooze/{job}")).status_code == 204


async def test_folder_and_template_plans(inbox):
    client, *_ = inbox
    before = await _state(client)
    plan = await _plan(client, "/folders/plan", {"account_id": "acc_1", "name": "Projects"})
    assert plan["kind"] == "folder_create"
    assert plan["apply"] == {"account_id": "acc_1", "name": "Projects"}
    slash = await _plan(client, "/folders/plan", {"account_id": "acc_1", "name": "a/b"}, 422)
    assert slash["detail"]["code"] == "bad_folder_name"
    twice = await _plan(client, "/folders/plan", {"account_id": "acc_1", "name": "Inbox"}, 409)
    assert twice["detail"]["code"] == "folder_exists"
    tpl = {"name": "VPN", "shortcut": "/vpn", "body": "Send the ticket."}
    made = await _plan(client, "/templates/plan", tpl)
    assert made["kind"] == "template_create" and made["apply"] == tpl
    bad = await _plan(client, "/templates/plan", tpl | {"shortcut": "vpn"}, 422)
    assert bad["detail"]["code"] == "invalid"
    assert await _state(client) == before
    assert (await client.post(f"{API}/folders", json=plan["apply"])).status_code == 201
    assert (await client.post(f"{API}/templates", json=made["apply"])).status_code == 201
    taken = await _plan(client, "/templates/plan", tpl, 409)
    assert taken["detail"]["code"] == "shortcut_taken"


async def test_a_person_who_may_not_write_is_refused(inbox):
    client, *_ = inbox
    viewer, operator = as_person("email", "viewer"), as_person("email", "operator")
    for path in (
        "/drafts/plan",
        "/messages/actions/plan",
        "/snooze/plan",
        "/snooze/1/delete/plan",
        "/folders/plan",
        "/templates/plan",
    ):
        assert (await client.post(f"{API}{path}", json={}, headers=viewer)).status_code == 403, path
    # shared templates are the Admin's, as the write route is
    assert (
        await client.post(f"{API}/templates/plan", json={}, headers=operator)
    ).status_code == 403
    assert (await client.post(f"{API}/folders/plan", json={}, headers=operator)).status_code == 422


async def test_replacing_a_draft_shows_the_old_text_and_asks_to_confirm(inbox):
    client, _, _ = inbox
    first = {
        "account_id": "acc_1",
        "to": "bo@example.com",
        "subject": "Q3  report",
        "body": "Old words",
    }
    made = (await client.post(f"{API}/drafts", json=first)).json()
    again = await _plan(
        client, "/drafts/plan", first | {"draft_id": made["draft_id"], "body": "New words"}
    )
    assert again["before"]["text"].strip() == "Old words"
    assert again["before"]["to"] == "bo@example.com" and again["before"]["subject"] == "Q3  report"
    assert again["before"]["from"] == ADDRESS
    assert again["title"] == "Replace the draft: Q3 report"
    assert again["confirm_text"] == "Q3 report"
    assert again["warnings"][0] == (
        "This replaces the draft you have now. Its old text can't be brought back."
    )
    new = await _plan(client, "/drafts/plan", first)
    assert not new.get("before") and not new.get("confirm_text")
