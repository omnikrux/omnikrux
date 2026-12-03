import asyncio
import time

import pytest
from sqlalchemy import func, select

from omnikrux.email.models import HeaderRow, SyncRow
from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds, password_creds
from tests.email.fakeimap import FakeImap
from tests.email.helpers import header_count, until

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
        client.sync = client.email.state.sync
        yield client


async def test_first_sync_fills_headers_only(graph_app):
    graph_app.graph.add()
    graph_app.graph.add()
    await graph_app.sync.sync_account("acc_1")
    assert await header_count(graph_app) == 2
    assert not {c.name for c in HeaderRow.__table__.columns} & {"body", "snippet", "preview"}
    assert not any("body" in path.lower() for _, path in graph_app.graph.requests)


async def test_status_updated_and_stale(graph_app, clock):
    await graph_app.sync.sync_account("acc_1")
    status = graph_app.sync.status("acc_1")
    assert status.updated_at == clock.t and not status.stale and status.problem is None
    graph_app.graph.fail_with = 503
    clock.advance(seconds=181)
    await graph_app.sync.sync_account("acc_1")
    status = graph_app.sync.status("acc_1")
    assert status.stale and status.problem is None  # a short drop is retried, not shown
    clock.advance(seconds=121)
    await graph_app.sync.sync_account("acc_1")
    status = graph_app.sync.status("acc_1")
    assert status.stale and status.problem["code"] == "provider_unreachable"


async def test_expired_account_hides_rows(graph_app, fake_hub):
    graph_app.graph.add()
    await graph_app.sync.sync_account("acc_1")
    assert (await graph_app.get("/api/email/conversations")).json()["conversations"]
    message = "Microsoft sign-in for ops expired. Sign in again in Settings."
    fake_hub.accounts[0]["state"] = "sign_in_expired"
    fake_hub.credentials["acc_1"] = (409, {"code": "sign_in_expired", "message": message})
    graph_app.email.state.accounts.drop("acc_1")
    await graph_app.sync.sync_account("acc_1")
    assert (await graph_app.get("/api/email/conversations")).json()["conversations"] == []
    shown = (await graph_app.get("/api/email/accounts")).json()["accounts"][0]
    assert shown["status"]["problem"] == {"code": "sign_in_expired", "message": message}


async def test_one_hanging_account_does_not_block_others(start_email, fake_hub):
    async with FakeGraph().serving() as graph, FakeImap().serving() as imap:
        imap.hang = True
        graph.add()
        fake_hub.accounts += [
            account("acc_h", "imap", "slow@northwind.example.com"),
            account("acc_g", "microsoft", ADDRESS),
        ]
        fake_hub.credentials["acc_h"] = {**password_creds(), **imap.creds()}
        fake_hub.credentials["acc_g"] = oauth_creds("microsoft", ADDRESS)
        async with start_email(endpoints=Endpoints(graph=graph.url)) as client:
            started = time.monotonic()

            async def rows():
                found = (await client.get("/api/email/conversations")).json()["conversations"]
                return found or None

            assert await until(rows, 2)
            asked = time.monotonic()
            answer = await client.get("/api/email/accounts")
            assert time.monotonic() - asked < 1 and answer.status_code == 200
            assert time.monotonic() - started < 3


async def test_forget_during_sync_leaves_nothing(graph_app):
    graph_app.graph.add()
    graph_app.graph.delay = 0.4
    task = asyncio.create_task(graph_app.sync.sync_account("acc_1"))
    await asyncio.sleep(0.2)
    assert (await graph_app.post("/internal/accounts/acc_1/forget")).status_code == 204
    await task
    async with graph_app.email.state.sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(HeaderRow)) == 0
        assert await session.scalar(select(func.count()).select_from(SyncRow)) == 0
    assert not graph_app.email.state.accounts._cache


async def test_idle_refreshes_open_folder(start_email, fake_hub):
    async with FakeImap().serving() as imap:
        imap.add()
        async with start_email() as client:
            fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
            fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
            await client.email.state.sync.sync_account("acc_i")
            assert await header_count(client) == 1
            opened = await client.get(
                "/api/email/conversations", params={"account": "acc_i", "folder": "INBOX"}
            )
            assert opened.status_code == 200
            await asyncio.sleep(0.5)  # IDLE is established
            imap.add()

            async def two():
                return await header_count(client) == 2

            await until(two, 3)


async def test_inbox_watch_survives_a_dropped_connection(start_email, fake_hub, monkeypatch):
    monkeypatch.setattr("omnikrux.email.providers.imap.WATCH", 0.1)
    async with FakeImap().serving() as imap:
        imap.quiet = True  # as Yahoo: news only on a new SELECT
        imap.add()
        async with start_email() as client:
            fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
            fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
            sync = client.email.state.sync
            await sync.sync_account("acc_i")
            assert (await client.get("/api/email/conversations")).status_code == 200
            await asyncio.sleep(0.5)  # the inbox watch is running, with no folder opened
            imap.add()

            async def count(n):
                async def check():
                    return await header_count(client) == n

                return check

            await until(await count(2), 3)
            imap.drop_all()  # the server closes every connection, as Yahoo does after minutes
            imap.add()
            await until(await count(3), 3)  # reconnected at once, no waiting a minute
            assert sync.status("acc_i").problem is None


async def test_a_pass_does_not_undo_a_read_still_on_its_way(start_email, fake_hub):
    async with FakeImap().serving() as imap:
        uid = imap.add()
        async with start_email() as client:
            fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
            fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
            sync = client.email.state.sync
            await sync.sync_account("acc_i")
            imap.stall = "UID STORE"  # the server takes its time to store the read flag
            body = {"account_id": "acc_i", "thread_id": await thread_of(client)}
            opened = await client.post("/api/email/threads-read", json=body)
            assert opened.status_code == 200
            await sync.sync_account("acc_i")  # reads the server before the flag landed
            async with client.email.state.sessionmaker() as session:
                row = await session.scalar(select(HeaderRow))
            assert row.message_id == f"INBOX|{uid}" and not row.unread


async def test_imap_connections_are_kept_per_account(start_email, fake_hub):
    async with FakeImap().serving() as imap:
        imap.yahoo = True
        uid = imap.add()
        async with start_email() as client:
            fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
            fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
            sync = client.email.state.sync
            await sync.sync_account("acc_i")
            await sync.sync_account("acc_i")
            for _ in range(3):
                await sync.use("acc_i", lambda p: p.set_flags([f"INBOX|{uid}"], flagged=True))
            assert imap.logins == 2  # one for passes, one for what the user clicks
            opened = await client.get(f"/api/email/threads/acc_i/{(await thread_of(client))}")
            assert opened.status_code == 200
            assert imap.commands.count("UID FETCH") >= 1 and imap.logins == 2
            fetches = imap.commands.count("UID FETCH")
            again = await client.get(f"/api/email/threads/acc_i/{(await thread_of(client))}")
            assert again.status_code == 200 and imap.commands.count("UID FETCH") == fetches
            moved = {**imap.creds(), "imap": {**imap.creds()["imap"], "host": "localhost"}}
            fake_hub.credentials["acc_i"] = {**password_creds(), **moved}  # edited in Settings
            sync.accounts.reject("acc_i")  # the lent password is kept a while: as if that ran out
            await sync.use("acc_i", lambda p: p.set_flags([f"INBOX|{uid}"], flagged=False))
            kept = [held[0] for (a, _), held in sync._pool.items() if a == "acc_i"]
            assert all("localhost" in key for key in kept)  # no lane keeps the old connection
            assert not [k for k in sync.bodies._items if k[0] == "acc_i"]


async def test_a_busy_server_is_said_and_retried(start_email, fake_hub):
    async with FakeImap().serving() as imap:
        imap.add()
        async with start_email() as client:
            fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
            fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
            sync = client.email.state.sync
            await sync.sync_account("acc_i")
            await sync._drop_pool("acc_i")
            imap.refuse = 1
            await sync.sync_account("acc_i")
            problem = sync.status("acc_i").problem
            assert problem["code"] == "provider_throttled"
            assert problem["message"].startswith("The mail server is limiting connections.")
            new = imap.add()  # not read ahead, so it needs the server
            answer = await client.get(f"/api/email/messages/acc_i/INBOX|{new}/parts/1")
            assert answer.status_code == 503
            assert answer.json()["detail"]["code"] == "provider_throttled"


async def thread_of(client) -> str:
    async with client.email.state.sessionmaker() as session:
        return (await session.scalars(select(HeaderRow.thread_id))).first()


async def test_the_unified_inbox_does_not_take_the_watch_from_an_open_folder(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
        fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
        sync = client.email.state.sync
        await sync.sync_account("acc_i")
        sync.open_folder("acc_i", "Sent")
        watch = sync._idle["acc_i"]
        sync.open_folder("acc_i", None)  # another view polls the unified inbox
        assert sync._idle["acc_i"] is watch  # no new login for it
        watch.cancel()
        await asyncio.sleep(0)
        sync.open_folder("acc_i", "Sent")
        assert sync._idle["acc_i"] is not watch  # a watch that ended is started again


async def test_folder_polls_on_a_graph_account_do_not_repeat_the_pass(graph_app, fake_hub):
    graph_app.graph.add()
    sync = graph_app.sync
    await sync.sync_account("acc_1")
    deltas = lambda: sum("/delta" in path for _, path in graph_app.graph.requests)
    before = deltas()
    await sync.sync_account("acc_1")
    one_pass = deltas() - before
    before, creds = deltas(), len(fake_hub.credential_calls)
    for _ in range(5):
        sync.open_folder("acc_1", "inbox")
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.3)
    assert deltas() - before <= one_pass
    assert len(fake_hub.credential_calls) - creds <= 1
    assert not sync._idle  # no watch for an account without IDLE


async def test_a_message_the_server_refuses_does_not_fail_the_pass(
    start_email, fake_hub, monkeypatch
):
    from omnikrux.email.providers import ProviderError
    from omnikrux.email.providers.imap import ImapProvider

    async def refuse(self, message_id):
        raise ProviderError("rejected")

    monkeypatch.setattr(ImapProvider, "raw", refuse)
    async with FakeImap().serving() as imap:
        imap.add()
        async with start_email() as client:
            fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
            fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
            sync = client.email.state.sync
            await sync.sync_account("acc_i")
            assert await header_count(client) == 1
            assert sync.status("acc_i").problem is None and sync.status("acc_i").updated_at


async def test_an_unexpected_error_in_a_pass_shows_as_a_problem(graph_app, monkeypatch, clock):
    sync = graph_app.sync

    async def broken(account_id, generation):
        raise ValueError("not json")

    monkeypatch.setattr(sync, "_pass", broken)
    await sync.sync_account("acc_1")
    clock.advance(seconds=121)  # a short failure is retried quietly, as for a dropped network
    await sync.sync_account("acc_1")
    assert sync.status("acc_1").problem["code"] == "provider_unreachable"
    assert sync._loop is not None and not sync._loop.done()


async def test_a_big_cache_never_makes_a_long_imap_command(start_email, fake_hub, monkeypatch):
    from datetime import datetime

    from omnikrux.email.providers.imapclient import ImapConnection

    async with FakeImap().serving() as imap:
        imap.add()
        async with start_email() as client:
            fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
            fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
            sync = client.email.state.sync
            await sync.sync_account("acc_i")
            now = datetime(2026, 12, 2, 10, 0)
            rows = [
                HeaderRow(
                    account_id="acc_i", folder_id="INBOX", message_id=f"INBOX|{uid}",
                    thread_id=f"t{uid}", from_name="a", from_addr="a@x", to_count=1, subject="s",
                    sent_at=now, unread=True, flagged=False, has_attachment=False, invite=False,
                    labels=[], to_name="",
                )
                for uid in range(1000, 41000, 2)  # 20,000 rows, every other UID: the worst case
            ]  # fmt: skip
            async with client.email.state.sessionmaker() as session, session.begin():
                session.add_all(rows)
            longest = 0
            run = ImapConnection.run

            async def watch(self, *parts, **kw):
                nonlocal longest
                longest = max(longest, sum(len(p) for p in parts if isinstance(p, str)))
                return await run(self, *parts, **kw)

            monkeypatch.setattr(ImapConnection, "run", watch)
            await sync.sync_account("acc_i")
            assert sync.status("acc_i").problem is None
            assert 0 < longest < 8192
