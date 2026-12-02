from urllib.parse import unquote_plus

import aiohttp
import pytest

from omnikrux.email.providers import Endpoints, Query
from omnikrux.email.providers.gmail import GmailProvider
from tests.email.fakegmail import FakeGmail
from tests.email.fakehub import oauth_creds


@pytest.fixture
async def gmail():
    async with FakeGmail().serving() as fake:
        async with aiohttp.ClientSession() as session:
            endpoints = Endpoints(gmail=fake.url, gcal=fake.url + "/calendar/v3")
            creds = oauth_creds("google", "ops@northwind.example.com")
            fake.provider = GmailProvider(creds, endpoints, session, calendar_token="cal-google")
            fake.folders = {f.folder_id: f for f in await fake.provider.folders()}
            yield fake


async def test_labels_split_system_and_user(gmail):
    assert gmail.folders["Label_1"].role == "label"
    assert gmail.folders["Label_1"].name == "Access requests"
    assert gmail.folders["INBOX"].role == "inbox"
    assert gmail.folders["ALL"].role == "archive"


async def test_changes_history(gmail):
    first_id = gmail.add()
    second_id = gmail.add()
    inbox = gmail.folders["INBOX"]
    first = await gmail.provider.changes(inbox, None)
    assert {h.message_id for h in first.upserts} == {first_id, second_id}
    assert all(h.unread for h in first.upserts)
    gmail.remove_label(second_id, "INBOX")
    new_id = gmail.add()
    second = await gmail.provider.changes(inbox, first.cursor)
    assert [h.message_id for h in second.upserts] == [new_id]
    assert second.removed == [second_id]


async def test_never_fetches_full_for_headers(gmail):
    gmail.add()
    await gmail.provider.changes(gmail.folders["INBOX"], None)
    assert not any("format=full" in p or "format=raw" in p for _, p in gmail.requests)
    assert any("format=metadata" in p for _, p in gmail.requests)


async def test_search_q(gmail):
    await gmail.provider.search(
        Query(from_="a@x", to="b@y", subject="quote", has_attachment=True)
    )
    sent = [unquote_plus(p) for _, p in gmail.requests if p.startswith(f"{'/gmail/v1/users/me'}/messages?")]
    assert "q=from:a@x to:b@y subject:quote has:attachment" in sent[0]


async def test_archive_removes_inbox_label(gmail):
    mid = gmail.add()
    await gmail.provider.move([mid], gmail.folders["ALL"])
    assert "INBOX" not in gmail.messages[mid]["labelIds"]


async def test_history_expired_resyncs(gmail):
    gmail.add()
    inbox = gmail.folders["INBOX"]
    first = await gmail.provider.changes(inbox, None)
    gmail.expired_before = 10**9
    again = await gmail.provider.changes(inbox, first.cursor)
    assert again.reset is True and len(again.upserts) == 1


async def test_rsvp_patches_own_attendee(gmail):
    await gmail.provider.rsvp("g1", "uid-1", "accept")
    patch = gmail.patches[0]
    assert patch["query"] == {"sendUpdates": "all"}
    assert patch["body"]["attendees"][0]["responseStatus"] == "accepted"


async def test_trash_and_delete_forever(gmail):
    mid = gmail.add()
    await gmail.provider.move([mid], gmail.folders["TRASH"])
    assert "TRASH" in gmail.messages[mid]["labelIds"]
    assert gmail.provider.supports_delete_forever is False
