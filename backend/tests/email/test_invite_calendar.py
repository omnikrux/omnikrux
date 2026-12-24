"""Accepted invites reach Calendar through the hub's relay; what the card says follows."""

from unittest.mock import AsyncMock, patch

import pytest

from tests.email.fakehub import account
from tests.email.fakeimap import FakeImap
from tests.email.test_invites import ADDRESS, INVITE

CANCEL = INVITE.replace(b"method=REQUEST", b"method=CANCEL").replace(
    b"METHOD:REQUEST", b"METHOD:CANCEL"
)
ADD = "POST invites"
ADDED = (201, {"event_id": "e1", "calendar_id": "c1", "calendar_name": "Work"})
NOT_CHOSEN = (409, {"detail": {"code": "no_invite_calendar", "message": "x"}})
DOWN = (503, {"detail": {"code": "app_not_responding", "message": "x"}})


@pytest.fixture
async def imap_app(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        fake_hub.accounts.append(
            account("acc_1", "imap", ADDRESS, needs=["mail.read", "mail.send"])
        )
        fake_hub.credentials["acc_1"] = imap.creds()
        client.imap = imap
        client.mid = f"INBOX|{imap.add(raw=INVITE)}"
        client.cancel_mid = f"INBOX|{imap.add(raw=CANCEL)}"
        forged = CANCEL.replace(b"From: Marcus <marcus@example.com>", b"From: Eve <eve@evil.test>")
        replyto = CANCEL.replace(
            b"From: Marcus <marcus@example.com>",
            b"From: Eve <eve@evil.test>\r\nReply-To: Marcus <MARCUS@example.com>",
        )
        client.replyto_mid = f"INBOX|{imap.add(raw=replyto)}"
        client.forged_mid = f"INBOX|{imap.add(raw=forged)}"
        yield client


async def answer(client, what="accept", mid=None):
    with patch("omnikrux.email.invites.send_mail", new=AsyncMock()) as sent:
        got = await client.post(
            f"/api/email/invites/acc_1/{mid or client.mid}", json={"answer": what}
        )
    return got, sent


async def test_accepted_is_added_to_the_calendar(imap_app, fake_hub):
    fake_hub.relay_answers[ADD] = ADDED
    got, sent = await answer(imap_app)
    assert got.json() == {"answer": "accepted", "calendar": {"state": "added", "name": "Work"}}
    ((method, path, body),) = fake_hub.relay_calls
    assert (method, path) == ("POST", "invites")
    assert body["answer"] == "accepted" and body["account_address"] == ADDRESS
    assert "UID:uid-1" in body["ics"] and sent.await_count == 1


async def test_tentative_says_tentative(imap_app, fake_hub):
    fake_hub.relay_answers[ADD] = ADDED
    await answer(imap_app, "tentative")
    assert fake_hub.relay_calls[0][2]["answer"] == "tentative"


async def test_no_calendar_chosen_nothing_is_lost(imap_app, fake_hub):
    fake_hub.relay_answers[ADD] = NOT_CHOSEN
    got, sent = await answer(imap_app)
    assert got.status_code == 200 and sent.await_count == 1  # the organizer still hears
    assert got.json()["calendar"] == {"state": "choose", "name": None}


async def test_calendar_not_answering_still_answers_the_organizer(imap_app, fake_hub):
    fake_hub.relay_answers[ADD] = DOWN
    got, sent = await answer(imap_app)
    assert got.status_code == 200 and sent.await_count == 1
    assert got.json()["calendar"] == {"state": "down", "name": None}


async def test_calendar_not_installed_says_nothing(imap_app, fake_hub):
    got, _ = await answer(imap_app)  # the fake hub answers app_not_installed
    assert got.json() == {"answer": "accepted", "calendar": None}


async def test_decline_never_calls_calendar(imap_app, fake_hub):
    fake_hub.relay_answers[ADD] = ADDED
    got, _ = await answer(imap_app, "decline")
    assert got.json()["calendar"] is None and fake_hub.relay_calls == []


async def test_microsoft_account_asks_only_whether_calendar_is_installed(start_email, fake_hub):
    from omnikrux.email.providers import Endpoints
    from tests.email.fakegraph import FakeGraph
    from tests.email.fakehub import oauth_creds

    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as c,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        mid = graph.add(_raw=INVITE, event={"id": "ev-9"})
        got = await c.post(f"/api/email/invites/acc_1/{mid}", json={"answer": "accept"})
        assert got.json()["calendar"] is None  # not installed
        fake_hub.relay_answers["GET invites/ready"] = (200, {"calendar_name": None})
        got = await c.post(f"/api/email/invites/acc_1/{mid}", json={"answer": "accept"})
        assert got.json()["calendar"] == {"state": "added", "name": None}
        assert all(call[1] == "invites/ready" for call in fake_hub.relay_calls)


async def thread_invites(client, mid):
    got = await client.get(f"/api/email/threads/acc_1/t?ids={mid}")
    return [m["invite"] for m in got.json()["messages"]]


async def test_cancellation_card_and_remove(imap_app, fake_hub):
    (invite,) = await thread_invites(imap_app, imap_app.cancel_mid)
    assert invite["cancelled"] is True and invite["calendar"] is False  # not installed
    fake_hub.relay_answers["GET invites/ready"] = (200, {"calendar_name": "Work"})
    (invite,) = await thread_invites(imap_app, imap_app.cancel_mid)
    assert invite["calendar"] is False  # Email never added this event
    fake_hub.relay_answers[ADD] = ADDED
    await answer(imap_app)  # accepting the request puts uid-1 into Calendar
    (invite,) = await thread_invites(imap_app, imap_app.cancel_mid)
    assert invite["calendar"] is True
    (forged,) = await thread_invites(imap_app, imap_app.forged_mid)
    assert (
        forged["calendar"] is False and "sent_by_organizer" not in forged
    )  # not from the organizer
    (via_reply_to,) = await thread_invites(imap_app, imap_app.replyto_mid)
    assert via_reply_to["calendar"] is False  # Reply-To proves nothing
    got, _ = await answer(
        imap_app, mid=imap_app.cancel_mid
    )  # a cancelled meeting can't be answered
    assert got.status_code == 404
    fake_hub.relay_answers["POST invites/cancel"] = (204, None)
    mine = {"uid": "uid-1", "organizer": "marcus@example.com"}
    gone = await imap_app.post("/api/email/invites-remove", json=mine)
    assert gone.json() == {"removed": True}
    assert fake_hub.relay_calls[-1] == ("POST", "invites/cancel", mine)
    fake_hub.relay_answers["POST invites/cancel"] = (
        404,
        {"detail": {"code": "not_found", "message": "x"}},
    )
    missing = await imap_app.post("/api/email/invites-remove", json=mine)
    assert missing.status_code == 404


async def test_answer_is_remembered_and_decline_removes_the_event(imap_app, fake_hub):
    fake_hub.relay_answers[ADD] = ADDED
    await answer(imap_app)
    (invite,) = await thread_invites(imap_app, imap_app.mid)
    assert invite["answer"] == "accepted"
    fake_hub.relay_answers["POST invites/cancel"] = (204, None)
    await answer(imap_app, "decline")
    assert fake_hub.relay_calls[-1] == (
        "POST",
        "invites/cancel",
        {"uid": "uid-1", "organizer": "marcus@example.com"},
    )
    (invite,) = await thread_invites(imap_app, imap_app.mid)
    assert invite["answer"] == "declined"
    (cancel,) = await thread_invites(imap_app, imap_app.cancel_mid)
    assert cancel["calendar"] is False  # the event is gone again


async def test_an_answer_follows_the_same_time_but_not_a_rescheduled_one(imap_app, fake_hub):
    fake_hub.relay_answers[ADD] = ADDED
    await answer(imap_app)
    moved = INVITE.replace(b"20261210T100000", b"20261211T100000").replace(
        b"20261210T120000", b"20261211T120000"
    )
    later = f"INBOX|{imap_app.imap.add(raw=moved)}"
    again = f"INBOX|{imap_app.imap.add(raw=INVITE)}"  # a copy of the same time
    (invite,) = await thread_invites(imap_app, later)
    assert invite["answer"] is None  # a new time is a new question
    (invite,) = await thread_invites(imap_app, again)
    assert invite["answer"] == "accepted"
    await answer(imap_app, mid=later)  # answering the new time keeps the first answer
    (invite,) = await thread_invites(imap_app, again)
    assert invite["answer"] == "accepted"


async def test_an_event_stays_ours_when_calendar_is_down_for_a_later_answer(imap_app, fake_hub):
    fake_hub.relay_answers[ADD] = ADDED
    await answer(imap_app)
    fake_hub.relay_answers[ADD] = DOWN
    await answer(imap_app, "tentative")
    fake_hub.relay_answers["POST invites/cancel"] = (204, None)
    await answer(imap_app, "decline")
    assert fake_hub.relay_calls[-1][1] == "invites/cancel"  # still ours, so it is taken out
