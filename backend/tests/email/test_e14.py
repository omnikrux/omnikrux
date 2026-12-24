"""Fixes from the 2026-12 review and audits (E14)."""
# ruff: noqa: F811

import asyncio

import pytest
from sqlalchemy import select

from omnikrux.email import compose, mail
from omnikrux.email.invites import ical_reply
from omnikrux.email.models import JobRow
from omnikrux.email.providers import Endpoints, ProviderError
from omnikrux.email.providers.gmail import GmailProvider
from omnikrux.email.providers.graph import GraphProvider
from omnikrux.email.providers.imap import ImapProvider
from omnikrux.email.search import parse_query
from tests.email.test_drafts import attached
from tests.email.test_imap import imap  # noqa: F401
from tests.email.test_jobs import NINE, app, google_app, schedule, snoozed  # noqa: F401
from tests.email.test_send import draft, graph_app  # noqa: F401


async def job_rows(client):
    async with client.email.state.jobs.sessions() as session:
        return (await session.scalars(select(JobRow))).all()


async def test_a_throttled_read_of_the_old_draft_keeps_it_and_its_files(graph_app, monkeypatch):
    first = await graph_app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1", "to": "a@example.com", "body": "Hi"},
        files=[("files", ("a.txt", b"one", "text/plain"))],
    )
    did = first.json()["draft_id"]

    async def throttled(self, draft_id):
        raise ProviderError("throttled")

    monkeypatch.setattr(GraphProvider, "draft", throttled)
    again = await graph_app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1", "draft_id": did, "body": "Hi again", "keep": ["a.txt"]},
    )
    assert again.status_code == 503
    assert did in graph_app.graph.messages and attached(graph_app) == ["a.txt"]


async def test_a_reopened_gmail_draft_is_saved_under_its_draft_id(gmail_provider):
    fake, provider = gmail_provider
    first = compose.build_message(
        compose.DraftIn("a@example.com", "", "", "One", "x"),
        from_addr="ops@northwind.example.com",
        signature=None,
        original=None,
        mode="new",
        uploads=[],
    )
    draft_id = await provider.save_draft(first, None)
    reopened = f"m-{draft_id}"  # the Drafts view lists the message, not the draft
    await provider.save_draft(first, reopened)
    assert list(fake.drafts) == [draft_id]
    assert await provider.draft(reopened) == fake.drafts[draft_id]
    await provider.delete_draft(reopened)
    assert not fake.drafts


@pytest.fixture
async def gmail_provider():
    import aiohttp

    from tests.email.fakegmail import FakeGmail
    from tests.email.fakehub import oauth_creds

    async with FakeGmail().serving() as fake, aiohttp.ClientSession() as session:
        endpoints = Endpoints(gmail=fake.url, gcal=fake.url + "/calendar/v3")
        creds = oauth_creds("google", "ops@northwind.example.com")
        yield fake, GmailProvider(creds, endpoints, session, calendar_token="cal-google")


async def test_resaving_a_scheduled_draft_keeps_the_job_pointing_at_it(app, clock):
    did, job = await schedule(app)
    again = await app.post(
        "/api/email/drafts",
        data={"account_id": "acc_1", "draft_id": did, "to": "a@example.com", "body": "New"},
    )
    new = again.json()["draft_id"]
    assert new != did
    (row,) = await job_rows(app)
    assert row.id == job and row.message_id == new
    clock.t = NINE
    await app.email.state.jobs.run_due()
    assert len(app.graph.sent) == 1


async def test_a_draft_being_sent_is_not_resaved(app):
    did, job = await schedule(app)
    jobs = app.email.state.jobs
    async with jobs.sessions() as session, session.begin():
        (await session.get(JobRow, job)).state = "sending"
    again = await app.post(
        "/api/email/drafts", data={"account_id": "acc_1", "draft_id": did, "body": "New"}
    )
    assert again.status_code == 409


async def test_deleting_a_snoozed_mail_cancels_its_wake_up(app, clock):
    await snoozed(app, clock)
    (row,) = await job_rows(app)
    answer = await app.post(
        "/api/email/messages/actions",
        json={"account_id": "acc_1", "message_ids": [row.message_id], "action": "trash"},
    )
    assert answer.status_code == 200, answer.text
    assert await job_rows(app) == []


async def test_an_unexpected_error_gives_up_after_five_ticks(app, clock, fake_hub, monkeypatch):
    await schedule(app)
    clock.t = NINE

    async def broken(*args, **kw):
        raise KeyError("boom")

    jobs = app.email.state.jobs
    monkeypatch.setattr(jobs, "_run_send", broken)  # fails before the mail goes out
    for _ in range(4):
        await jobs.run_due()
        assert (await job_rows(app))[0].state == "pending"
    await jobs.run_due()
    assert (await job_rows(app))[0].state == "failed"
    assert len(fake_hub.notices) == 1


async def test_a_job_sending_at_restart_is_not_sent_again_blind(app, clock, fake_hub):
    _, job = await schedule(app)
    clock.t = NINE
    jobs = app.email.state.jobs
    async with jobs.sessions() as session, session.begin():
        (await session.get(JobRow, job)).state = "sending"
    await jobs.start()
    try:
        assert not app.graph.sent
        assert (await job_rows(app))[0].state == "unsure"
        assert "Check your Sent folder" in fake_hub.notices[-1]["title"]
    finally:
        await jobs.close()


async def test_an_action_on_too_many_ids_is_refused(app):
    answer = await app.post(
        "/api/email/messages/actions",
        json={
            "account_id": "acc_1",
            "message_ids": [f"m{i}" for i in range(5001)],
            "action": "read",
        },
    )
    assert answer.status_code == 422


async def test_update_cache_handles_40000_ids(app):
    ids = [f"m{i}" for i in range(40000)]
    await mail.update_cache(app.email.state.sessionmaker, "acc_1", ids, unread=False)


async def test_conversations_of_an_unknown_account_answer_404(app):
    answer = await app.get("/api/email/conversations", params={"account": "nope"})
    assert answer.status_code == 404


def test_an_encoded_line_break_in_a_subject_does_not_break_reply():
    assert compose.once("Re:", "Hello\r\nBcc: x@y.z") == "Re: Hello Bcc: x@y.z"


def test_the_ical_reply_to_a_bad_sequence_is_a_value_error():
    ics = (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nUID:u1\r\nSEQUENCE:abc\r\n"
        "DTSTART:20261210T100000Z\r\nSUMMARY:x\r\nORGANIZER:mailto:o@example.com\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    with pytest.raises(ValueError):
        ical_reply(ics.encode(), "ops@northwind.example.com", "accept")


def test_a_text_mail_with_many_dash_lines_is_shown():
    raw = b"Subject: x\r\nContent-Type: text/plain\r\n\r\n" + b"--\r\n" * 2000
    assert mail.parse(raw).get_content().count("--") == 2000


def test_keywords_ignore_case_and_whole_words():
    assert parse_query("From:alice").from_ == "alice"
    query = parse_query("has:attachments")
    assert not query.has_attachment and query.text == "has:attachments"
    assert parse_query('subject:""').text == 'subject:""'


async def test_move_splits_a_long_uid_set(imap):
    imap.max_line = 1000
    uids = [imap.add() for _ in range(1500)]
    for uid in uids[::2]:  # scattered: the ranges cannot shrink the set
        imap.boxes["INBOX"].msgs[uid]
    found = {f.folder_id: f for f in await imap.provider.folders()}
    ids = [f"INBOX|{u}" for u in uids[::2]]
    new = await imap.provider.move(ids, found["Sent"])
    assert len(new) == len(ids) and len(imap.boxes["Sent"].msgs) == len(ids)
    await imap.provider.delete_forever(new)
    assert not imap.boxes["Sent"].msgs


async def test_flag_pass_on_a_large_folder_is_bounded(imap, monkeypatch):
    monkeypatch.setattr("omnikrux.email.providers.imap.FLAG_WINDOW", 50)
    for _ in range(200):
        imap.add()
    inbox = {f.folder_id: f for f in await imap.provider.folders()}["INBOX"]
    first = await imap.provider.changes(inbox, None)
    known = {h.message_id: (h.unread, h.flagged) for h in first.upserts}
    imap.commands.clear()
    second = await imap.provider.changes(inbox, first.cursor, known)
    assert second.removed == []
    fetched = [c for c in imap.commands if c == "UID FETCH"]
    assert len(fetched) == 1  # the newest 50 only: one short command


async def test_idle_does_not_reselect_while_nothing_happens(imap, monkeypatch):
    monkeypatch.setattr("omnikrux.email.providers.imap.WATCH", 0.05)
    inbox = {f.folder_id: f for f in await imap.provider.folders()}["INBOX"]
    stream = imap.provider.idle(inbox)
    waiting = asyncio.create_task(anext(stream))
    await asyncio.sleep(1.0)
    selects = imap.commands.count("SELECT")
    imap.add()
    await asyncio.wait_for(waiting, 5)  # a push ends the wait at once
    await stream.aclose()
    assert selects <= 8  # waiting every 0.05 s would select about 20 times


async def test_a_gmail_draft_is_read_by_its_draft_id(gmail_provider):
    fake, provider = gmail_provider
    message = compose.build_message(
        compose.DraftIn("a@example.com", "", "", "One", "x"),
        from_addr="ops@northwind.example.com",
        signature=None,
        original=None,
        mode="new",
        uploads=[],
    )
    draft_id = await provider.save_draft(message, None)
    assert await provider.raw(draft_id) == fake.drafts[draft_id]


async def test_a_partly_failed_move_says_what_moved(imap, monkeypatch):
    inbox_uid = imap.add()
    sent_uid = imap.add(folder="Sent")
    found = {f.folder_id: f for f in await imap.provider.folders()}
    real = ImapProvider._enter

    async def refuses_sent(self, conn, folder):
        if folder == "Sent":
            raise ProviderError("rejected")
        await real(self, conn, folder)

    monkeypatch.setattr(ImapProvider, "_enter", refuses_sent)
    ids = [f"INBOX|{inbox_uid}", f"Sent|{sent_uid}"]
    with pytest.raises(ProviderError) as error:
        await imap.provider.move(ids, found["Archive"] if "Archive" in found else found["Drafts"])
    assert error.value.moved == [f"INBOX|{inbox_uid}"]


async def test_resaving_the_draft_of_a_failed_or_unsure_job_keeps_the_job_pointing_at_it(app):
    for state in ("failed", "unsure", "missed"):
        did, job = await schedule(app)
        jobs = app.email.state.jobs
        async with jobs.sessions() as session, session.begin():
            (await session.get(JobRow, job)).state = state
        again = await app.post(
            "/api/email/drafts",
            data={"account_id": "acc_1", "draft_id": did, "to": "a@example.com", "body": "New"},
        )
        new = again.json()["draft_id"]
        assert new != did
        row = next(r for r in await job_rows(app) if r.id == job)
        assert row.message_id == new
        await app.email.state.jobs.unschedule(job)
