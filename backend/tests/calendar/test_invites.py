import asyncio

import httpx
import pytest_asyncio
from caldav import DAVClient

from tests.calendar.radicale_server import radicale
from tests.signin import as_person

ME = "ops@northwind.example.com"


def invite(seq: int = 0, title: str = "Quarterly DR test", uid: str = "uid-1") -> str:
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Test//EN\r\nMETHOD:REQUEST\r\nBEGIN:VEVENT\r\n"
        f"UID:{uid}\r\nSEQUENCE:{seq}\r\nDTSTAMP:20261201T000000Z\r\n"
        "DTSTART:20261210T100000Z\r\nDTEND:20261210T120000Z\r\n"
        f"SUMMARY:{title}\r\nORGANIZER;CN=Marcus:mailto:marcus@example.com\r\n"
        f"ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:{ME}\r\n"
        "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:other@example.com\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )


class Dav:
    def __init__(self, cal, calendar_url: str, base: str) -> None:
        self.cal, self.url, self.base = cal, calendar_url, base

    def stored(self) -> list[str]:
        client = DAVClient(
            url=f"{self.base}/ana/", username="ana", password="x", enable_rfc6764=False
        )
        try:
            return [o.data for o in client.calendar(url=self.url).events()]
        finally:
            client.close()

    async def choose(self, calendar_id: str | None = None):
        return await self.cal.client.put(
            "/api/calendar/invite-calendar",
            json={"account_id": "acc_d" if calendar_id else None, "calendar_id": calendar_id},
        )

    async def add(self, ics: str, answer: str = "accepted"):
        return await self.cal.client.post(
            "/internal/invites", json={"ics": ics, "answer": answer, "account_address": ME}
        )


@pytest_asyncio.fixture
async def dav(cal, tmp_path):
    with radicale(tmp_path / "radicale") as base:

        def prepare() -> str:
            principal = '<d:mkcol xmlns:d="DAV:"><d:set><d:prop><d:resourcetype><d:collection/>'
            principal += "<d:principal/></d:resourcetype></d:prop></d:set></d:mkcol>"
            httpx.request("MKCOL", f"{base}/ana/", content=principal).raise_for_status()
            body = '<c:mkcalendar xmlns:c="urn:ietf:params:xml:ns:caldav" xmlns:d="DAV:">'
            body += (
                "<d:set><d:prop><d:displayname>Work</d:displayname></d:prop></d:set></c:mkcalendar>"
            )
            httpx.request("MKCALENDAR", f"{base}/ana/work/", content=body).raise_for_status()
            client = DAVClient(
                url=f"{base}/ana/", username="ana", password="x", enable_rfc6764=False
            )
            url = str(client.principal().calendars()[0].url)
            client.close()
            return url

        url = await asyncio.to_thread(prepare)
        cal.hub.accounts.append(
            {
                "id": "acc_d",
                "provider": "caldav",
                "address": "ana@example.com",
                "name": "Ana",
                "state": "connected",
                "missing": [],
            }
        )
        cal.hub.creds["acc_d"] = {
            "kind": "password",
            "provider": "caldav",
            "address": "ana@example.com",
            "username": "ana",
            "password": "x",
            "caldav": {"url": f"{base}/ana/"},
        }
        yield Dav(cal, url, base)


async def test_no_calendar_chosen(dav):
    assert (await dav.cal.client.get("/internal/invites/ready")).json() == {"calendar_name": None}
    got = await dav.add(invite())
    assert got.status_code == 409 and got.json()["detail"]["code"] == "no_invite_calendar"
    assert dav.stored() == []


async def test_add_sets_partstat_and_the_same_uid_updates(dav):
    assert (await dav.choose(dav.url)).status_code == 200
    assert (await dav.cal.client.get("/internal/invites/ready")).json() == {"calendar_name": "Work"}
    got = await dav.add(invite(), "tentative")
    assert got.status_code == 201 and got.json()["calendar_name"] == "Work"
    (text,) = dav.stored()
    assert "METHOD" not in text and "TENTATIVE" in text
    again = await dav.add(invite(), "accepted")  # answering twice: one event
    assert again.status_code == 201
    (text,) = dav.stored()
    assert "ACCEPTED" in text and "TENTATIVE" not in text
    await dav.add(invite(seq=1, title="Moved test"))  # a newer SEQUENCE updates
    (text,) = dav.stored()
    assert "Moved test" in text
    await dav.add(invite(seq=0, title="Stale copy"))  # an older one never wins
    (text,) = dav.stored()
    assert "Moved test" in text and "Stale copy" not in text


async def test_audit_has_no_title(dav):
    await dav.choose(dav.url)
    await dav.add(invite(title="Secret merger"))
    assert dav.cal.hub.audits and "Secret merger" not in str(dav.cal.hub.audits)
    assert dav.cal.hub.audits[-1]["action"] == "calendar_event_add"


async def test_cancel_removes_only_what_is_there(dav):
    await dav.choose(dav.url)
    await dav.add(invite())
    cancel = {"uid": "uid-1", "organizer": "mailto:Marcus@example.com"}
    gone = await dav.cal.client.post("/internal/invites/cancel", json=cancel)
    assert gone.status_code == 204 and dav.stored() == []
    missing = await dav.cal.client.post("/internal/invites/cancel", json=cancel)
    assert missing.status_code == 404


async def test_cancel_from_someone_else_keeps_the_event(dav):
    await dav.choose(dav.url)
    await dav.add(invite())
    for organizer in ("eve@evil.test", ""):
        got = await dav.cal.client.post(
            "/internal/invites/cancel", json={"uid": "uid-1", "organizer": organizer}
        )
        assert got.status_code == 409 and len(dav.stored()) == 1


async def test_invite_without_organizer_never_overwrites_one_without(dav):
    await dav.choose(dav.url)
    bare = invite().replace("ORGANIZER;CN=Marcus:mailto:marcus@example.com\r\n", "")
    assert "ORGANIZER" not in bare
    assert (await dav.add(bare)).status_code == 201
    assert (await dav.add(bare.replace("Quarterly DR test", "Changed"))).status_code == 409
    assert "Changed" not in dav.stored()[0]


async def test_bad_invites(dav):
    await dav.choose(dav.url)
    for ics in ("nonsense", "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n", invite(uid="")):
        got = await dav.add(ics)
        assert got.status_code == 422 and got.json()["detail"]["code"] == "bad_invite"
    big = invite(title="x" * 2_000_000)
    assert (await dav.add(big)).status_code == 422


async def test_choice_lists_and_clears_and_follows_the_account(dav):
    listed = (await dav.cal.client.get("/api/calendar/invite-calendar")).json()
    assert listed["current"] is None and [c["name"] for c in listed["choices"]] == ["Work"]
    await dav.choose(dav.url)
    bad = await dav.cal.client.put(
        "/api/calendar/invite-calendar", json={"account_id": "acc_d", "calendar_id": "nope"}
    )
    assert bad.status_code == 404
    await dav.cal.client.post("/internal/accounts/acc_d/forget")  # the hub removed the account
    assert (await dav.cal.client.get("/internal/invites/ready")).json() == {"calendar_name": None}
    await dav.choose(dav.url)
    await dav.choose(None)
    assert (await dav.cal.client.get("/internal/invites/ready")).json() == {"calendar_name": None}


async def test_two_quick_accepts_make_one_event(dav):
    await dav.choose(dav.url)
    answers = await asyncio.gather(
        dav.add(invite(uid="uid-race"), "accepted"), dav.add(invite(uid="uid-race"), "accepted")
    )
    assert [a.status_code for a in answers] == [201, 201]
    assert len(dav.stored()) == 1


async def test_choice_counts_connected_accounts(dav):
    listed = (await dav.cal.client.get("/api/calendar/invite-calendar")).json()
    assert listed["connected"] == 1 and listed["unavailable"] == []


def with_lines(ics: str, lines: str) -> str:
    return ics.replace("END:VEVENT", lines + "END:VEVENT")


async def test_the_stored_copy_cannot_make_the_server_send_anything(dav):
    """SA-9: no copy where the user is the organizer, no alarms, files or extra guests."""
    await dav.choose(dav.url)
    mine = invite().replace("mailto:marcus@example.com", f"mailto:{ME.upper()}")
    got = await dav.add(mine)
    assert got.status_code == 422 and got.json()["detail"]["code"] == "bad_invite"
    assert dav.stored() == []
    alarm = "BEGIN:VALARM\r\nACTION:EMAIL\r\nTRIGGER:-PT5M\r\nSUMMARY:x\r\nDESCRIPTION:x\r\n"
    alarm += "ATTENDEE:mailto:victim@example.com\r\nEND:VALARM\r\n"
    rich = with_lines(invite(), f"ATTACH:https://evil.example.com/a.exe\r\n{alarm}")
    assert (await dav.add(rich)).status_code == 201
    (text,) = dav.stored()
    assert "VALARM" not in text and "ATTACH" not in text and "victim" not in text
    assert "other@example.com" not in text  # only the organizer and the user are kept
    assert f"mailto:{ME}" in text and "mailto:marcus@example.com" in text


async def test_dense_repeats_are_refused(dav):
    """SA-10: a rule that repeats every hour or faster never reaches the calendar."""
    await dav.choose(dav.url)
    for freq in ("SECONDLY", "MINUTELY", "HOURLY"):
        got = await dav.add(with_lines(invite(uid=f"u-{freq}"), f"RRULE:FREQ={freq}\r\n"))
        assert got.status_code == 422 and got.json()["detail"]["code"] == "bad_invite"
    for rule in ("FREQ=DAILY;INTERVAL=0", "FREQ=DAILY;COUNT=abc"):  # never ends; can't be read
        got = await dav.add(with_lines(invite(uid="u-odd"), f"RRULE:{rule}\r\n"))
        assert got.status_code == 422 and got.json()["detail"]["code"] == "bad_invite"
    assert dav.stored() == []
    daily = await dav.add(with_lines(invite(uid="u-daily"), "RRULE:FREQ=DAILY;COUNT=3\r\n"))
    assert daily.status_code == 201


async def test_an_invite_cannot_take_over_another_event(dav):
    """SA-28: the same UID from someone else keeps the event there; a bad SEQUENCE is a 422."""
    await dav.choose(dav.url)
    assert (await dav.add(invite())).status_code == 201
    other = invite(seq=9, title="Taken over").replace("marcus@example.com", "mallory@example.com")
    got = await dav.add(other)
    assert got.status_code == 409 and got.json()["detail"]["code"] == "invite_conflict"
    (text,) = dav.stored()
    assert "Quarterly DR test" in text and "Taken over" not in text
    odd = invite(uid="u-odd").replace("SEQUENCE:0", "SEQUENCE:abc")
    got = await dav.add(odd)
    assert got.status_code == 422 and got.json()["detail"]["code"] == "bad_invite"


async def test_one_changed_occurrence_keeps_the_series_it_belongs_to(dav):
    """CA-135: an update for next week's meeting must not replace the whole weekly series."""
    await dav.choose(dav.url)
    weekly = with_lines(invite(uid="u-series"), "RRULE:FREQ=WEEKLY;COUNT=4\r\n")
    assert (await dav.add(weekly)).status_code == 201
    moved = invite(seq=1, uid="u-series", title="Moved week").replace(
        "DTSTART:20261210T100000Z\r\nDTEND:20261210T120000Z",
        "RECURRENCE-ID:20261217T100000Z\r\nDTSTART:20261217T140000Z\r\nDTEND:20261217T160000Z",
    )
    assert (await dav.add(moved)).status_code == 201
    (text,) = dav.stored()
    text = text.replace("\r\n", "\n")
    assert "RRULE:FREQ=WEEKLY;COUNT=4" in text and "SUMMARY:Quarterly DR test" in text
    assert "RECURRENCE-ID:20261217T100000Z" in text and "DTSTART:20261217T140000Z" in text
    assert text.count("BEGIN:VEVENT") == 2
    again = moved.replace("Moved week", "Moved twice").replace("SEQUENCE:1", "SEQUENCE:2")
    assert (await dav.add(again)).status_code == 201  # the same occurrence changes again
    (text,) = dav.stored()
    assert text.count("BEGIN:VEVENT") == 2 and "Moved twice" in text


async def test_an_invite_never_lands_in_a_calendar_the_person_may_not_use(dav):
    assert (await dav.choose(dav.url)).status_code == 200
    dav.cal.hub.reach["acc_d"] = {"u-ana"}  # the chosen calendar is Ana's alone
    body = {"ics": invite(), "answer": "accepted", "account_address": ME}
    bo = as_person("calendar", "operator", "u-bo")
    refused = await dav.cal.client.post("/internal/invites", json=body, headers=bo)
    assert (refused.status_code, refused.json()["detail"]["code"]) == (409, "no_invite_calendar")
    assert dav.stored() == []
    reader = as_person("calendar", "viewer", "u-ana")  # Ana's calendar, but Ana only reads
    refused = await dav.cal.client.post("/internal/invites", json=body, headers=reader)
    assert refused.json()["detail"]["code"] == "no_invite_calendar" and dav.stored() == []
    ana = as_person("calendar", "operator", "u-ana")
    assert (
        await dav.cal.client.post("/internal/invites", json=body, headers=ana)
    ).status_code == 201
    # Bo's settings never show which of Ana's calendars was chosen
    seen = (await dav.cal.client.get("/api/calendar/invite-calendar", headers=bo)).json()
    assert (seen["current"], seen["chosen_elsewhere"]) == (None, True)
    seen = (await dav.cal.client.get("/api/calendar/invite-calendar", headers=ana)).json()
    assert seen["current"]["account_id"] == "acc_d" and not seen["chosen_elsewhere"]
