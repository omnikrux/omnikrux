import pytest

from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.fakeimap import FakeImap
from tests.email.fakesmtp import FakeSmtp

ADDRESS = "ops@northwind.example.com"


@pytest.fixture
async def graph_app(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        client.graph = graph
        yield client


async def draft(client, **fields):
    answer = await client.post(
        "/api/email/drafts",
        data={
            "account_id": "acc_1",
            "to": "a@example.com, b@example.com",
            "cc": "c@example.com",
            "subject": "Secret subject",
            "body": "Secret body",
            **fields,
        },
    )
    assert answer.status_code == 200, answer.text
    return answer.json()["draft_id"]


async def send(client, draft_id):
    return await client.post("/api/email/send", json={"account_id": "acc_1", "draft_id": draft_id})


async def test_send_graph_through_mailsend(graph_app):
    did = await draft(graph_app)
    assert (await send(graph_app, did)).status_code == 204
    assert len(graph_app.graph.sent) == 1 and b"Secret body" in graph_app.graph.sent[0]
    assert did not in graph_app.graph.messages


async def test_graph_send_shows_a_stand_in_in_sent_until_the_copy_syncs(graph_app):
    await graph_app.email.state.sync.sync_account("acc_1")
    assert (await send(graph_app, await draft(graph_app))).status_code == 204
    listed = await graph_app.get(
        "/api/email/conversations", params={"account": "acc_1", "folder": "f-sentitems"}
    )
    (row,) = listed.json()["conversations"]
    assert row["subject"] == "Secret subject"
    shown = await graph_app.get(f"/api/email/threads/acc_1/{row['thread_id']}")
    assert shown.status_code == 200 and "Secret body" in shown.json()["messages"][0]["text"]


async def test_draft_replaced_on_save(graph_app):
    did = await draft(graph_app)
    await draft(graph_app, draft_id=did, body="Changed")
    assert len([m for m in graph_app.graph.messages.values() if m["_folder"] == "f-drafts"]) == 1


async def test_send_audited_without_content(graph_app, fake_hub):
    await send(graph_app, await draft(graph_app))
    (record,) = fake_hub.audits
    assert record["action"] == "mail_send"
    assert record["details"] == {"account": ADDRESS, "recipients": 3, "from": ADDRESS}
    assert record["name"] is None and "Secret subject" not in str(record)
    assert "Secret body" not in str(record)
    assert "a@example.com" not in str(record)  # who, never the addresses
    assert fake_hub.audit_finishes[0][1]["outcome"] == "succeeded"


async def test_hub_down_means_no_send(graph_app, fake_hub):
    did = await draft(graph_app)
    fake_hub.audit_refuses = True
    answer = await send(graph_app, did)
    assert answer.status_code == 503 and answer.json()["detail"]["code"] == "audit_unavailable"
    assert graph_app.graph.sent == [] and did in graph_app.graph.messages


async def test_send_error_keeps_draft(graph_app, fake_hub):
    did = await draft(graph_app)
    graph_app.graph.send_fails = 400
    answer = await send(graph_app, did)
    assert answer.status_code == 502 and answer.json()["detail"]["code"] == "rejected"
    assert did in graph_app.graph.messages
    assert fake_hub.audit_finishes[0][1]["outcome"] == "failed"


async def test_send_needs_a_recipient(graph_app):
    did = await draft(graph_app, to="", cc="")
    answer = await send(graph_app, did)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "no_recipient"


async def test_upload_limit(graph_app):
    big = b"x" * (25 * 1024 * 1024 + 1)
    answer = await graph_app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1"},
        files={"files": ("big.bin", big, "application/octet-stream")},
    )
    assert answer.status_code == 413 and answer.json()["detail"]["code"] == "too_large"


async def test_signature_saved_and_used(graph_app):
    assert (await graph_app.get("/api/email/signatures/acc_1")).json()["text"] == ""
    put = await graph_app.put("/api/email/signatures/acc_1", json={"text": "Ops team"})
    assert put.json()["text"] == "Ops team"
    did = await draft(graph_app)
    assert b"Ops team" in graph_app.graph.messages[did]["_raw"]
    long = await graph_app.put("/api/email/signatures/acc_1", json={"text": "x" * 2001})
    assert long.status_code == 422


async def test_imap_send_smtp(start_email, fake_hub):
    async with FakeImap().serving() as imap, FakeSmtp().serving() as smtp, start_email() as client:
        fake_hub.accounts.append(account("acc_1", "imap", ADDRESS))
        fake_hub.credentials["acc_1"] = {
            **imap.creds(),
            "smtp": {"host": "127.0.0.1", "port": smtp.port, "security": "none"},
        }
        await client.email.state.sync.sync_account("acc_1")
        did = await draft(client, to="dest@example.test", cc="")
        sent = await send(client, did)
        assert sent.status_code == 204, sent.text
        # the filed copy shows in Sent at once, before any pass
        listed = await client.get(
            "/api/email/conversations", params={"account": "acc_1", "folder": "Sent"}
        )
        assert [c["subject"] for c in listed.json()["conversations"]] == ["Secret subject"]
    assert len(smtp.mails) == 1 and b"Subject: Secret subject" in smtp.mails[0]
    assert smtp.logins == [b"\0ops\0pw"]
    assert imap.boxes["Drafts"].msgs == {}  # the draft was removed after the send
    assert len(imap.boxes["Sent"].msgs) == 1  # and a copy filed in Sent


async def test_imap_send_without_sent_folder_says_so(start_email, fake_hub):
    async with FakeImap().serving() as imap, FakeSmtp().serving() as smtp, start_email() as client:
        del imap.boxes["Sent"]
        fake_hub.accounts.append(account("acc_1", "imap", ADDRESS))
        fake_hub.credentials["acc_1"] = {
            **imap.creds(),
            "smtp": {"host": "127.0.0.1", "port": smtp.port, "security": "none"},
        }
        sent = await send(client, await draft(client, to="dest@example.test", cc=""))
    assert sent.status_code == 204 and sent.headers["X-Sent-Copy"] == "missing"
    assert len(smtp.mails) == 1


async def test_nothing_after_the_send_can_fail_it(graph_app, monkeypatch):
    from omnikrux.email.providers.graph import GraphProvider

    async def broken(self, draft_id):
        raise TimeoutError

    monkeypatch.setattr(GraphProvider, "delete_draft", broken)
    did = await draft(graph_app)
    assert (await send(graph_app, did)).status_code == 204
    assert len(graph_app.graph.sent) == 1


async def test_two_sends_of_one_draft_send_once(graph_app):
    import asyncio

    did = await draft(graph_app)
    graph_app.graph.delay = 0.1
    first, second = await asyncio.gather(send(graph_app, did), send(graph_app, did))
    assert sorted([first.status_code, second.status_code]) == [204, 409]
    assert len(graph_app.graph.sent) == 1


def test_a_person_never_reads_the_servers_host_and_port():
    from omnikrux.email.send import for_people

    said = for_people("Couldn't reach the mail server at host.docker.internal:18026.", "a@x.org")
    assert said == "Couldn't reach the mail server for a@x.org." and "18026" not in said
    assert "465" not in for_people(
        "Couldn't make a secure connection to smtp.x.org:465.", "a@x.org"
    )
