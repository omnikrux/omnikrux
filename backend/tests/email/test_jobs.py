import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from omnikrux.audit.store import LOCAL_ACTOR
from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.helpers import until
from tests.email.test_send import draft
from tests.signin import as_person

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
    answer = await app.post(f"/api/email/scheduled/{job}/send-now")
    assert answer.status_code == 200 and answer.json() == {"result": "sent"}
    assert len(app.graph.sent) == 1 and not await listed(app)


async def test_send_now_and_tick_send_once(app, clock):
    _, job = await schedule(app)
    clock.t = NINE
    jobs = app.email.state.jobs
    await asyncio.gather(jobs.send_now(job, actor=LOCAL_ACTOR), jobs.run_due())
    assert len(app.graph.sent) == 1


async def test_discard_deletes_the_draft(app):
    did, job = await schedule(app)
    answer = await app.delete(f"/api/email/scheduled/{job}")
    assert answer.status_code == 200 and answer.json() == {"result": "discarded"}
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
    fake_hub.down = False  # the list asks the hub whose accounts these are
    assert (await listed(app))[0]["state"] == "pending"
    fake_hub.down = True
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

    async def marked():  # the pass that marks it runs in the background
        rows = (await app.get("/api/email/conversations")).json()["conversations"]
        return rows[0] if rows[0]["back_at"] else None

    row = await until(marked)
    assert row["unread"]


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


@pytest.fixture
async def google_app(start_email, fake_hub, clock):
    from tests.email.fakegmail import FakeGmail

    clock.t = NINE - timedelta(hours=1)
    async with (
        FakeGmail().serving() as gmail,
        start_email(
            endpoints=Endpoints(gmail=gmail.url, gcal=gmail.url + "/calendar/v3")
        ) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "google", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("google", ADDRESS)
        client.gmail = gmail
        yield client


async def test_gmail_snooze_round_trip_leaves_only_the_inbox_label(google_app, clock):
    mid = google_app.gmail.add(labels=("INBOX",))
    await google_app.email.state.sync.sync_account("acc_1")
    answer = await google_app.post(
        "/api/email/snooze",
        json={"account_id": "acc_1", "message_ids": [mid], "until": NINE.isoformat(), "tz": "UTC"},
    )
    assert answer.status_code == 200, answer.text
    label = next(i for i, v in google_app.gmail.labels.items() if v["name"] == "Snoozed")
    assert label in google_app.gmail.messages[mid]["labelIds"]
    clock.t = NINE
    await google_app.email.state.jobs.run_due()
    labels = google_app.gmail.messages[mid]["labelIds"]
    assert "INBOX" in labels and label not in labels


async def test_a_failed_flag_step_does_not_move_the_mail_twice(app, clock, monkeypatch):
    await snoozed(app, clock)
    clock.t = NINE
    from omnikrux.email.providers.graph import GraphProvider

    real = GraphProvider.set_flags
    calls = []

    async def flaky(self, ids, **kw):
        calls.append(ids)
        if len(calls) == 1:
            raise TimeoutError
        await real(self, ids, **kw)

    monkeypatch.setattr(GraphProvider, "set_flags", flaky)
    jobs = app.email.state.jobs
    await jobs.run_due()
    await jobs.run_due()
    inbox = [m for m in app.graph.messages.values() if m["_folder"] == "f-inbox"]
    # the fake adds "-moved" to an id at each move: into Snoozed and back, once each
    assert len(inbox) == 1 and inbox[0]["id"].endswith("-moved-moved")
    assert not inbox[0]["id"].endswith("-moved-moved-moved") and inbox[0]["isRead"] is False
    async with jobs.sessions() as session:
        from sqlalchemy import select

        from omnikrux.email.models import JobRow

        assert (await session.scalars(select(JobRow))).all() == []


async def test_a_snooze_that_cannot_be_recorded_puts_the_mail_back(app, clock, monkeypatch):
    mid = app.graph.add(isRead=True)
    await app.email.state.sync.sync_account("acc_1")
    jobs = app.email.state.jobs

    async def broken(*a, **k):
        raise RuntimeError("db")

    monkeypatch.setattr(jobs, "_add", broken)
    with pytest.raises(RuntimeError):
        await jobs.snooze("acc_1", [mid], NINE, "UTC")
    assert [m["_folder"] for m in app.graph.messages.values()] == ["f-inbox"]


async def test_a_due_send_does_not_wait_for_a_slow_sync(app, clock, monkeypatch):
    await snoozed(app, clock)
    await schedule(app)
    clock.t = NINE
    release = asyncio.Event()
    sync = app.email.state.sync
    real = sync.sync_account

    async def slow(account_id):
        await release.wait()
        await real(account_id)

    monkeypatch.setattr(sync, "sync_account", slow)
    await asyncio.wait_for(app.email.state.jobs.run_due(), 5)
    assert len(app.graph.sent) == 1
    release.set()


async def test_a_mail_that_went_out_is_never_sent_again(app, clock, monkeypatch):
    await schedule(app)
    clock.t = NINE
    from omnikrux.email.providers.graph import GraphProvider

    async def broken(self, draft_id):
        raise TimeoutError

    monkeypatch.setattr(GraphProvider, "delete_draft", broken)
    jobs = app.email.state.jobs
    await jobs.run_due()
    await jobs.run_due()
    assert len(app.graph.sent) == 1 and not await listed(app)


async def test_a_send_the_server_did_not_confirm_is_never_sent_again(app, clock, monkeypatch):
    from omnikrux.mailsend import MailSendError

    await schedule(app)
    clock.t = NINE
    calls = []

    async def quiet(*args, **kwargs):
        calls.append(1)
        raise MailSendError("unsure", "The mail may have gone out.")

    monkeypatch.setattr("omnikrux.email.send.send_mail", quiet)
    jobs = app.email.state.jobs
    for _ in range(3):
        await jobs.run_due()
    assert len(calls) == 1
    (row,) = await listed(app)
    assert row.get("unsure") is True


async def test_send_now_unsure_stays_unsure(app, clock, monkeypatch):
    from omnikrux.mailsend import MailSendError

    _, job_id = await schedule(app)

    async def quiet(*args, **kwargs):
        raise MailSendError("unsure", "The mail may have gone out.")

    monkeypatch.setattr("omnikrux.email.send.send_mail", quiet)
    jobs = app.email.state.jobs
    with pytest.raises(MailSendError):
        await jobs.send_now(job_id, actor=LOCAL_ACTOR)
    assert (await listed(app))[0].get("unsure") is True
    assert (
        await jobs.send_now(job_id, actor=LOCAL_ACTOR) == "running"
    )  # unsure is busy: no second try


async def test_a_job_whose_draft_is_gone_fails_at_once(app, clock, fake_hub):
    did, _ = await schedule(app)
    app.graph.delete(did)
    clock.t = NINE
    await app.email.state.jobs.run_due()
    assert not app.graph.sent and not await listed(app)
    (notice,) = fake_hub.notices
    assert "is gone" in notice["title"]
    # only what the job asks for: the background sync makes requests of its own
    asked = lambda: [r for r in app.graph.requests if did in r[1] or r[0] == "POST"]
    calls = len(asked())
    await app.email.state.jobs.run_due()
    assert len(asked()) == calls


async def test_discard_and_send_now_say_what_happened(app, clock):
    _, job = await schedule(app)
    jobs = app.email.state.jobs
    from omnikrux.email.models import JobRow

    async with jobs.sessions() as session, session.begin():
        (await session.get(JobRow, job)).state = "running"
    answer = await app.delete(f"/api/email/scheduled/{job}")
    assert answer.json() == {"result": "running"}
    answer = await app.post(f"/api/email/scheduled/{job}/send-now")
    assert answer.json() == {"result": "running"} and not app.graph.sent
    async with jobs.sessions() as session, session.begin():
        (await session.get(JobRow, job)).state = "pending"
    assert (await app.delete(f"/api/email/scheduled/{job}")).json() == {"result": "discarded"}
    assert (await app.delete(f"/api/email/scheduled/{job}")).json() == {"result": "gone"}
    assert (await app.post(f"/api/email/scheduled/{job}/send-now")).json() == {"result": "gone"}


async def test_taking_a_mail_off_the_schedule_keeps_its_draft(app, clock):
    did, job = await schedule(app)
    answer = await app.delete(f"/api/email/scheduled/{job}?keep_draft=true")
    assert answer.json() == {"result": "unscheduled"}
    clock.t = NINE
    await app.email.state.jobs.run_due()
    assert not app.graph.sent and did in app.graph.messages and not await listed(app)


async def test_unsnoozing_by_hand_does_not_mark_the_mail_as_new(app, clock):
    app.graph.add(isRead=True)
    await snoozed(app, clock)
    await app.email.state.sync.sync_account("acc_1")
    rows = (await app.get("/api/email/conversations", params={"view": "snoozed"})).json()
    (job,) = rows["conversations"][0]["wake_jobs"]
    assert (await app.delete(f"/api/email/snooze/{job}")).status_code == 204
    inbox = [m for m in app.graph.messages.values() if m["_folder"] == "f-inbox"]
    assert len(inbox) == 2 and all(m["isRead"] for m in inbox)


async def change_time(client, job, at, tz="UTC"):
    return await client.put(
        f"/api/email/scheduled/{job}", json={"due_at": at.isoformat(), "tz": tz}
    )


async def test_change_time_moves_the_job_and_sends_once_at_the_new_time(app, clock):
    did, job = await schedule(app)
    later = NINE + timedelta(hours=3)
    assert (await change_time(app, job, later)).json() == {"result": "changed"}
    (row,) = await listed(app)
    assert row["id"] == job and row["draft_id"] == did and row["due_at"].startswith("2026-12-10T12")
    clock.t = NINE
    await app.email.state.jobs.run_due()
    assert not app.graph.sent
    clock.t = later
    await app.email.state.jobs.run_due()
    await app.email.state.jobs.run_due()
    assert len(app.graph.sent) == 1 and not await listed(app)


async def test_change_time_brings_a_missed_mail_back_to_waiting(app, clock):
    _, job = await schedule(app)
    clock.t = NINE + timedelta(hours=2)
    await app.email.state.jobs.run_due()
    (row,) = await listed(app)
    assert row["state"] == "missed" and row["reason"]
    assert (await change_time(app, job, clock.t + timedelta(hours=1))).status_code == 200
    (row,) = await listed(app)
    assert row["state"] == "pending" and "reason" not in row


async def test_change_time_refuses_the_past_and_a_mail_being_sent(app, clock):
    _, job = await schedule(app)
    refused = await change_time(app, job, NINE - timedelta(hours=2))
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "time_in_past"
    await app.email.state.jobs._set(job, "sending")
    answer = await change_time(app, job, NINE + timedelta(hours=1))
    assert answer.json() == {"result": "running"}
    assert (await change_time(app, 9999, NINE + timedelta(hours=1))).json() == {"result": "gone"}


async def test_change_time_at_the_moment_it_is_due_never_gives_two_mails(app, clock):
    for _ in range(5):
        _ = await schedule(app)
    clock.t = NINE
    later = NINE + timedelta(hours=2)
    jobs = app.email.state.jobs
    await asyncio.gather(
        jobs.run_due(),
        *[change_time(app, j["id"], later) for j in await listed(app)],
        jobs.run_due(),
    )
    clock.t = later
    await jobs.run_due()
    await jobs.run_due()
    assert len(app.graph.sent) == 5 and not await listed(app)  # one mail for each job


async def test_scheduling_changing_and_discarding_are_audited_without_content(app, fake_hub):
    _, job = await schedule(app, body="Secret body")
    await change_time(app, job, NINE + timedelta(hours=3))
    assert (await app.delete(f"/api/email/scheduled/{job}")).json() == {"result": "discarded"}
    records = [r for r in fake_hub.audits if r["action"].startswith("mail_schedule")]
    assert [r["action"] for r in records] == [
        "mail_schedule",
        "mail_schedule_change",
        "mail_schedule_discard",
    ]
    assert all(r["name"] is None and r["details"]["recipients"] >= 1 for r in records)
    assert "Secret subject" not in str(records)  # the subject is never recorded
    assert all(r["details"]["account"] == ADDRESS for r in records)
    assert "a@example.com" not in str(records) and "b@example.com" not in str(
        [r["details"] for r in records]
    )
    assert all(o[1]["outcome"] == "succeeded" for o in fake_hub.audit_finishes[-3:])


async def test_taking_a_mail_off_the_schedule_is_audited(app, fake_hub):
    _, job = await schedule(app)
    answer = await app.delete(f"/api/email/scheduled/{job}", params={"keep_draft": "true"})
    assert answer.json() == {"result": "unscheduled"}
    (record,) = [r for r in fake_hub.audits if r["action"] == "mail_schedule_discard"]
    assert record["name"] is None and record["details"]["draft_kept"] is True
    assert "Secret subject" not in str(record)
    assert fake_hub.audit_finishes[-1][1]["outcome"] == "succeeded"


async def force_state(app, job, state, note=None):
    from omnikrux.email.models import JobRow

    async with app.email.state.jobs.sessions() as session, session.begin():
        row = await session.get(JobRow, job)
        row.state = state
        if note is not None:
            row.note = note


async def test_a_failed_mail_stays_failed_when_try_again_fails(app, clock, monkeypatch):
    _, job = await schedule(app)
    await force_state(app, job, "failed")

    async def boom(*args, **kwargs):
        raise RuntimeError("no server")

    monkeypatch.setattr("omnikrux.email.jobs.send_draft", boom)
    with pytest.raises(RuntimeError):
        await app.email.state.jobs.send_now(job, actor=LOCAL_ACTOR)
    assert (await listed(app))[0]["state"] == "failed"


async def test_an_old_reason_never_shows_again_after_a_new_time_or_a_later_miss(app, clock):
    _, job = await schedule(app)
    jobs = app.email.state.jobs
    await jobs._set(job, "missed", "It has no recipient.")
    assert (await listed(app))[0]["reason"] == "It has no recipient."
    assert (await change_time(app, job, NINE + timedelta(hours=1))).json() == {"result": "changed"}
    await jobs._set(job, "missed")
    assert "more than an hour late" in (await listed(app))[0]["reason"]


async def test_a_mail_that_may_have_gone_out_can_be_cleared_but_never_sent(app, clock):
    _, job = await schedule(app)
    await force_state(app, job, "unsure")
    row = (await listed(app))[0]
    assert row["state"] == "missed" and row["unsure"] is True
    answer = await app.post(f"/api/email/scheduled/{job}/send-now")
    assert answer.json() == {"result": "running"}
    assert (await change_time(app, job, NINE + timedelta(hours=1))).json() == {"result": "running"}
    assert not app.graph.sent
    assert (await app.delete(f"/api/email/scheduled/{job}?keep_draft=true")).json() == {
        "result": "unscheduled"
    }
    _, other = await schedule(app)
    await force_state(app, other, "unsure")
    assert (await app.delete(f"/api/email/scheduled/{other}")).json() == {"result": "discarded"}
    assert not await listed(app) and not app.graph.sent


async def test_a_busy_job_that_frees_up_during_send_now_ends_pending(app, clock, monkeypatch):
    from omnikrux.email.send import SendBusy

    _, job = await schedule(app)
    jobs = app.email.state.jobs
    await force_state(app, job, "running")  # the tick holds it when send_now looks
    claim = jobs._claim

    async def freed(job_id, *args, **kwargs):
        await force_state(app, job, "pending")  # the tick failed and put it back before the claim
        return await claim(job_id, *args, **kwargs)

    async def busy(*args, **kwargs):
        raise SendBusy

    monkeypatch.setattr(jobs, "_claim", freed)
    monkeypatch.setattr("omnikrux.email.jobs.send_draft", busy)
    assert await jobs.send_now(job, actor=LOCAL_ACTOR) == "running"
    assert (await listed(app))[0]["state"] == "pending"


async def test_a_failure_after_unsure_never_puts_the_job_back(app, clock, monkeypatch):
    from omnikrux.mailsend import MailSendError

    await schedule(app)
    clock.t = NINE
    calls = []

    async def quiet(*args, **kwargs):
        calls.append(1)
        raise MailSendError("unsure", "The mail may have gone out.")

    async def broken(*args, **kwargs):
        raise RuntimeError("hub notice failed")

    monkeypatch.setattr("omnikrux.email.send.send_mail", quiet)
    jobs = app.email.state.jobs
    monkeypatch.setattr(jobs, "_say", broken)
    for _ in range(3):
        await jobs.run_due()
    assert len(calls) == 1
    assert (await listed(app))[0].get("unsure") is True


async def test_send_now_is_recorded_under_the_person(app, fake_hub):
    _, job_id = await schedule(app)
    answer = await app.post(f"/api/email/scheduled/{job_id}/send-now", headers=as_person("email"))
    assert answer.json() == {"result": "sent"}, answer.text
    (record,) = [r for r in fake_hub.audits if r["action"] == "mail_send"]
    assert record["actor"] == "u-ada"


async def test_a_mail_being_discarded_is_not_sent_meanwhile(app, clock, monkeypatch):
    _, job_id = await schedule(app)
    from omnikrux.email.providers.graph import GraphProvider

    started, release = asyncio.Event(), asyncio.Event()
    real = GraphProvider.delete_draft

    async def slow(self, draft_id):
        started.set()
        await release.wait()
        return await real(self, draft_id)

    monkeypatch.setattr(GraphProvider, "delete_draft", slow)
    jobs = app.email.state.jobs
    task = asyncio.create_task(jobs.discard(job_id))
    await asyncio.wait_for(started.wait(), 5)
    clock.t = NINE
    await jobs.run_due()
    assert not app.graph.sent
    release.set()
    assert await task == "discarded"
    assert not app.graph.sent


async def test_a_failed_discard_puts_the_job_back(app, monkeypatch):
    _, job_id = await schedule(app)
    from omnikrux.email.providers import ProviderError
    from omnikrux.email.providers.graph import GraphProvider

    async def broken(self, draft_id):
        raise ProviderError("unreachable", "down")

    monkeypatch.setattr(GraphProvider, "delete_draft", broken)
    with pytest.raises(ProviderError):
        await app.email.state.jobs.discard(job_id)
    assert len(await listed(app)) == 1
