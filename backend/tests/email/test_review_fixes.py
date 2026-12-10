"""Guards found in review: draft ids are drafts only, jobs keep to their kind, the Move menu
audits Trash, bad headers answer 422."""

from datetime import timedelta

import pytest

from omnikrux.email.compose import DraftIn, recipients
from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.test_mail import synced
from tests.email.test_send import ADDRESS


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


async def test_a_received_mail_is_not_a_draft(graph_app, fake_hub):
    mid = graph_app.graph.add()
    await synced(graph_app)
    await graph_app.delete(f"/api/email/drafts/acc_1/{mid}")
    assert mid in graph_app.graph.messages
    sent = await graph_app.post("/api/email/send", json={"account_id": "acc_1", "draft_id": mid})
    assert sent.status_code == 404 and not graph_app.graph.sent
    assert not fake_hub.audits


async def test_move_to_trash_is_audited(graph_app, fake_hub):
    mid = graph_app.graph.add()
    await synced(graph_app)
    answer = await graph_app.post(
        "/api/email/messages/actions",
        json={
            "account_id": "acc_1",
            "message_ids": [mid],
            "action": "move",
            "folder_id": "f-deleteditems",
        },
    )
    assert answer.status_code == 200, answer.text
    (record,) = fake_hub.audits
    assert record["action"] == "mail_trash"


async def test_a_line_break_in_the_subject_is_refused(graph_app):
    answer = await graph_app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1", "to": "a@example.com", "subject": "hi\r\nBcc: e@evil.example"},
    )
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "invalid_header"


async def test_scheduled_job_is_not_a_snooze(graph_app, clock):
    from tests.email.test_jobs import schedule

    _, job = await schedule(graph_app, clock.t + timedelta(hours=1))
    await graph_app.email.state.jobs.unsnooze(job)
    jobs = (await graph_app.get("/api/email/scheduled")).json()["jobs"]
    assert jobs and jobs[0]["state"] == "pending" and "subject" in jobs[0]


def test_reply_all_keeps_look_alike_addresses():
    class Original(dict):
        def __missing__(self, key):
            return None

    original = Original({"From": "x@example.com", "To": "ana@example.com, joana@example.com"})
    _, cc = recipients(DraftIn("", "", "", ""), "ana@example.com", original, "reply_all")
    assert cc == ["joana@example.com"]


def test_addresses_refuse_a_double_at_sign():
    from omnikrux.email.compose import BadAddress, addresses

    assert addresses("zed@mail.test, Ana <ana@mail.test>") == [
        "zed@mail.test",
        "Ana <ana@mail.test>",
    ]
    with pytest.raises(BadAddress):
        addresses("bad@@x")


async def test_an_account_that_cannot_carry_mail_is_not_listed(graph_app, fake_hub):
    fake_hub.accounts.append(
        account("acc_2", "caldav", ADDRESS, needs=["calendar"], missing=["calendar"])
    )
    got = await graph_app.get("/api/email/accounts")
    assert [a["id"] for a in got.json()["accounts"]] == ["acc_1"]


async def test_trash_without_a_trash_folder_has_its_own_code(graph_app):
    graph_app.graph.folders.clear()  # no Trash on this account
    mid = graph_app.graph.add()
    await synced(graph_app)
    got = await graph_app.post(
        "/api/email/messages/actions",
        json={"account_id": "acc_1", "message_ids": [mid], "action": "trash"},
    )
    assert got.status_code == 409 and got.json()["detail"]["code"] == "no_trash_folder"


async def test_a_read_only_account_cannot_answer_an_invite(graph_app, fake_hub):
    fake_hub.accounts[0]["missing"] = ["mail.send"]
    got = await graph_app.post("/api/email/invites/acc_1/x", json={"answer": "accept"})
    assert got.status_code == 403 and "read only" in got.json()["detail"]["message"]


def _item(uid: int, headers: str) -> dict:
    return {"UID": str(uid), "FLAGS": [], "BODY[HEADER]": headers.encode(), "BODYSTRUCTURE": None}


def test_root_and_reply_share_a_thread_and_a_header_names_its_recipient():
    from omnikrux.email.providers.imap import header_from

    root = header_from(
        "INBOX",
        _item(1, "From: A <a@x>\r\nTo: Dana <d@x>, e@x\r\nMessage-ID: <t1@x>\r\nSubject: s\r\n"),
    )
    reply = header_from(
        "Sent", _item(2, "From: D <d@x>\r\nTo: a@x\r\nReferences: <t1@x>\r\nSubject: Re: s\r\n")
    )
    assert root.thread_id == reply.thread_id == "<t1@x>"
    assert (root.to_name, reply.to_name) == ("Dana", "a@x")
