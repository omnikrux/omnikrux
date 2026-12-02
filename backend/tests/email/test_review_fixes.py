"""Guards found in review: draft ids are drafts only, jobs keep to their kind, the Move menu
audits Trash, bad headers answer 422."""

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


async def test_scheduled_job_is_not_a_snooze(graph_app):
    from tests.email.test_jobs import NINE, schedule

    _, job = await schedule(graph_app, NINE)
    await graph_app.email.state.jobs.unsnooze(job)
    jobs = (await graph_app.get("/api/email/scheduled")).json()["jobs"]
    assert jobs and jobs[0]["state"] == "pending"


def test_reply_all_keeps_look_alike_addresses():
    class Original(dict):
        def __missing__(self, key):
            return None

    original = Original({"From": "x@example.com", "To": "ana@example.com, joana@example.com"})
    _, cc = recipients(DraftIn("", "", "", ""), "ana@example.com", original, "reply_all")
    assert cc == ["joana@example.com"]
