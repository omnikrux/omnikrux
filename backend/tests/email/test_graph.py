from urllib.parse import unquote_plus as unquote

import aiohttp
import pytest

from omnikrux.email.providers import Endpoints, ProviderError, Query
from omnikrux.email.providers.graph import GraphProvider
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import oauth_creds


@pytest.fixture
async def graph():
    async with FakeGraph().serving() as fake, aiohttp.ClientSession() as session:
        endpoints = Endpoints(graph=fake.url)
        creds = oauth_creds("microsoft", "ops@northwind.example.com")
        fake.provider = GraphProvider(creds, endpoints, session)
        yield fake


async def test_folders_roles(graph):
    roles = {f.name: f.role for f in await graph.provider.folders()}
    assert roles["Inbox"] == "inbox"
    assert roles["Drafts"] == "drafts"
    assert roles["Sent Items"] == "sent"
    assert roles["Archive"] == "archive"
    assert roles["Deleted Items"] == "trash"


async def test_changes_first_then_delta(graph):
    ids = [graph.add("inbox") for _ in range(3)]
    inbox = next(f for f in await graph.provider.folders() if f.role == "inbox")
    first = await graph.provider.changes(inbox, None)
    assert len(first.upserts) == 3 and first.cursor
    graph.update(ids[0], isRead=True)
    graph.delete(ids[1])
    second = await graph.provider.changes(inbox, first.cursor)
    assert [(h.message_id, h.unread) for h in second.upserts] == [(ids[0], False)]
    assert second.removed == [ids[1]]


async def test_header_fields(graph):
    graph.add(
        "inbox", conversationId="conv-9", **{"@odata.type": "#microsoft.graph.eventMessageRequest"}
    )
    inbox = next(f for f in await graph.provider.folders() if f.role == "inbox")
    header = (await graph.provider.changes(inbox, None)).upserts[0]
    assert header.thread_id == "conv-9" and header.invite is True
    queries = [unquote(p) for _, p in graph.requests if "delta" in p]
    assert queries and not any("body" in q.lower() for q in queries)


async def test_raw_uses_value(graph):
    mid = graph.add("inbox")
    assert b"Body text" in await graph.provider.raw(mid)
    assert ("GET", f"/me/messages/{mid}/$value") in graph.requests


async def test_search_kql(graph):
    graph.add("inbox")
    await graph.provider.search(Query(text="renewal", from_="a@x", has_attachment=True))
    sent = next(unquote(p) for _, p in graph.requests if p.startswith("/me/messages?"))
    assert '$search="from:a@x hasAttachments:true renewal"' in sent


async def test_move_to_snoozed_creates_folder_once(graph):
    first = await graph.provider.ensure_folder("snoozed")
    second = await graph.provider.ensure_folder("snoozed")
    assert first == second and graph.created_folders == 1
    mid = graph.add("inbox")
    [new] = await graph.provider.move([mid], first)
    assert graph.messages[new]["_folder"] == first.folder_id


async def test_rsvp_accept(graph):
    mid = graph.add("inbox", event={"id": "ev-1"})
    await graph.provider.rsvp(mid, "uid-1", "accept")
    assert graph.event_answers == [("ev-1", "accept", {"sendResponse": True})]


async def test_401_is_auth_failed(graph):
    graph.token = "other"
    with pytest.raises(ProviderError) as caught:
        await graph.provider.folders()
    assert caught.value.code == "auth_failed"


async def test_draft_roundtrip(graph):
    from email.message import EmailMessage

    message = EmailMessage()
    message["Subject"] = "Draft one"
    message.set_content("hi")
    draft = await graph.provider.save_draft(message, None)
    assert b"Draft one" in await graph.provider.draft(draft)
    newer = await graph.provider.save_draft(message, draft)
    assert draft not in graph.messages and newer in graph.messages


async def test_a_busy_folder_is_read_over_several_passes(graph):
    for _ in range(650):
        graph.add("inbox")
    graph.page_size = 100
    inbox = next(f for f in await graph.provider.folders() if f.role == "inbox")
    first = await graph.provider.changes(inbox, None)
    assert len(first.upserts) == 500 and first.cursor
    second = await graph.provider.changes(inbox, first.cursor)
    assert len(second.upserts) == 150 and second.cursor != first.cursor
    third = await graph.provider.changes(inbox, second.cursor)
    assert third.upserts == []


async def test_all_child_folders_are_listed_and_the_list_is_reused(graph):
    for n in range(120):
        graph.folders[f"f-x{n}"] = {"id": f"f-x{n}", "displayName": f"Box {n}"}
    names = {f.name for f in await graph.provider.folders()}
    assert {"Box 0", "Box 119", "Inbox"} <= names
    calls = len(graph.requests)
    await graph.provider.folders()
    assert len(graph.requests) == calls


async def test_flags_moves_and_deletes_go_through_batches(graph):
    ids = [graph.add("inbox") for _ in range(45)]
    await graph.provider.set_flags(ids, unread=False)
    assert graph.batches == [20, 20, 5]
    assert all(graph.messages[i]["isRead"] for i in ids)
    inbox = next(f for f in await graph.provider.folders() if f.role == "archive")
    moved = await graph.provider.move(ids[:3], inbox)
    assert len(moved) == 3 and all(graph.messages[m]["_folder"] == inbox.folder_id for m in moved)
    await graph.provider.delete_forever(ids[3:6])
    assert not any(i in graph.messages for i in ids[3:6])
    with pytest.raises(ProviderError) as caught:
        await graph.provider.set_flags(["nope"], unread=False)
    assert caught.value.code == "not_found"


async def test_replacing_something_that_is_not_a_draft_is_refused(graph):
    from email.message import EmailMessage

    mid = graph.add("inbox")
    message = EmailMessage()
    message.set_content("hi")
    with pytest.raises(ProviderError) as caught:
        await graph.provider.save_draft(message, mid)
    assert caught.value.code == "not_found" and mid in graph.messages
    assert not any(m.get("isDraft") for m in graph.messages.values())


async def test_a_partial_move_says_which_mails_moved(graph):
    inbox = next(f for f in await graph.provider.folders() if f.role == "inbox")
    archive = next(f for f in await graph.provider.folders() if f.role == "archive")
    mid = graph.add("inbox")
    stuck = graph.add("inbox")
    graph.fail_ids.add(stuck)
    moved = await graph.provider.move([mid, stuck], archive)
    assert len(moved) == 1 and moved.old == [mid] and moved.left == 1
    assert inbox.folder_id != archive.folder_id


async def test_a_mail_already_gone_counts_as_moved(graph):
    archive = next(f for f in await graph.provider.folders() if f.role == "archive")
    mid = graph.add("inbox")
    moved = await graph.provider.move([mid, "ghost"], archive)
    assert moved.old == [mid, "ghost"] and moved.left == 0


async def test_an_expired_delta_link_starts_over_and_says_so(graph):
    inbox = next(f for f in await graph.provider.folders() if f.role == "inbox")
    first = await graph.provider.changes(inbox, None)
    graph.add("inbox")
    graph.gone_before = 10**6
    again = await graph.provider.changes(inbox, first.cursor)
    assert again.reset and len(again.upserts) == 1 and again.cursor
