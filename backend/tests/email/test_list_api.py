from datetime import UTC, datetime

import pytest
from sqlalchemy import update

from omnikrux.email.models import HeaderRow
from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.helpers import minutes_ago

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


async def test_conversations_group_threads_and_page(graph_app):
    n = 0
    for thread, size in [("big", 3), ("t2", 2), ("t3", 2), ("t4", 2)] + [
        (f"s{i}", 1) for i in range(51)
    ]:
        for _ in range(size):
            n += 1
            graph_app.graph.add(conversationId=thread, receivedDateTime=minutes_ago(n))
    assert n == 60
    await graph_app.email.state.sync.sync_account("acc_1")
    first = (await graph_app.get("/api/email/conversations")).json()
    assert len(first["conversations"]) == 50 and first["next"]
    assert next(c for c in first["conversations"] if c["thread_id"] == "big")["count"] == 3
    second = (
        await graph_app.get("/api/email/conversations", params={"before": first["next"]})
    ).json()
    assert len(second["conversations"]) == 5 and second["next"] is None
    seen = {c["thread_id"] for c in first["conversations"] + second["conversations"]}
    assert len(seen) == 55


async def test_back_from_snooze_sorts_first(graph_app):
    graph_app.graph.add(receivedDateTime=minutes_ago(1))
    old = graph_app.graph.add(receivedDateTime=minutes_ago(500))
    sync = graph_app.email.state.sync
    await sync.sync_account("acc_1")
    async with graph_app.email.state.sessionmaker() as session, session.begin():
        await session.execute(
            update(HeaderRow).where(HeaderRow.message_id == old).values(back_at=datetime.now(UTC))
        )
    rows = (await graph_app.get("/api/email/conversations")).json()["conversations"]
    assert rows[0]["message_ids"] == [old] and rows[0]["back_from_snooze"]
    assert not rows[1]["back_from_snooze"]


async def test_refresh_answers_202(graph_app):
    assert (await graph_app.post("/api/email/accounts/acc_1/refresh")).status_code == 202
