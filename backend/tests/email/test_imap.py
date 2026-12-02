import asyncio
import email
import email.policy
from datetime import UTC, datetime

import pytest

from omnikrux.email.providers import Endpoints, ProviderError, Query
from omnikrux.email.providers.imap import ImapProvider
from tests.email.fakeimap import FakeImap, mail


@pytest.fixture
async def imap():
    async with FakeImap().serving() as fake:
        fake.provider = ImapProvider(fake.creds(), Endpoints(), None)
        yield fake
        await fake.provider.close()


async def folders(imap):
    return {f.folder_id: f for f in await imap.provider.folders()}


async def test_roles_from_special_use_then_names(imap):
    imap.boxes["Deleted Items"] = type(imap.boxes["INBOX"])()
    imap.boxes["Elsewhere"] = type(imap.boxes["INBOX"])()
    found = await folders(imap)
    assert found["INBOX"].role == "inbox"
    assert found["Sent"].role == "sent"
    assert found["Drafts"].role == "drafts"
    assert found["Deleted Items"].role == "trash"
    assert found["Elsewhere"].role == "other"


async def test_new_uids_and_flag_changes(imap):
    first, second = imap.add(), imap.add()
    inbox = (await folders(imap))["INBOX"]
    sync = await imap.provider.changes(inbox, None)
    assert {h.message_id for h in sync.upserts} == {f"INBOX|{first}", f"INBOX|{second}"}
    assert all(h.unread for h in sync.upserts)
    known = {h.message_id: (h.unread, h.flagged) for h in sync.upserts}
    imap.boxes["INBOX"].msgs[first][1].add("\\Seen")
    del imap.boxes["INBOX"].msgs[second]
    third = imap.add()
    later = await imap.provider.changes(inbox, sync.cursor, known)
    assert {h.message_id for h in later.upserts} == {f"INBOX|{first}", f"INBOX|{third}"}
    assert [h.unread for h in later.upserts if h.message_id.endswith(f"|{first}")] == [False]
    assert later.removed == [f"INBOX|{second}"]
    assert not later.reset


async def test_uidvalidity_change_starts_over(imap):
    imap.add()
    inbox = (await folders(imap))["INBOX"]
    sync = await imap.provider.changes(inbox, None)
    imap.restart_validity("INBOX")
    uid = imap.add()
    again = await imap.provider.changes(inbox, sync.cursor)
    assert again.reset
    assert [h.message_id for h in again.upserts] == [f"INBOX|{uid}"]


async def test_headers_threads_and_attachments(imap):
    imap.add(raw=mail("Zugriffsanfrage =?utf-8?q?f=C3=BCr?= Ärzte", msgid="<a@x>"))
    imap.add(raw=mail("Re: x", msgid="<b@x>", refs="<a@x> <z@x>", invite=True))
    imap.add(raw=mail("zip", attach=True))
    inbox = (await folders(imap))["INBOX"]
    one, two, three = (await imap.provider.changes(inbox, None)).upserts
    assert one.from_name == "Ana" and one.from_addr == "ana@example.com"
    assert one.thread_id == "<a@x>" and two.thread_id == "<a@x>"
    assert three.thread_id.startswith("uid-")
    assert two.invite and not two.has_attachment
    assert three.has_attachment and not three.invite
    assert one.to_count == 1


async def test_idle_yields_on_new_mail(imap):
    inbox = (await folders(imap))["INBOX"]
    assert imap.provider.supports_idle
    stream = imap.provider.idle(inbox)
    waiting = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.2)
    imap.add()
    await asyncio.wait_for(waiting, 2)
    await stream.aclose()


async def test_move_without_move_capability(imap):
    imap.caps.discard("MOVE")
    uid = imap.add()
    found = await folders(imap)
    new = await imap.provider.move([f"INBOX|{uid}"], found["Sent"])
    assert len(new) == 1 and new[0].startswith("Sent|")
    assert not imap.boxes["INBOX"].msgs and len(imap.boxes["Sent"].msgs) == 1


async def test_move_with_move_and_without_uidplus(imap):
    uid = imap.add()
    found = await folders(imap)
    assert (await imap.provider.move([f"INBOX|{uid}"], found["Sent"]))[0].startswith("Sent|")
    imap.caps -= {"MOVE", "UIDPLUS"}
    other = imap.add()
    plain = ImapProvider(imap.creds(), Endpoints(), None)  # capabilities are read at login
    with pytest.raises(ProviderError) as refused:
        await plain.move([f"INBOX|{other}"], found["Sent"])
    assert refused.value.code == "rejected" and other in imap.boxes["INBOX"].msgs
    await plain.close()


async def test_flags_search_older_and_delete(imap):
    old = mail("Old quote", sender="Bob <bob@example.com>", when=datetime(2020, 1, 1, tzinfo=UTC))
    keep = imap.add(raw=old)
    imap.add(raw=mail("Other"))
    found = await folders(imap)
    await imap.provider.set_flags([f"INBOX|{keep}"], unread=False, flagged=True)
    assert imap.boxes["INBOX"].msgs[keep][1] == {"\\Seen", "\\Flagged"}
    hits = await imap.provider.search(Query(from_="bob@example.com", subject="quote"))
    assert [h.message_id for h in hits] == [f"INBOX|{keep}"]
    assert [h.message_id for h in await imap.provider.search(Query(flagged=True))] == [
        f"INBOX|{keep}"
    ]
    before = await imap.provider.older(found["INBOX"], datetime(2021, 1, 1, tzinfo=UTC))
    assert [h.message_id for h in before] == [f"INBOX|{keep}"]
    await imap.provider.delete_forever([f"INBOX|{keep}"])
    assert keep not in imap.boxes["INBOX"].msgs


async def test_snoozed_folder_and_drafts(imap):
    snoozed = await imap.provider.ensure_folder("snoozed")
    assert snoozed.role == "snoozed" and "Snoozed" in imap.boxes
    assert (await imap.provider.ensure_folder("snoozed")).folder_id == "Snoozed"
    first = await imap.provider.save_draft(
        email.message_from_bytes(mail(), policy=email.policy.default), None
    )
    second = await imap.provider.save_draft(
        email.message_from_bytes(mail("v2"), policy=email.policy.default), first
    )
    assert list(imap.boxes["Drafts"].msgs) == [int(second.split("|")[1])]
    assert b"v2" in await imap.provider.draft(second)


async def test_login_and_connection_errors(imap):
    creds = {**imap.creds(), "password": "wrong"}
    with pytest.raises(ProviderError) as bad:
        await ImapProvider(creds, Endpoints(), None).folders()
    assert bad.value.code == "auth_failed"
    gone = {**imap.creds(), "imap": {"host": "127.0.0.1", "port": 1, "security": "none"}}
    with pytest.raises(ProviderError) as down:
        await ImapProvider(gone, Endpoints(), None).folders()
    assert down.value.code == "unreachable"
