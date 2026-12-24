import asyncio
import email
import email.policy
import time
from datetime import UTC, datetime

import pytest

from omnikrux.config import Settings
from omnikrux.email.providers import Endpoints, ProviderError, Query
from omnikrux.email.providers.imap import ImapProvider, LoginGate, header_from
from omnikrux.email.providers.imapclient import AuthError
from tests.email.fakeimap import Box, FakeImap, mail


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


async def test_idle_sees_new_mail_on_a_server_that_pushes_nothing(imap, monkeypatch):
    monkeypatch.setattr("omnikrux.email.providers.imap.WATCH", 0.1)
    imap.quiet = True
    inbox = (await folders(imap))["INBOX"]
    stream = imap.provider.idle(inbox)
    waiting = asyncio.create_task(anext(stream))
    await asyncio.sleep(0.3)
    assert not waiting.done()  # nothing new, nothing reported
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
    with pytest.raises(ProviderError):  # a draft save never deletes a mail outside Drafts
        await imap.provider.save_draft(
            email.message_from_bytes(mail("v3"), policy=email.policy.default), "INBOX|1"
        )
    assert list(imap.boxes["Drafts"].msgs) == [int(second.split("|")[1])]


async def test_login_and_connection_errors(imap):
    creds = {**imap.creds(), "password": "wrong"}
    with pytest.raises(ProviderError) as bad:
        await ImapProvider(creds, Endpoints(), None).folders()
    assert bad.value.code == "auth_failed"
    gone = {**imap.creds(), "imap": {"host": "127.0.0.1", "port": 1, "security": "none"}}
    with pytest.raises(ProviderError) as down:
        await ImapProvider(gone, Endpoints(), None).folders()
    assert down.value.code == "unreachable" and "host.docker.internal" not in down.value.message


async def test_loopback_in_a_container_says_what_to_type(imap, monkeypatch):
    # X101 work-R3: the same words in Email as in the hub's Test
    monkeypatch.setattr("omnikrux.config.get_settings", lambda: Settings(in_container=True))
    gone = {**imap.creds(), "imap": {"host": "127.0.0.1", "port": 1, "security": "none"}}
    with pytest.raises(ProviderError) as down:
        await ImapProvider(gone, Endpoints(), None).folders()
    assert down.value.code == "unreachable" and down.value.message.endswith(
        "127.0.0.1 is OmniKrux's own container, not this computer: to reach this computer, use host.docker.internal."
    )


async def test_yahoo_wording_keeps_the_capabilities(imap):
    # Yahoo ends CAPABILITY with "OK CAPABILITY completed", which once read as the whole list
    imap.yahoo = True
    uid = imap.add()
    found = await folders(imap)
    assert imap.provider.supports_idle
    moved = await imap.provider.move([f"INBOX|{uid}"], found["Sent"])
    assert moved[0].startswith("Sent|") and "UID MOVE" in imap.commands


async def test_move_without_move_uses_copy_and_uid_expunge(imap):
    imap.yahoo = True
    imap.caps.discard("MOVE")
    keep, gone = imap.add(), imap.add()
    found = await folders(imap)
    imap.boxes["INBOX"].msgs[keep][1].add("\\Deleted")  # another client's choice, left alone
    await imap.provider.move([f"INBOX|{gone}"], found["Sent"])
    assert "UID COPY" in imap.commands and "UID EXPUNGE" in imap.commands
    assert "EXPUNGE" not in imap.commands and list(imap.boxes["INBOX"].msgs) == [keep]


async def test_one_connection_is_kept_and_reopened_when_dropped(imap):
    uid = imap.add()
    await folders(imap)
    await imap.provider.raw(f"INBOX|{uid}")
    await imap.provider.set_flags([f"INBOX|{uid}"], flagged=True)
    await imap.provider.set_flags([f"INBOX|{uid}"], flagged=False)
    assert imap.logins == 1 and imap.commands.count("SELECT") == 1
    assert imap.boxes["INBOX"].msgs[uid][1] == set()
    imap.drop_all()
    imap.provider._conn.used -= 120  # quiet for two minutes: checked with NOOP first
    await imap.provider.raw(f"INBOX|{uid}")
    assert imap.logins == 2
    imap.drop_all()  # closed after a few seconds: seen without a NOOP, never a failed click
    await asyncio.sleep(0.05)
    await imap.provider.set_flags([f"INBOX|{uid}"], flagged=True)
    assert imap.logins == 3 and "NOOP" not in imap.commands[-4:]


async def test_a_cancelled_command_does_not_leave_its_answer_for_the_next(imap):
    first, second = imap.add(raw=mail("one")), imap.add(raw=mail("two"))
    await folders(imap)
    imap.stall = "UID FETCH"
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(imap.provider.raw(f"INBOX|{first}"), 0.2)
    imap.stall = None
    assert b"Subject: two" in await imap.provider.raw(f"INBOX|{second}")
    assert imap.logins == 2  # the half answered connection was dropped, not reused


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


async def test_a_refused_login_waits_then_recovers(imap):
    clock = Clock()
    provider = ImapProvider(imap.creds(), Endpoints(), None)
    provider.gate = LoginGate("Yahoo", trusted=True, clock=clock)
    imap.refuse = 1
    with pytest.raises(ProviderError) as busy:
        await provider.folders()
    assert busy.value.code == "throttled"
    assert busy.value.message == "Yahoo is limiting connections. Retrying in 30 s."
    with pytest.raises(ProviderError):  # no new login while the wait runs
        await provider.folders()
    assert imap.logins == 1
    clock.t += 31
    assert await provider.folders()
    assert imap.logins == 2 and provider.gate.strikes == 0
    await provider.close()


async def test_a_password_that_keeps_failing_says_sign_in_again(imap):
    clock = Clock()
    provider = ImapProvider({**imap.creds(), "password": "wrong"}, Endpoints(), None)
    provider.gate = LoginGate(trusted=True, clock=clock)
    codes = []
    for _ in range(4):
        with pytest.raises(ProviderError) as refused:
            await provider.folders()
        codes.append(refused.value.code)
        clock.t += 400
    assert codes == ["throttled", "throttled", "throttled", "auth_failed"]
    assert "Sign in again in Settings" in refused.value.message
    fresh = ImapProvider({**imap.creds(), "password": "wrong"}, Endpoints(), None)
    with pytest.raises(ProviderError) as untrusted:  # never worked: said at once
        await fresh.folders()
    assert untrusted.value.code == "auth_failed"


async def test_busy_words_count_as_busy_even_for_a_new_password():
    assert AuthError("NO", "[UNAVAILABLE] Server busy, try again later").busy
    assert AuthError("BYE", "* BYE Too many connections").busy
    assert not AuthError("NO", "[AUTHENTICATIONFAILED] LOGIN Invalid credentials").busy


def day_mail(subject, hour, **extra):
    return mail(subject, when=datetime(2026, 12, 2, hour, 0, tzinfo=UTC), **extra)


async def test_uid_sets_use_ranges_and_short_pieces():
    from omnikrux.email.providers.imapclient import uid_set, uid_sets

    assert uid_set([5, 1, 2, 3, 9, 10, 3]) == "1:3,5,9:10"
    assert uid_sets(list(range(1, 20001))) == ["1:20000"]
    pieces = uid_sets(list(range(2, 40000, 2)))
    assert len(pieces) > 1 and max(map(len, pieces)) <= 2000
    assert ",".join(pieces) == uid_set(list(range(2, 40000, 2)))


async def test_older_returns_earlier_mail_of_the_cutoff_day(imap):
    for hour in (9, 11, 14):
        imap.add(raw=day_mail(f"At {hour}", hour))
    inbox = (await folders(imap))["INBOX"]
    got = await imap.provider.older(inbox, datetime(2026, 12, 2, 13, 0, tzinfo=UTC))
    assert [h.subject for h in got] == ["At 9", "At 11"]


async def test_has_attachment_looks_past_the_newest_hundred(imap):
    imap.add(raw=mail("Has file", attach=True))
    for n in range(150):
        imap.add(raw=mail(f"Plain {n}"))
    hits = await imap.provider.search(Query(has_attachment=True))
    assert [h.subject for h in hits] == ["Has file"]


async def test_move_without_copyuid_finds_the_mail_in_the_target(imap):
    imap.caps.discard("UIDPLUS")
    imap.copyuid = False
    uid = imap.add(raw=mail("Moving", msgid="<m1@example.com>"))
    found = await folders(imap)
    new = await imap.provider.move([f"INBOX|{uid}"], found["Sent"])
    assert new == [f"Sent|{next(iter(imap.boxes['Sent'].msgs))}"]
    assert not imap.boxes["INBOX"].msgs


async def test_move_with_uidplus_but_no_copyuid_finds_the_copy_by_message_id(imap):
    imap.copyuid = False
    uid = imap.add(raw=mail("Moving", msgid="<m2@example.com>"))
    found = await folders(imap)
    new = await imap.provider.move([f"INBOX|{uid}"], found["Sent"])
    assert len(new) == 1 and new[0].startswith("Sent|")
    assert not imap.boxes["INBOX"].msgs and len(imap.boxes["Sent"].msgs) == 1


async def test_a_big_backlog_is_read_in_steps_and_the_cursor_moves_each_time(imap):
    inbox = (await folders(imap))["INBOX"]
    first = await imap.provider.changes(inbox, None)
    for _ in range(1200):
        imap.add()
    seen, cursor, steps = 0, first.cursor, 0
    while True:
        step = await imap.provider.changes(inbox, cursor)
        seen += len(step.upserts)
        cursor, steps = step.cursor, steps + 1
        if not step.more:
            break
    assert seen == 1200 and steps == 3


async def test_search_covers_the_users_own_folders_but_not_trash(imap):
    imap.boxes["OmniKrux test mine"] = Box()
    imap.boxes["Trash"] = Box(attrs=(r"\Trash",))
    imap.add("OmniKrux test mine", mail("Findable here"))
    imap.add("Trash", mail("Findable in trash"))
    await folders(imap)
    hits = await imap.provider.search(Query(subject="Findable"))
    assert [h.message_id.split("|")[0] for h in hits] == ["OmniKrux test mine"]


async def test_connect_refuses_host_that_now_resolves_to_blocked_address(imap):
    from unittest.mock import patch

    from omnikrux import blocked_hosts
    from omnikrux.email.providers import ProviderError

    async def moved(host):
        return ["169.254.169.254"]

    provider = ImapProvider(imap.creds(), Endpoints(), None)
    with patch.object(blocked_hosts, "_addresses", moved), pytest.raises(ProviderError) as got:
        await provider.folders()
    assert got.value.message == blocked_hosts.REFUSED


def _rebinding():
    """A name that answers the fake server first and metadata to a second lookup through here; a
    real lookup of the `.test` name is refused by the test network guard."""
    calls = []

    async def lookup(host):
        calls.append(host)
        return ["127.0.0.1"] if len(calls) == 1 else ["169.254.169.254"]

    return lookup, calls


async def test_connect_goes_to_the_address_that_was_checked(imap, monkeypatch):
    from omnikrux import blocked_hosts

    lookup, calls = _rebinding()
    monkeypatch.setattr(blocked_hosts, "_addresses", lookup)
    creds = imap.creds()
    creds["imap"]["host"] = "mail.rebind.test"  # the test network guard refuses a real lookup
    provider = ImapProvider(creds, Endpoints(), None)
    try:
        assert "INBOX" in {f.folder_id for f in await provider.folders()}
    finally:
        await provider.close()
    assert calls == ["mail.rebind.test"]  # looked up once, then never again


async def test_implicit_tls_connects_to_the_address_and_checks_the_name(monkeypatch):
    from omnikrux.email.providers import imapclient

    seen = []

    async def connect(host, port, **kwargs):
        seen.append((host, kwargs["server_hostname"]))
        raise OSError("stop here")

    monkeypatch.setattr(imapclient.asyncio, "open_connection", connect)
    pinned = ["2001:db8::5", "203.0.113.5"]
    conn = imapclient.ImapConnection("mail.example.com", 993, "tls", addresses=pinned)
    with pytest.raises(imapclient.ImapError):
        await conn.open("ana", "pw")
    # each checked address in turn, the name always the one TLS checks
    assert seen == [("2001:db8::5", "mail.example.com"), ("203.0.113.5", "mail.example.com")]


# headers the standard library cannot read: a stranger's mail must never stop the sync
BROKEN = ['"', '"ana', "(" * 3000, "<" * 3000, "=?", "a@[", "x:" * 3000]


def raw_mail(name: str, value: str) -> bytes:
    return f"{name}: {value}\r\nSubject: broken\r\n\r\nBody\r\n".encode()


@pytest.mark.parametrize("name", ["From", "To", "Cc", "Message-ID", "References", "Subject"])
@pytest.mark.parametrize("value", BROKEN)
async def test_a_broken_header_still_lists(imap, name, value):
    broken = imap.add(raw=raw_mail(name, value))
    good = imap.add()
    inbox = (await folders(imap))["INBOX"]
    sync = await imap.provider.changes(inbox, None)
    assert {h.message_id for h in sync.upserts} == {f"INBOX|{broken}", f"INBOX|{good}"}
    assert sync.cursor


async def test_a_very_long_recipient_list_is_read_fast(imap):
    imap.add(raw=raw_mail("To", ", ".join(["a@example.com"] * 20_000)))
    inbox = (await folders(imap))["INBOX"]
    started = time.monotonic()
    (row,) = (await imap.provider.changes(inbox, None)).upserts
    assert row.to_count and time.monotonic() - started < 1


def test_a_broken_content_type_still_lists():
    # read alone: the fake server cannot describe the parts of such a mail
    raw = raw_mail("Content-Type", "]*0/;..*0*")
    assert header_from("INBOX", {"UID": "1", "BODY[HEADER]": raw}).subject == "broken"


def fetched(headers: str):
    raw = (headers + "\r\n\r\n").encode()
    return header_from("INBOX", {"UID": "1", "BODY[HEADER]": raw})


def test_a_date_out_of_range_still_lists():
    assert fetched("Date: Fri, 31 Dec 9999 23:59:59 -0500").sent_at.year < 9999


def test_long_quoted_headers_are_read_fast():
    quotes = '"' * 10_000
    started = time.monotonic()
    fetched(f"From: {quotes}\r\nTo: {quotes}\r\nCc: {quotes}")
    assert time.monotonic() - started < 1


def test_every_recipient_of_a_large_mailing_is_counted():
    to = ", ".join(f'"Last{i}, First" <user{i}@example.com>' for i in range(400))
    assert fetched(f"To: {to}").to_count == 400


async def test_an_untagged_line_before_the_plus_does_not_refuse_the_draft(imap):
    imap.chatty = True
    saved = await imap.provider.save_draft(
        email.message_from_bytes(mail(), policy=email.policy.default), None
    )
    assert list(imap.boxes["Drafts"].msgs) == [int(saved.split("|")[1])]
    assert await imap.provider.folders()  # the connection still answers the next command


async def test_a_slow_search_returns_what_it_found_and_says_it_is_not_complete(imap, monkeypatch):
    from omnikrux.email.providers import imap as module

    monkeypatch.setattr(module, "SEARCH_BUDGET", 0.3)
    imap.add("INBOX", mail("Findable one"))
    imap.add("Sent", mail("Findable two"))
    await folders(imap)
    imap.stall = "UID SEARCH"  # each folder takes 0.5 s
    hits = await imap.provider.search(Query(subject="Findable"))
    assert [h.message_id.split("|")[0] for h in hits] == ["INBOX"]
    assert hits.complete is False
