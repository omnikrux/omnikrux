import asyncio

import pytest

from omnikrux.email.providers import Endpoints
from omnikrux.email.providers.graph import GraphProvider
from omnikrux.email.router import read_upload
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.test_send import ADDRESS, draft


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


def drafts(client):
    return [m for m in client.graph.messages.values() if m["_folder"] == "f-drafts"]


async def test_a_failed_delete_of_the_old_draft_still_answers_with_the_new_one(
    graph_app, monkeypatch
):
    did = await draft(graph_app)

    async def broken(self, draft_id):
        from omnikrux.email.providers import ProviderError

        raise ProviderError("unreachable")

    monkeypatch.setattr(GraphProvider, "delete_draft", broken)
    answer = await graph_app.post(
        "/api/email/drafts", data={"account_id": "acc_1", "draft_id": did, "body": "More"}
    )
    assert answer.status_code == 200 and answer.json()["draft_id"] != did


async def test_replacing_a_message_that_is_not_a_draft_is_refused(graph_app):
    mid = graph_app.graph.add("inbox")
    answer = await graph_app.post(
        "/api/email/drafts", data={"account_id": "acc_1", "draft_id": mid, "body": "x"}
    )
    assert answer.status_code == 404
    assert answer.json()["detail"]["message"] == "That draft does not exist."
    assert mid in graph_app.graph.messages and not drafts(graph_app)


async def test_overlapping_saves_of_one_draft_leave_one_copy(graph_app):
    did = await draft(graph_app)
    graph_app.graph.delay = 0.05

    async def save(text):
        return await graph_app.post(
            "/api/email/drafts", data={"account_id": "acc_1", "draft_id": did, "body": text}
        )

    first, second = await asyncio.gather(save("one"), save("two"))
    # the second save names a draft the first already replaced: refused, never duplicated
    assert sorted([first.status_code, second.status_code]) == [200, 404]
    assert len(drafts(graph_app)) == 1


async def test_an_upload_over_the_limit_is_refused_without_reading_it_all():
    class Spy:
        def __init__(self):
            self.total = 0

        async def read(self, size):
            self.total += size
            return b"x" * size

    spy = Spy()
    with pytest.raises(Exception) as caught:
        await read_upload(spy, 3 * 1024 * 1024)
    assert caught.value.status_code == 413
    assert spy.total == 4 * 1024 * 1024


def attached(client):
    from email import message_from_bytes, policy

    (m,) = drafts(client)
    parsed = message_from_bytes(m["_raw"], policy=policy.default)
    return sorted(p.get_filename() for p in parsed.iter_attachments())


async def test_a_resaved_draft_keeps_the_attachments_it_is_told_to_keep(graph_app):
    first = await graph_app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1", "to": "a@example.com", "body": "Hi"},
        files=[
            ("files", ("a.txt", b"one", "text/plain")),
            ("files", ("b.txt", b"two", "text/plain")),
        ],
    )
    did = first.json()["draft_id"]
    assert attached(graph_app) == ["a.txt", "b.txt"]
    again = await graph_app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1", "draft_id": did, "body": "Hi again", "keep": ["a.txt"]},
        files=[("files", ("c.txt", b"three", "text/plain"))],
    )
    assert again.status_code == 200
    assert attached(graph_app) == ["a.txt", "c.txt"]


async def test_resaving_over_a_draft_that_is_gone_carries_nothing(graph_app):
    did = await draft(graph_app)
    graph_app.graph.messages.pop(did)
    again = await graph_app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1", "draft_id": did, "body": "Hi", "keep": ["a.txt"]},
    )
    assert again.status_code in (200, 404, 409)
    assert again.status_code != 500


def sent_headers(client):
    from omnikrux.email.mail import parse

    return parse(client.graph.sent[-1])


async def reply_draft(client, **fields):
    mid = client.graph.add("inbox")
    await client.email.state.sync.sync_account("acc_1")
    did = await draft(client, mode="reply", reply_to=mid, **fields)
    return mid, did


async def test_a_reply_draft_keeps_its_thread_when_reopened_and_saved_again(graph_app):
    _, did = await reply_draft(graph_app)
    again = await draft(graph_app, draft_id=did, body="Changed")  # reopened as a new mail
    twice = await draft(graph_app, draft_id=again, body="Changed again")
    answer = await graph_app.post(
        "/api/email/send", json={"account_id": "acc_1", "draft_id": twice}
    )
    assert answer.status_code == 204
    head = sent_headers(graph_app)
    assert head["In-Reply-To"] == "<m1@example.com>" and "<m1@example.com>" in head["References"]


async def test_a_new_mail_has_no_thread_headers_after_a_second_save(graph_app):
    did = await draft(graph_app)
    again = await draft(graph_app, draft_id=did, body="Changed")
    await graph_app.post("/api/email/send", json={"account_id": "acc_1", "draft_id": again})
    assert not sent_headers(graph_app)["In-Reply-To"]


async def test_a_draft_of_a_mailbox_the_person_cannot_use_is_still_refused(graph_app):
    answer = await graph_app.post(
        "/api/email/drafts",
        data={"account_id": "acc_other", "draft_id": "x", "body": "x"},
    )
    assert answer.status_code == 404


async def test_a_second_tab_saving_over_a_replaced_draft_is_told_and_leaves_no_second_draft(
    graph_app,
):
    did = await draft(graph_app)
    await draft(graph_app, draft_id=did, body="First tab")  # replaces it
    late = await graph_app.post(
        "/api/email/drafts", data={"account_id": "acc_1", "draft_id": did, "body": "Second tab"}
    )
    assert late.status_code == 409 and late.json()["detail"]["code"] == "draft_changed"
    assert late.json()["detail"]["message"] == "This draft was changed in another tab."
    assert len(drafts(graph_app)) == 1
