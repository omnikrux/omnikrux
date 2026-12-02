import aiohttp
import pytest
from datetime import UTC, datetime
from urllib.parse import unquote_plus as unquote

from omnikrux.email.providers import DEFAULT_ENDPOINTS, Endpoints, ProviderError, Query
from omnikrux.email.providers.graph import GraphProvider
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import oauth_creds


@pytest.fixture
async def graph():
    async with FakeGraph().serving() as fake:
        async with aiohttp.ClientSession() as session:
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
    graph.add("inbox", conversationId="conv-9", **{"@odata.type": "#microsoft.graph.eventMessageRequest"})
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
    sent = [unquote(p) for _, p in graph.requests if p.startswith("/me/messages?")][0]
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
