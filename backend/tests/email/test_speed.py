"""E6: a folder click never waits for a pass, and Flagged is read from the cache."""

import time

from omnikrux.email import sync as sync_module
from omnikrux.email.providers import Endpoints
from omnikrux.email.providers.imap import ImapProvider
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds, password_creds
from tests.email.fakeimap import Box, FakeImap, mail
from tests.email.helpers import until

ADDRESS = "ops@northwind.example.com"
LIST = "/api/email/conversations"


async def imap_account(client, fake_hub, imap) -> None:
    fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
    fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
    await client.email.state.sync.sync_account("acc_i")  # lists the folders


async def test_a_folder_click_does_not_wait_for_a_running_pass(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Projects"] = Box()
        imap.add("Projects", mail("Plans"))
        await imap_account(client, fake_hub, imap)
        sync = client.email.state.sync
        async with sync._track("acc_i").lock:  # a pass is running
            started = time.monotonic()
            opened = await client.get(LIST, params={"account": "acc_i", "folder": "Projects"})
            took = time.monotonic() - started
        body = opened.json()
        assert [c["subject"] for c in body["conversations"]] == ["Plans"]  # the first click's rows
        assert took < 2.0
        assert body["syncing"] is False


async def test_a_seen_folder_shows_its_cache_while_it_refreshes(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Projects"] = Box()
        imap.add("Projects", mail("Plans"))
        await imap_account(client, fake_hub, imap)
        params = {"account": "acc_i", "folder": "Projects"}
        assert (await client.get(LIST, params=params)).json()["conversations"]
        await client.get(LIST, params={"account": "acc_i", "folder": "INBOX"})
        imap.stall = "SELECT"  # the server is slow to answer the refresh
        started = time.monotonic()
        again = (await client.get(LIST, params=params)).json()
        assert time.monotonic() - started < 0.4  # from the cache, not after the server
        assert [c["subject"] for c in again["conversations"]] == ["Plans"]
        assert again["syncing"] is True  # a quiet "Refreshing" while it runs


async def flagged(client) -> list[str]:
    reply = await client.get(LIST, params={"view": "flagged"})
    assert reply.status_code == 200
    return [c["subject"] for c in reply.json()["conversations"]]


async def test_flagged_comes_from_the_cache_and_searches_once_a_minute(
    start_email, fake_hub, monkeypatch
):
    searches = []
    real = ImapProvider.search

    async def counted(self, query, limit):
        searches.append(query)
        return await real(self, query, limit)

    monkeypatch.setattr(ImapProvider, "search", counted)
    async with FakeImap().serving() as imap, start_email() as client:
        imap.add(raw=mail("Starred"), flags=(r"\Flagged",))
        imap.add(raw=mail("Plain"))
        await imap_account(client, fake_hub, imap)
        assert await flagged(client) == ["Starred"]  # the inbox pass cached the flag already
        await until(lambda: _done(client))
        for _ in range(3):
            assert await flagged(client) == ["Starred"]
        assert len(searches) == 1  # not one search per poll


async def _done(client) -> bool:
    return not client.email.state.sync.searching_flagged("acc_i")


async def test_a_flag_in_a_custom_folder_reaches_flagged(start_email, fake_hub, monkeypatch):
    monkeypatch.setattr(sync_module, "FLAGGED_EVERY", 0.0)
    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Projects"] = Box()
        imap.boxes["Trash"] = Box(attrs=(r"\Trash",))
        uid = imap.add("Projects", mail("Plans"))  # a folder never opened
        imap.add("Trash", mail("Gone"), flags=(r"\Flagged",))
        await imap_account(client, fake_hub, imap)
        assert await flagged(client) == []
        imap.boxes["Projects"].msgs[uid][1].add(r"\Flagged")  # flagged in another app

        async def listed():
            return await flagged(client) == ["Plans"]

        await until(listed)  # and never the flagged mail in Trash
        imap.boxes["Projects"].msgs[uid][1].discard(r"\Flagged")

        async def gone():
            return await flagged(client) == []

        await until(gone)


async def test_a_graph_flag_in_a_folder_never_opened_reaches_flagged(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        graph.folders["f-projects"] = {"id": "f-projects", "displayName": "Projects"}
        graph.add("projects", subject="Plans", flag={"flagStatus": "flagged"})
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        await client.email.state.sync.sync_account("acc_1")

        async def listed():
            return await flagged(client) == ["Plans"]

        await until(listed)


async def test_a_flagged_search_never_undoes_an_unflag_made_here(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        uid = imap.add(raw=mail("Starred"), flags=(r"\Flagged",))
        await imap_account(client, fake_hub, imap)
        sync = client.email.state.sync
        assert await flagged(client) == ["Starred"]
        await until(lambda: _done(client))
        ids = [f"INBOX|{uid}"]
        with sync.local("acc_i", ids):  # unflagged here; the server has not heard yet
            await sync_module.update_cache(sync.sessions, "acc_i", ids, flagged=False)
            await sync._search_flagged("acc_i")  # still finds it flagged on the server
        assert await flagged(client) == []


async def test_an_outlook_flag_in_a_subfolder_reaches_flagged(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        graph.add("f-sub", subject="Nested", flag={"flagStatus": "flagged"})  # folder not listed
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        await client.email.state.sync.sync_account("acc_1")

        async def listed():
            return await flagged(client) == ["Nested"]

        await until(listed)
