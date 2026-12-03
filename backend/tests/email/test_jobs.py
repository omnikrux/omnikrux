import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.helpers import until
from tests.email.test_send import draft

ADDRESS = "ops@northwind.example.com"
NINE = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)


@pytest.fixture
async def app(start_email, fake_hub, clock):
    clock.t = NINE - timedelta(hours=1)
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        client.graph = graph
        yield client


async def schedule(client, at=NINE, tz="UTC", **fields):
    did = await draft(client, **fields)
    answer = await client.post(
        "/api/email/scheduled",
        json={"account_id": "acc_1", "draft_id": did, "due_at": at.isoformat(), "tz": tz},
    )
    assert answer.status_code == 200, answer.text
    return did, answer.json()["id"]


async def listed(client):
    return (await client.get("/api/email/scheduled")).json()["jobs"]


async def test_send_later_on_time(app, clock):
    await schedule(app)
    await app.email.state.jobs.run_due()
    assert not app.graph.sent
    clock.t = NINE
    await app.email.state.jobs.run_due()
    assert len(app.graph.sent) == 1 and not await listed(app)


async def test_send_later_late_40_minutes_sends_and_says_late(app, clock, fake_hub):
    await schedule(app)
    clock.t = NINE + timedelta(minutes=40)
    await app.email.state.jobs.run_due()
    assert len(app.graph.sent) == 1
    (notice,) = fake_hub.notices
    assert notice["title"] == f"Sent late: a scheduled mail from {ADDRESS}, due at 09:00"
    assert notice["late"] is True


async def test_send_later_late_61_minutes_not_sent(app, clock, fake_hub):
    did, _ = await schedule(app)
    clock.t = NINE + timedelta(minutes=61)
    await app.email.state.jobs.run_due()
    assert not app.graph.sent and did in app.graph.messages
    assert (await listed(app))[0]["state"] == "missed"
    (notice,) = fake_hub.notices
    assert notice["title"] == "Not sent: it was due at 09:00" and notice["level"] == "warning"


async def test_send_now_after_missed_sends(app, clock):
    _, job = await schedule(app)
    clock.t = NINE + timedelta(hours=2)
    await app.email.state.jobs.run_due()
    assert (await app.post(f"/api/email/scheduled/{job}/send-now")).status_code == 204
    assert len(app.graph.sent) == 1 and not await listed(app)


async def test_send_now_and_tick_send_once(app, clock):
    _, job = await schedule(app)
    clock.t = NINE
    jobs = app.email.state.jobs
    await asyncio.gather(jobs.send_now(job), jobs.run_due())
    assert len(app.graph.sent) == 1


async def test_discard_deletes_the_draft(app):
    did, job = await schedule(app)
    assert (await app.delete(f"/api/email/scheduled/{job}")).status_code == 204
    assert did not in app.graph.messages and not await listed(app)


async def test_due_time_survives_restart_and_dst(start_email, fake_hub, clock):
    clock.t = datetime(2027, 3, 28, 5, 0, tzinfo=UTC)
    async with FakeGraph().serving() as graph:
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        endpoints = Endpoints(graph=graph.url)
        async with start_email(endpoints=endpoints) as first:
            await schedule(first, datetime(2027, 3, 28, 9, 0), "Europe/Berlin")
        clock.t = datetime(2027, 3, 28, 8, 30, tzinfo=UTC)  # 10:30 in Berlin
        async with start_email(endpoints=endpoints) as second:
            assert not graph.sent
            assert (await listed(second))[0]["state"] == "missed"
    assert fake_hub.notices[-1]["title"] == "Not sent: it was due at 09:00"


async def test_hub_down_at_due_keeps_trying_then_missed(app, clock, fake_hub):
    await schedule(app)
    jobs = app.email.state.jobs
    fake_hub.down = True
    clock.t = NINE
    await jobs.run_due()
    clock.t = NINE + timedelta(minutes=30)
    await jobs.run_due()
    assert (await listed(app))[0]["state"] == "pending"
    clock.t = NINE + timedelta(minutes=61)
    await jobs.run_due()
    fake_hub.down = False
    assert not app.graph.sent and (await listed(app))[0]["state"] == "missed"


async def snoozed(app, clock):
    mid = app.graph.add(isRead=True)
    await app.email.state.sync.sync_account("acc_1")
    answer = await app.post(
        "/api/email/snooze",
        json={
            "account_id": "acc_1",
            "message_ids": [mid],
            "until": (NINE).isoformat(),
            "tz": "UTC",
        },
    )
    assert answer.status_code == 200, answer.text
    return mid


async def test_snooze_moves_and_returns_unread_on_top(app, clock):
    old = app.graph.add(isRead=True)
    await snoozed(app, clock)
    assert all(m["_folder"] != "f-inbox" or m["id"] == old for m in app.graph.messages.values())
    clock.t = NINE
    await app.email.state.jobs.run_due()
    inbox = [m for m in app.graph.messages.values() if m["_folder"] == "f-inbox"]
    back = [m for m in inbox if m["id"] != old]
    assert len(back) == 1 and back[0]["isRead"] is False
    rows = (await app.get("/api/email/conversations")).json()["conversations"]
    assert rows[0]["back_at"] and rows[0]["unread"]


async def test_snooze_return_failure_notifies(app, clock, fake_hub):
    await snoozed(app, clock)
    app.graph.fail_with = 403
    clock.t = NINE
    await app.email.state.jobs.run_due()
    (notice,) = fake_hub.notices
    assert notice["title"] == (
        f"Could not bring back a snoozed mail for {ADDRESS}. Open Email to try again."
    )
    assert notice["link"] == "/email?view=snoozed" and notice["level"] == "warning"


async def test_forget_drops_jobs_and_notifies(app, fake_hub):
    await schedule(app)
    await schedule(app)
    assert (await app.post("/internal/accounts/acc_1/forget")).status_code == 204

    async def said():
        return fake_hub.notices

    (notice,) = await until(said)
    assert notice["title"] == "Removed with the account: 2 scheduled mails"
    assert not await listed(app)


async def test_past_time_refused(app, clock):
    did = await draft(app)
    answer = await app.post(
        "/api/email/scheduled",
        json={
            "account_id": "acc_1",
            "draft_id": did,
            "due_at": (clock.t - timedelta(minutes=1)).isoformat(),
            "tz": "UTC",
        },
    )
    assert answer.status_code == 422
    assert answer.json()["detail"] == {
        "code": "time_in_past",
        "message": "Pick a time in the future.",
    }


async def test_a_snoozed_conversation_says_when_it_comes_back(app, clock):
    await snoozed(app, clock)
    await app.email.state.sync.sync_account("acc_1")
    rows = (await app.get("/api/email/conversations", params={"view": "snoozed"})).json()
    assert [c["wake_at"] for c in rows["conversations"]] == [
        NINE.isoformat().replace("+00:00", "Z")
    ]
