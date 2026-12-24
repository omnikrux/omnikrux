from urllib.parse import unquote_plus

import aiohttp
import pytest

from omnikrux.email.providers import Endpoints, Query
from omnikrux.email.providers.gmail import GmailProvider
from tests.email.fakegmail import FakeGmail
from tests.email.fakehub import oauth_creds


@pytest.fixture
async def gmail():
    async with FakeGmail().serving() as fake, aiohttp.ClientSession() as session:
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
    await gmail.provider.search(Query(from_="a@x", to="b@y", subject="quote", has_attachment=True))
    sent = [
        unquote_plus(p)
        for _, p in gmail.requests
        if p.startswith(f"{'/gmail/v1/users/me'}/messages?")
    ]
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


async def test_flags_and_moves_use_batch_modify(gmail):
    ids = [gmail.add() for _ in range(3)]
    await gmail.provider.set_flags(ids, unread=False)
    assert all("UNREAD" not in gmail.messages[i]["labelIds"] for i in ids)
    await gmail.provider.move(ids, gmail.folders["ALL"])
    batches = [p for m, p in gmail.requests if p.endswith("/messages/batchModify")]
    assert len(batches) == 2 and not any("/modify" in p for _, p in gmail.requests)


async def test_a_new_provider_still_takes_the_snoozed_label_off(gmail):
    snoozed = await gmail.provider.ensure_folder("snoozed")
    mid = gmail.add()
    await gmail.provider.move([mid], snoozed)
    assert snoozed.folder_id in gmail.messages[mid]["labelIds"]
    fresh = type(gmail.provider)(
        oauth_creds("google", "ops@northwind.example.com"),
        Endpoints(gmail=gmail.url, gcal=gmail.url + "/calendar/v3"),
        gmail.provider._session,
    )
    await fresh.move([mid], gmail.folders["INBOX"])
    labels = gmail.messages[mid]["labelIds"]
    assert "INBOX" in labels and snoozed.folder_id not in labels


async def test_a_long_history_is_read_in_steps_that_save_progress(gmail, monkeypatch):
    from omnikrux.email.providers import gmail as module

    monkeypatch.setattr(module, "HISTORY_PAGES", 3)
    inbox = gmail.folders["INBOX"]
    first = await gmail.provider.changes(inbox, None)
    gmail.history_page = 10
    ids = [gmail.add() for _ in range(100)]
    seen: set[str] = set()
    cursor = first.cursor
    for _ in range(10):
        step = await gmail.provider.changes(inbox, cursor)
        seen |= {h.message_id for h in step.upserts}
        assert len(step.upserts) <= 30 and step.cursor != cursor
        cursor = step.cursor
        if seen == set(ids):
            break
    assert seen == set(ids)


@pytest.mark.parametrize("value", ['"', "(" * 3000, "<" * 3000, "x:" * 3000])
async def test_a_broken_address_header_still_lists(gmail, value):
    broken = gmail.add(sender=value, to=value)
    good = gmail.add()
    first = await gmail.provider.changes(gmail.folders["INBOX"], None)
    assert {h.message_id for h in first.upserts} == {broken, good}


async def test_every_recipient_of_a_large_mailing_is_counted(gmail):
    to = ", ".join(f'"Last{i}, First" <user{i}@example.com>' for i in range(400))
    gmail.add(to=to)
    (row,) = (await gmail.provider.changes(gmail.folders["INBOX"], None)).upserts
    assert row.to_count == 400 and row.to_name == "Last0, First"


async def test_archived_and_brought_back_between_two_syncs_stays_in_the_inbox(gmail):
    mail_id = gmail.add()
    inbox = gmail.folders["INBOX"]
    first = await gmail.provider.changes(inbox, None)
    gmail.remove_label(mail_id, "INBOX")
    gmail.messages[mail_id]["labelIds"].append("INBOX")
    gmail.history_id += 1
    gmail.history.append(
        (gmail.history_id, {"labelsAdded": [{"message": {"id": mail_id}, "labelIds": ["INBOX"]}]})
    )
    again = await gmail.provider.changes(inbox, first.cursor)
    assert [h.message_id for h in again.upserts] == [mail_id]
    assert again.removed == []
