import time
from email.message import EmailMessage
from unittest.mock import AsyncMock, patch

import pytest
from icalendar import Calendar

from omnikrux.email.invites import ical_reply, oversized_zone, read_invite, reply_message
from omnikrux.email.mail import parse
from omnikrux.email.providers import Endpoints
from tests.email.fakegmail import FakeGmail
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.fakeimap import FakeImap

ADDRESS = "ops@northwind.example.com"
GUESTS = "".join(
    f"ATTENDEE;CN=G{n};PARTSTAT=NEEDS-ACTION:mailto:g{n}@example.com\r\n" for n in range(5)
)
ICS = (
    "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
    "UID:uid-1\r\nSEQUENCE:2\r\nDTSTAMP:20261201T000000Z\r\n"
    "DTSTART;TZID=Europe/Berlin:20261210T100000\r\nDTEND;TZID=Europe/Berlin:20261210T120000\r\n"
    "SUMMARY:Quarterly DR test\r\nLOCATION:Room 4\r\n"
    "ORGANIZER;CN=Marcus Lindqvist:mailto:marcus@example.com\r\n"
    f"ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:{ADDRESS}\r\n{GUESTS}"
    "END:VEVENT\r\nEND:VCALENDAR\r\n"
)
INVITE = (
    "From: Marcus <marcus@example.com>\r\nTo: ops@northwind.example.com\r\n"
    "Subject: Quarterly DR test\r\nDate: Wed, 02 Dec 2026 09:00:00 +0000\r\nMIME-Version: 1.0\r\n"
    'Content-Type: multipart/alternative; boundary="B"\r\n\r\n--B\r\n'
    "Content-Type: text/plain\r\n\r\nYou are invited\r\n--B\r\n"
    f"Content-Type: text/calendar; method=REQUEST\r\n\r\n{ICS}--B--\r\n"
).encode()


def test_read_invite_fields():
    invite = read_invite(parse(INVITE), ADDRESS)
    assert invite == {
        "uid": "uid-1",
        "title": "Quarterly DR test",
        "start": "2026-12-10T10:00:00+01:00",
        "end": "2026-12-10T12:00:00+01:00",
        "tz": "Europe/Berlin",
        "location": "Room 4",
        "organizer_name": "Marcus Lindqvist",
        "organizer_addr": "marcus@example.com",
        "guests": 6,
        "answer": None,
        "attendee_addr": "ops@northwind.example.com",
        "cancelled": False,
        "sequence": 2,
    }


def test_invite_with_huge_timezone_is_not_read_and_returns_fast():
    import time

    zone = (
        "BEGIN:VTIMEZONE\r\nTZID:Big\r\n"
        + (
            "BEGIN:STANDARD\r\nDTSTART:19000101T000000\r\nTZOFFSETFROM:+0100\r\n"
            "TZOFFSETTO:+0100\r\nEND:STANDARD\r\n"
        )
        * 3000
        + "END:VTIMEZONE\r\n"
    )
    huge = INVITE.replace(b"BEGIN:VEVENT", zone.encode() + b"BEGIN:VEVENT", 1)
    started = time.monotonic()
    assert read_invite(parse(huge), ADDRESS) is None
    assert time.monotonic() - started < 1


def test_ical_reply_partstat():
    out = Calendar.from_ical(ical_reply(ICS.encode(), ADDRESS, "tentative"))
    assert out["METHOD"] == "REPLY"
    (event,) = out.walk("VEVENT")
    assert event["UID"] == "uid-1" and event["SEQUENCE"] == 2
    assert event["ATTENDEE"].params["PARTSTAT"] == "TENTATIVE"
    assert str(event["ATTENDEE"]) == f"mailto:{ADDRESS}"


@pytest.fixture
async def graph_app(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        client.graph = graph
        yield client


def answer(client, mid, what="accept"):
    return client.post(f"/api/email/invites/acc_1/{mid}", json={"answer": what})


async def test_rsvp_graph(graph_app, fake_hub):
    mid = graph_app.graph.add(_raw=INVITE, event={"id": "ev-9"})
    got = await answer(graph_app, mid, "tentative")
    assert got.status_code == 200 and got.json() == {"answer": "tentative", "calendar": None}
    assert [(e, a) for e, a, _ in graph_app.graph.event_answers] == [("ev-9", "tentativelyAccept")]
    assert ("acc_1", "calendar") in fake_hub.credential_calls


async def test_rsvp_google(start_email, fake_hub):
    async with (
        FakeGmail().serving() as gmail,
        start_email(
            endpoints=Endpoints(gmail=gmail.url, gcal=gmail.url + "/calendar/v3")
        ) as client,
    ):
        mid = gmail.add(raw=INVITE)
        fake_hub.accounts.append(account("acc_1", "google", ADDRESS))
        fake_hub.credentials["acc_1"] = {
            "mail.read": oauth_creds("google", ADDRESS),
            "calendar": {**oauth_creds("google", ADDRESS), "access_token": "cal-google"},
        }
        got = await answer(client, mid)
        assert got.status_code == 200, got.text
        assert gmail.events["ev-1"]["attendees"][0]["responseStatus"] == "accepted"


async def test_rsvp_imap_sends_reply(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        uid = imap.add(raw=INVITE)
        fake_hub.accounts.append(
            account("acc_1", "imap", ADDRESS, needs=["mail.read", "mail.send"])
        )
        fake_hub.credentials["acc_1"] = imap.creds()
        with patch("omnikrux.email.invites.send_mail", new=AsyncMock()) as sent:
            got = await answer(client, f"INBOX|{uid}", "decline")
        assert got.status_code == 200 and got.json() == {"answer": "declined", "calendar": None}
    (call,) = sent.await_args_list
    message: EmailMessage = call.args[1]
    assert message["To"] == "marcus@example.com" and message["Subject"] == (
        "Declined: Quarterly DR test"
    )
    part = message.get_body(("calendar",)) or next(
        p for p in message.walk() if p.get_content_type() == "text/calendar"
    )
    assert part.get_content_type() == "text/calendar" and part.get_param("method") == "REPLY"
    ((raw, _),) = imap.boxes["Sent"].msgs.values()  # SMTP keeps no copy: Email files one
    assert b"Declined: Quarterly DR test" in raw


async def test_rsvp_missing_calendar_need(graph_app, fake_hub):
    fake_hub.accounts[0]["missing"] = ["calendar"]
    mid = graph_app.graph.add(_raw=INVITE, event={"id": "ev-9"})
    got = await answer(graph_app, mid)
    assert got.status_code == 403
    assert got.json()["detail"] == {
        "code": "need_not_granted",
        "message": "Sign in again in Settings to let Email answer invitations from this account.",
    }
    assert not graph_app.graph.event_answers


async def test_rsvp_audited_without_content(graph_app, fake_hub):
    mid = graph_app.graph.add(_raw=INVITE, event={"id": "ev-9"})
    await answer(graph_app, mid)
    (record,) = fake_hub.audits
    assert record["action"] == "invite_answer" and record["kind"] == "invite"
    assert record["details"] == {"account": ADDRESS, "answer": "accept"}
    assert "Quarterly" not in str(record) and fake_hub.audit_finishes


def forged(organizer: str, sender: str = "Marcus <marcus@example.com>") -> bytes:
    ics = ICS.replace("mailto:marcus@example.com", f"mailto:{organizer}")
    return INVITE.replace(ICS.encode(), ics.encode()).replace(
        b"From: Marcus <marcus@example.com>", f"From: {sender}".encode()
    )


@pytest.mark.parametrize(
    ("organizer", "sender"),
    [
        ("a@x.com,b@y.com", "a@x.com"),  # one organizer naming many people
        ("boss@northwind.example.com", "Marcus <marcus@example.com>"),  # someone else's invite
    ],
)
async def test_rsvp_refused_unless_the_organizer_sent_it(start_email, fake_hub, organizer, sender):
    """SA-25: a reply goes only to the person who sent the invitation."""
    async with FakeImap().serving() as imap, start_email() as client:
        uid = imap.add(raw=forged(organizer, sender))
        fake_hub.accounts.append(
            account("acc_1", "imap", ADDRESS, needs=["mail.read", "mail.send"])
        )
        fake_hub.credentials["acc_1"] = imap.creds()
        with patch("omnikrux.email.invites.send_mail", new=AsyncMock()) as sent:
            got = await answer(client, f"INBOX|{uid}", "accept")
    assert got.status_code == 409 and got.json()["detail"]["code"] == "not_from_organizer"
    assert not sent.await_args_list


def test_reply_subject_drops_line_breaks():
    invite = read_invite(parse(INVITE), ADDRESS)
    invite["title"] = "Lunch\r\nBcc: evil@attacker.com"
    message = reply_message(ICS.encode(), ADDRESS, "accept", invite)
    assert message["Subject"] == "Accepted: Lunch Bcc: evil@attacker.com"
    assert message["Bcc"] is None and b"\r\nBcc" not in message.as_bytes()


@pytest.mark.parametrize(
    "part",
    [
        "begin:standard\r\nend:standard\r\n",
        "BEGIN:STAND\r\n ARD\r\nEND:STANDARD\r\n",
        "BEG\r\n\tIN:DAYLIGHT\r\nEND:DAYLIGHT\r\n",
    ],
)
def test_a_huge_zone_is_found_however_it_is_written(part):
    zone = "begin:vtimezone\r\n" + part * 60 + "end:vtimezone\r\n"
    assert oversized_zone(zone)


def test_a_huge_zone_is_counted_by_its_lines():
    for part in [
        "BEGIN;X=1:STANDARD\r\nEND:STANDARD\r\n",
        "BEGIN:STAND\r\n\r\n ARD\r\nEND:STANDARD\r\n",
        "BEGIN:STANDARD\r\nCOMMENT:BEGIN:VTIMEZONE\r\nEND:STANDARD\r\n",
    ]:
        assert oversized_zone("BEGIN:VTIMEZONE\r\n" + part * 60 + "END:VTIMEZONE\r\n"), part


@pytest.mark.parametrize("end", ["\r\n", "\n"], ids=["crlf", "lf"])
def test_many_blank_lines_do_not_hold_up_the_zone_check(end):
    began = time.perf_counter()
    assert not oversized_zone("BEGIN:VCALENDAR" + end * 128_000 + "x")
    assert time.perf_counter() - began < 1


def _with(old: str, new: str) -> bytes:
    return INVITE.replace(old.encode(), new.encode())


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("DTSTART;TZID=Europe/Berlin:20261210T100000", "DTSTART:garbage"),
        ("DTEND;TZID=Europe/Berlin:20261210T120000", "DTEND:garbage"),
        (
            "DTSTART;TZID=Europe/Berlin:20261210T100000",
            "DTSTART:20261210T100000Z\r\nDTSTART:20261211T100000Z",
        ),
        (
            "ORGANIZER;CN=Marcus Lindqvist:mailto:marcus@example.com",
            "ORGANIZER:mailto:a@example.com\r\nORGANIZER:mailto:b@example.com",
        ),
    ],
)
def test_a_broken_invitation_shows_the_mail_without_a_card(old, new):
    assert read_invite(parse(_with(old, new)), ADDRESS) is None


def test_an_invitation_with_a_duration_ends_after_it():
    raw = _with("DTEND;TZID=Europe/Berlin:20261210T120000\r\n", "DURATION:PT1H\r\n")
    invite = read_invite(parse(raw), ADDRESS)
    assert invite is not None and invite["end"] != invite["start"]
