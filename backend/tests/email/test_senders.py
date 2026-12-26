import pytest

from omnikrux.email.compose import DraftIn, build_message
from omnikrux.email.providers import Endpoints
from omnikrux.email.senders import NOT_YOURS
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.test_compose import ME, original
from tests.email.test_send import ADDRESS, draft, send
from tests.signin import as_person

ALIAS = "sales@northwind.example.com"


@pytest.fixture
async def app(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS, mine=True))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        client.graph = graph
        yield client


async def put(client, senders, **kw):
    return await client.put("/api/email/senders/acc_1", json={"senders": senders}, **kw)


async def test_the_own_address_comes_first_and_a_typed_one_follows(app, fake_hub):
    assert (await put(app, [{"address": ALIAS, "name": "Sales"}])).status_code == 200
    got = (await app.get("/api/email/senders/acc_1")).json()
    assert [s["address"] for s in got["senders"]] == [ADDRESS, ALIAS] and got["editable"]
    (record,) = [r for r in fake_hub.audits if r["action"] == "mail_sender_change"]
    assert record["details"] == {"account": ADDRESS, "count": 1} and "Sales" not in str(record)


@pytest.mark.parametrize(
    "item",
    [
        {"address": "a@example.com\nBcc: x@example.com", "name": ""},
        {"address": "a@example.com, b@example.com", "name": ""},
        {"address": ALIAS, "name": "Sales\r\nBcc: x@example.com"},
        {"address": ALIAS, "name": "Sales <b@example.com>"},
    ],
)
async def test_a_line_break_or_a_second_address_is_refused(app, item):
    assert (await put(app, [item])).status_code == 422


async def test_a_person_with_a_shared_mailbox_can_pick_but_not_edit(app, fake_hub):
    await put(app, [{"address": ALIAS, "name": ""}])
    fake_hub.accounts[0]["mine"] = False
    other = as_person("email", "operator", person="u-bo")
    got = (await app.get("/api/email/senders/acc_1", headers=other)).json()
    assert [s["address"] for s in got["senders"]] == [ADDRESS, ALIAS] and not got["editable"]
    assert (await put(app, [], headers=other)).status_code == 403
    admin = as_person("email", "admin", person="u-ada")
    assert (await put(app, [], headers=admin)).status_code == 200


async def test_a_draft_from_an_address_that_is_not_theirs_is_refused(app):
    answer = await app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1", "to": "a@example.com", "from_address": ALIAS},
    )
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "sender_not_yours"


async def test_a_removed_address_stops_the_send_and_the_record_names_the_one_used(app, fake_hub):
    await put(app, [{"address": ALIAS, "name": ""}])
    did = await draft(app, from_address=ALIAS)
    await put(app, [])  # taken off the list after the draft was saved
    answer = await send(app, did)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "sender_not_yours"
    assert did in app.graph.messages and not app.graph.sent
    await put(app, [{"address": ALIAS, "name": ""}])
    assert (await send(app, did)).status_code == 204
    (record,) = [r for r in fake_hub.audits if r["action"] == "mail_send"]
    assert record["details"]["from"] == ALIAS and ALIAS.encode() in app.graph.sent[0]


async def test_a_draft_made_elsewhere_with_a_second_from_is_refused(app, fake_hub):
    did = await draft(app)
    raw = app.graph.messages[did]["_raw"]
    app.graph.messages[did]["_raw"] = raw.replace(b"From: ", b"From: boss@example.com, ", 1)
    answer = await send(app, did)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "sender_not_yours"
    assert not app.graph.sent


def test_reply_all_leaves_out_every_address_of_ours():
    orig = original()
    orig.replace_header("To", f"{ME}, {ALIAS}, Ben <ben@example.com>")
    message = build_message(
        DraftIn(body="x"),
        from_addr=ALIAS,
        signature=None,
        original=orig,
        mode="reply_all",
        uploads=[],
        mine=[ME, ALIAS],
    )
    cc = str(message["Cc"])
    assert ME not in cc and ALIAS not in cc and "ben@example.com" in cc


async def test_google_lists_only_accepted_addresses_and_cannot_be_edited_here(
    start_email, fake_hub
):
    from tests.email.fakegmail import FakeGmail

    async with (
        FakeGmail().serving() as gmail,
        start_email(endpoints=Endpoints(gmail=gmail.url)) as client,
    ):
        gmail.aliases = [
            {"sendAsEmail": ADDRESS, "isPrimary": True},
            {"sendAsEmail": ALIAS, "displayName": "Sales", "verificationStatus": "accepted"},
            {"sendAsEmail": "wait@example.com", "verificationStatus": "pending"},
        ]
        fake_hub.accounts.append(account("acc_g", "google", ADDRESS, mine=True))
        fake_hub.credentials["acc_g"] = oauth_creds("google", ADDRESS)
        got = (await client.get("/api/email/senders/acc_g")).json()
        assert [s["address"] for s in got["senders"]] == [ADDRESS, ALIAS]
        assert not got["editable"]
        sent = await client.put("/api/email/senders/acc_g", json={"senders": []})
        assert sent.status_code == 403


async def test_a_draft_from_an_alias_while_google_is_down_is_not_called_not_yours(
    start_email, fake_hub
):
    from tests.email.fakegmail import FakeGmail

    async with (
        FakeGmail().serving() as gmail,
        start_email(endpoints=Endpoints(gmail=gmail.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_g", "google", ADDRESS, mine=True))
        fake_hub.credentials["acc_g"] = oauth_creds("google", ADDRESS)
        gmail.send_as_down = True
        got = await client.post(
            "/api/email/drafts",
            data={"account_id": "acc_g", "to": "a@example.com", "from_address": ALIAS},
        )
        assert got.status_code == 503 and got.json()["detail"]["code"] == "provider_down"


async def test_a_scheduled_mail_from_a_removed_address_says_so(app, clock):
    from datetime import UTC, datetime, timedelta

    await put(app, [{"address": ALIAS, "name": ""}])
    did = await draft(app, from_address=ALIAS)
    due = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
    clock.t = due - timedelta(hours=1)
    sched = await app.post(
        "/api/email/scheduled",
        json={"account_id": "acc_1", "draft_id": did, "due_at": due.isoformat(), "tz": "UTC"},
    )
    assert sched.status_code == 200, sched.text
    await put(app, [])
    clock.t = due
    await app.email.state.jobs.run_due()
    (job,) = (await app.get("/api/email/scheduled")).json()["jobs"]
    assert job["state"] == "missed" and NOT_YOURS in str(job)
