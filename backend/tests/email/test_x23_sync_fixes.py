# ruff: noqa: F811
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from omnikrux.email.models import FolderRow, HeaderRow, JobRow
from omnikrux.email.providers import ProviderError
from tests.email.fakehub import account
from tests.email.test_gmail import gmail  # noqa: F401 (fixture)
from tests.email.test_graph import graph  # noqa: F401 (fixture)
from tests.email.test_jobs import NINE, app, snoozed  # noqa: F401 (fixtures)

# Graph and Gmail providers


async def test_a_batched_move_reports_the_mails_that_moved(graph):
    inbox, snooze = None, None
    for f in await graph.provider.folders():
        inbox = f if f.role == "inbox" else inbox
    snooze = await graph.provider.ensure_folder("snoozed")
    mid = graph.add()
    moved = await graph.provider.move([mid, "ghost"], snooze)
    assert len(moved) == 1
    with pytest.raises(ProviderError) as error:
        await graph.provider.move(["ghost"], inbox)
    assert error.value.code == "not_found"


async def test_a_not_found_drops_the_kept_folder_list(graph):
    from omnikrux.email.providers import graph as module

    await graph.provider.folders()
    assert module._folders
    inbox = next(f for f in await graph.provider.folders() if f.role == "inbox")
    graph.fail_with = 404
    with pytest.raises(ProviderError):
        await graph.provider.changes(inbox, None)
    assert not module._folders


async def test_a_big_graph_backlog_saves_its_place_in_steps(graph, monkeypatch):
    from omnikrux.email.providers import graph as module

    monkeypatch.setattr(module, "MAX_PAGES", 1)
    graph.page_size = 2
    for _ in range(5):
        graph.add()
    inbox = next(f for f in await graph.provider.folders() if f.role == "inbox")
    step = await graph.provider.changes(inbox, None)
    assert step.more and step.cursor


async def test_gmail_history_goes_on_from_the_last_record_read(gmail, monkeypatch):
    from omnikrux.email.providers import gmail as module

    monkeypatch.setattr(module, "HISTORY_PAGES", 2)
    inbox = gmail.folders["INBOX"]
    first = await gmail.provider.changes(inbox, None)
    gmail.history_page = 1
    for _ in range(5):
        gmail.add()
    step = await gmail.provider.changes(inbox, first.cursor)
    assert step.more and step.cursor == str(int(first.cursor) + 2)  # not the mailbox's id
    last = await gmail.provider.changes(inbox, str(int(first.cursor) + 4))
    assert not last.more and last.cursor == str(gmail.history_id)


async def test_gmail_inbox_move_takes_trash_off_and_keeps_unread_as_it_was(gmail):
    mid = gmail.add(labels=("TRASH",))
    await gmail.provider.move([mid], gmail.folders["INBOX"])
    assert gmail.messages[mid]["labelIds"] == ["INBOX"]


# Jobs


async def job_rows(app):
    async with app.email.state.sessionmaker() as session:
        return (await session.scalars(select(JobRow))).all()


async def test_a_snooze_keeps_jobs_for_the_mails_that_moved(app, clock):
    mid = app.graph.add(isRead=True)
    await app.email.state.sync.sync_account("acc_1")
    count = len(await app.email.state.jobs.snooze("acc_1", [mid, "ghost"], NINE, "UTC"))
    assert count == 1 and len(await job_rows(app)) == 1


async def test_a_partly_snoozed_batch_says_so_and_keeps_the_jobs_it_made(app, clock):
    from omnikrux.email.providers import ProviderError

    first = app.graph.add(isRead=True)
    stuck = app.graph.add(isRead=True)
    await app.email.state.sync.sync_account("acc_1")
    app.graph.fail_ids.add(stuck)
    with pytest.raises(ProviderError) as caught:
        await app.email.state.jobs.snooze("acc_1", [first, stuck], NINE, "UTC")
    assert caught.value.code == "partly_moved" and len(await job_rows(app)) == 1


async def test_the_mail_goes_back_before_its_jobs_are_deleted(app, clock, monkeypatch):
    mid = app.graph.add(isRead=True)
    await app.email.state.sync.sync_account("acc_1")
    jobs = app.email.state.jobs

    async def broken(*a, **k):
        raise RuntimeError("db")

    def boom(*a, **k):
        raise RuntimeError("db")

    monkeypatch.setattr(jobs, "_add", broken)
    monkeypatch.setattr("omnikrux.email.jobs.delete", boom)
    with pytest.raises(RuntimeError):
        await jobs.snooze("acc_1", [mid], NINE, "UTC")
    assert [m["_folder"] for m in app.graph.messages.values()] == ["f-inbox"]


async def test_a_retry_uses_the_new_id_the_first_try_made(app, clock, monkeypatch):
    await snoozed(app, clock)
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
    job = (await job_rows(app))[0]
    with pytest.raises(TimeoutError):
        await jobs._bring_back(job)
    await jobs._bring_back(job)  # the same object: it must not move the old id again
    assert [m["_folder"] for m in app.graph.messages.values()] == ["f-inbox"]


async def test_closing_the_jobs_stops_the_work_after_a_job_too(app):
    jobs = app.email.state.jobs
    task = asyncio.create_task(asyncio.sleep(60))
    jobs._later.add(task)
    await jobs.close()
    assert task.cancelled()


# The list


async def seed_threads(client, count, values):
    async with client.email.state.sessionmaker() as session, session.begin():
        session.add(
            FolderRow(
                account_id="acc_1", folder_id="inbox", name="Inbox", role="inbox", parent=None
            )
        )
        base = datetime(2026, 12, 1, 9, 0, 0)
        session.add_all(
            HeaderRow(
                account_id="acc_1", folder_id="inbox", message_id=f"m{n}", thread_id=f"t{n}",
                from_name="a", from_addr="a@x", to_count=1, subject="s",
                sent_at=base + timedelta(microseconds=n), unread=True, flagged=False,
                has_attachment=False, invite=False, labels=[], **values(n),
            )
            for n in range(count)
        )  # fmt: skip


async def all_pages(client):
    seen, params = [], {}
    for _ in range(5):
        page = (await client.get("/api/email/conversations", params=params)).json()
        seen += [c["thread_id"] for c in page["conversations"]]
        if not page["next"]:
            break
        params = {"before": page["next"]}
    return seen


@pytest.fixture
async def listed(start_email, fake_hub):
    async with start_email() as client:
        fake_hub.accounts.append(account("acc_1", "microsoft", "ops@northwind.example.com"))
        yield client


async def test_threads_sharing_a_second_are_all_reachable(listed):
    await seed_threads(listed, 120, values=lambda n: {})
    seen = await all_pages(listed)
    assert len(seen) == 120 == len(set(seen))


async def test_old_brought_back_marks_do_not_trap_the_first_page(listed):
    old = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=3)
    await seed_threads(listed, 70, values=lambda n: {"back_at": old} if n < 60 else {})
    seen = await all_pages(listed)
    assert len(seen) == 70 == len(set(seen))
    first = (await listed.get("/api/email/conversations")).json()["conversations"]
    assert not any(c["back_from_snooze"] for c in first)
