"""E18, I have this: one name on a conversation of a shared mailbox, held only in Email."""

import asyncio

import pytest
from sqlalchemy import update

from omnikrux.email.models import HeaderRow
from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.helpers import minutes_ago
from tests.signin import as_person

ADDRESS = "team@northwind.example.com"
ANA, BO = as_person("email", "operator", "u-ana"), as_person("email", "operator", "u-bo")
URL = "/api/email/threads/acc_1/t1/claim"


@pytest.fixture
async def shared(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(
            account("acc_1", "microsoft", ADDRESS, people=["u-ana", "u-bo"], mine=True)
        )
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        graph.add(conversationId="t1", subject="Invoice", receivedDateTime=minutes_ago(5))
        await client.email.state.sync.sync_account("acc_1")
        client.graph, client.hub = graph, fake_hub
        yield client


async def claim_in_list(client, who):
    rows = (await client.get("/api/email/conversations", headers=who)).json()["conversations"]
    return rows[0]["claim"]


async def test_one_name_seen_by_everybody(shared):
    assert (await shared.put(URL, json={}, headers=ANA)).status_code == 200
    assert (await claim_in_list(shared, ANA))["mine"] is True
    seen = await claim_in_list(shared, BO)
    assert seen["name"] == "u-ana" and seen["mine"] is False
    thread = (await shared.get("/api/email/threads/acc_1/t1", headers=BO)).json()
    assert thread["claim"]["person_id"] == "u-ana"


async def test_two_at_once_one_wins_nothing_overwritten(shared):
    a, b = await asyncio.gather(
        shared.put(URL, json={}, headers=ANA), shared.put(URL, json={}, headers=BO)
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]
    loser = a if a.status_code == 409 else b
    winner = "u-bo" if loser is a else "u-ana"
    assert loser.json()["detail"]["claim"]["person_id"] == winner
    assert loser.json()["detail"]["message"] == f"{winner} has this now."
    assert (await claim_in_list(shared, ANA))["person_id"] == winner


async def test_taking_over_needs_the_name_it_saw(shared):
    await shared.put(URL, json={}, headers=ANA)
    plain = await shared.put(URL, json={}, headers=BO)
    assert plain.status_code == 409 and plain.json()["detail"]["code"] == "claim_taken"
    wrong = await shared.put(URL, json={"instead_of": "u-zed"}, headers=BO)
    assert wrong.status_code == 409 and (await claim_in_list(shared, BO))["person_id"] == "u-ana"
    assert (await shared.put(URL, json={"instead_of": "u-ana"}, headers=BO)).status_code == 200
    assert (await claim_in_list(shared, ANA))["person_id"] == "u-bo"
    actions = [a["action"] for a in shared.hub.audits]
    assert "mail_claim" in actions and "mail_claim_takeover" in actions
    assert "Invoice" not in str(shared.hub.audits)


async def test_give_back_only_ones_own(shared):
    await shared.put(URL, json={}, headers=ANA)
    assert (await shared.delete(URL, headers=BO)).status_code == 200
    assert (await claim_in_list(shared, BO))["person_id"] == "u-ana"
    assert (await shared.delete(URL, headers=ANA)).status_code == 200
    assert await claim_in_list(shared, BO) is None


async def test_a_person_who_lost_the_mailbox_loses_the_name(shared):
    await shared.put(URL, json={}, headers=ANA)
    shared.hub.accounts[0]["people"] = ["u-bo", "u-cy"]  # Ana's access or account is gone
    assert await claim_in_list(shared, BO) is None
    assert (await shared.put(URL, json={}, headers=BO)).status_code == 200  # free, no question
    assert (await claim_in_list(shared, BO))["mine"] is True


async def test_new_mail_and_a_move_keep_the_name(shared):
    await shared.put(URL, json={}, headers=ANA)
    shared.graph.add(conversationId="t1", subject="Re: Invoice", receivedDateTime=minutes_ago(1))
    await shared.email.state.sync.sync_account("acc_1")
    async with shared.email.state.sessionmaker() as session, session.begin():
        await session.execute(update(HeaderRow).values(folder_id="elsewhere"))
    thread = (await shared.get("/api/email/threads/acc_1/t1", headers=BO)).json()
    assert thread["claim"]["person_id"] == "u-ana"


async def test_an_unshared_mailbox_shows_and_takes_nothing(shared):
    await shared.put(URL, json={}, headers=ANA)
    shared.hub.accounts[0]["people"] = ["u-ana"]
    assert await claim_in_list(shared, ANA) is None
    refused = await shared.put(URL, json={}, headers=ANA)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_shared"
    shared.hub.accounts[0]["people"] = ["u-ana", "u-bo"]  # shared again: the name is back
    assert (await claim_in_list(shared, BO))["person_id"] == "u-ana"
    del shared.hub.accounts[0]["people"]  # an older hub does not say
    assert await claim_in_list(shared, BO) is None


async def test_a_person_without_the_mailbox_gets_the_plain_404(shared):
    shared.hub.reach["acc_1"] = {"u-ana", "u-bo"}
    cy = as_person("email", "operator", "u-cy")
    assert (await shared.put(URL, json={}, headers=cy)).status_code == 404
    missing = await shared.put("/api/email/threads/acc_1/none/claim", json={}, headers=ANA)
    assert missing.status_code == 404


async def test_a_viewer_may_take_it(shared):
    viewer = as_person("email", "viewer", "u-bo")
    assert (await shared.put(URL, json={}, headers=viewer)).status_code == 200


async def test_a_token_made_by_a_person_stands_for_that_person(shared):
    from omnikrux.security.identity import HEADER, Grant, Identity

    assert (await shared.put(URL, json={}, headers=ANA)).status_code == 200
    token = Identity(
        "token", "tok-7", "laptop", "laptop", "token", (Grant("operator", "email"),), owner="u-ana"
    )
    rows = (await shared.get("/api/email/conversations", headers={HEADER: token.encode()})).json()
    assert rows["conversations"][0]["claim"]["mine"] is True


async def _claims_after_the_mail_leaves(shared, age_days):
    from datetime import timedelta

    from sqlalchemy import select

    from omnikrux.email.models import ClaimRow

    await shared.put(URL, json={}, headers=ANA)
    async with shared.email.state.sessionmaker() as session, session.begin():
        claim = await session.scalar(select(ClaimRow))
        claim.at -= timedelta(days=age_days)
    (mid,) = shared.graph.messages
    shared.graph.delete(mid)
    await shared.email.state.sync.sync_account("acc_1")
    async with shared.email.state.sessionmaker() as session:
        return list(await session.scalars(select(ClaimRow)))


async def test_a_fresh_claim_survives_when_its_mail_leaves_the_inbox(shared):
    assert len(await _claims_after_the_mail_leaves(shared, 0)) == 1  # snoozed or archived


async def test_a_claim_older_than_90_days_without_a_mail_is_dropped(shared):
    assert not await _claims_after_the_mail_leaves(shared, 91)
