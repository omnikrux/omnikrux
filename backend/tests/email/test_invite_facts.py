"""E17: facts about invitations, and what Today shows from them."""

from datetime import UTC, timedelta

from sqlalchemy import delete, select, update

from omnikrux.email import cache, invites
from omnikrux.email.models import HeaderRow, InviteAnswerRow, InviteFactRow, JobRow
from omnikrux.email.providers import Endpoints, ProviderError
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.signin import as_person

ADDRESS = "ops@northwind.example.com"


def ics(
    uid="u1", seq=0, start="20990101T100000Z", end="20990101T110000Z", method="REQUEST", own=""
):
    return (
        f"From: Marcus <marcus@example.com>\r\nTo: {ADDRESS}\r\nSubject: x\r\n"
        "Date: Wed, 02 Dec 2026 09:00:00 +0000\r\nMIME-Version: 1.0\r\n"
        'Content-Type: multipart/alternative; boundary="B"\r\n\r\n--B\r\n'
        "Content-Type: text/plain\r\n\r\nhi\r\n--B\r\n"
        f"Content-Type: text/calendar; method={method}\r\n\r\n"
        f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//T//EN\r\nMETHOD:{method}\r\nBEGIN:VEVENT\r\n"
        f"UID:{uid}\r\nSEQUENCE:{seq}\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:{start}\r\nDTEND:{end}\r\n"
        "SUMMARY:Sync\r\nORGANIZER:mailto:marcus@example.com\r\n"
        f"ATTENDEE;PARTSTAT={own or 'NEEDS-ACTION'}:mailto:{ADDRESS}\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n--B--\r\n"
    ).encode()


class Server:
    def __init__(self, raws: dict, broken_after: int | None = None) -> None:
        self.raws, self.asked, self.broken_after = raws, [], broken_after

    async def raw(self, message_id: str) -> bytes:
        if self.broken_after is not None and len(self.asked) >= self.broken_after:
            raise ProviderError("unreachable", "down")
        self.asked.append(message_id)
        return self.raws[message_id]


async def synced(client, fake_hub, graph, n: int, **fields) -> list[str]:
    fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
    fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
    ids = [graph.add(subject=f"Meeting {i}", **fields) for i in range(n)]
    await client.email.state.sync.sync_account("acc_1")
    state = client.email.state
    async with state.sessionmaker() as session, session.begin():
        await session.execute(update(HeaderRow).values(invite=True))
    return ids


async def facts(client) -> dict:
    async with client.email.state.sessionmaker() as session:
        return {f.message_id: f for f in await session.scalars(select(InviteFactRow))}


async def step(client, server, own=ADDRESS):
    state = client.email.state
    await invites.read_missing_facts(state.sessionmaker, state.now(), server, "acc_1", own)


async def test_facts_are_read_in_rounds_of_twenty_and_a_bad_mail_is_not_read_again(
    start_email, fake_hub
):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        ids = await synced(client, fake_hub, graph, 22)
        raws = {m: ics(uid=m) for m in ids}
        raws[ids[0]] = b"not a mail \xff"
        server = Server(raws)
        await step(client, server)
        assert len(server.asked) == 20 and len(await facts(client)) == 20
        await step(client, server)
        assert len(server.asked) == 22 and len(await facts(client)) == 22
        bad = (await facts(client))[ids[0]]
        assert bad.uid == "" or bad.uid == ids[0]
        await step(client, server)  # nothing is read twice
        assert len(server.asked) == 22


async def test_a_server_that_stops_answering_keeps_what_was_read(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        ids = await synced(client, fake_hub, graph, 5)
        server = Server({m: ics(uid=m) for m in ids}, broken_after=2)
        try:
            await step(client, server)
        except ProviderError:
            pass
        assert len(await facts(client)) == 2


async def test_an_unparseable_mail_is_stored_as_not_open(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        (mid,) = await synced(client, fake_hub, graph, 1)
        await step(client, Server({mid: b"Subject: plain\r\n\r\nno invitation"}))
        assert (await facts(client))[mid].uid == ""


async def test_deleting_the_account_deletes_its_facts(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        (mid,) = await synced(client, fake_hub, graph, 1)
        await step(client, Server({mid: ics()}))
        assert await facts(client)
        async with client.email.state.sessionmaker() as session, session.begin():
            await cache.forget(session, "acc_1")
        assert not await facts(client)


async def today(client, who="u-ada"):
    got = await client.get("/internal/hub/attention", headers=as_person("email", "viewer", who))
    assert got.status_code == 200
    return got.json()["items"]


async def test_today_lists_only_open_invitations_once(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        ids = await synced(client, fake_hub, graph, 7)
        late = (ids[0], ids[1])  # an invitation and its update
        mails = {
            ids[0]: ics(uid="a", seq=0),
            ids[1]: ics(uid="a", seq=1, start="20990102T100000Z", end="20990102T110000Z"),
            ids[2]: ics(uid="b"),  # then cancelled
            ids[3]: ics(uid="b", seq=1, method="CANCEL"),
            ids[4]: ics(uid="c", own="ACCEPTED"),  # answered in another program
            ids[5]: ics(uid="d", start="20200101T100000Z", end="20200101T110000Z"),  # over
            ids[6]: ics(uid="e"),  # answered here
        }
        await step(client, Server(mails))
        async with client.email.state.sessionmaker() as session, session.begin():
            session.add(
                InviteAnswerRow(
                    account_id="acc_1",
                    message_id=ids[6],
                    uid="e",
                    start="",
                    answer="accepted",
                    in_calendar=False,
                )
            )
        items = await today(client)
        assert [i["id"] for i in items] == ["invite:acc_1:a"]
        assert items[0]["label"] == "Invitation" and items[0]["severity"] == "info"
        assert items[0]["at"].startswith("2099-01-02")  # the updated time
        assert late


async def test_today_shows_nothing_from_a_mailbox_the_person_may_not_open(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        (mid,) = await synced(client, fake_hub, graph, 1)
        await step(client, Server({mid: ics()}))
        async with client.email.state.sessionmaker() as session, session.begin():
            session.add(
                JobRow(
                    kind="send_later",
                    account_id="acc_1",
                    message_id="d1",
                    folder_id=None,
                    due_at=client.email.state.now().replace(tzinfo=None),
                    tz="UTC",
                    state="failed",
                    note=None,
                    created_at=client.email.state.now(),
                )
            )
        fake_hub.reach["acc_1"] = {"u-other"}
        assert await today(client, "u-ada") == []
        mine = await today(client, "u-other")
        assert [i["label"] for i in mine] == ["Mail not sent", "Invitation"]
        assert mine[0]["link"] == "#/email/scheduled" and mine[0]["severity"] == "warning"
        # a mailbox that needs signing in again is hidden as well
        fake_hub.reach.pop("acc_1")
        fake_hub.accounts[0]["state"] = "sign_in_expired"
        assert await today(client, "u-other") == []


async def test_today_ignores_a_pending_or_done_scheduled_mail(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        await synced(client, fake_hub, graph, 0)
        async with client.email.state.sessionmaker() as session, session.begin():
            for state in ("pending", "done", "unsure"):
                session.add(
                    JobRow(
                        kind="send_later",
                        account_id="acc_1",
                        message_id=state,
                        folder_id=None,
                        due_at=client.email.state.now().replace(tzinfo=None) + timedelta(days=1),
                        tz="UTC",
                        state=state,
                        note=None,
                        created_at=client.email.state.now(),
                    )
                )
        assert [i["id"][:7] for i in await today(client)] == ["mailjob"]
        assert UTC


async def test_a_moved_meeting_is_listed_again_and_a_deleted_cancellation_still_ends_one(
    start_email, fake_hub
):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        ids = await synced(client, fake_hub, graph, 4)
        mails = {
            ids[0]: ics(uid="m", seq=0),  # answered, then the organizer moved it
            ids[1]: ics(uid="m", seq=1, start="20990103T100000Z", end="20990103T110000Z"),
            ids[2]: ics(uid="x", seq=0),
            ids[3]: ics(uid="x", seq=1, method="CANCEL"),
        }
        await step(client, Server(mails))
        async with client.email.state.sessionmaker() as session, session.begin():
            session.add(
                InviteAnswerRow(
                    account_id="acc_1",
                    message_id=ids[0],
                    uid="m",
                    start="2099-01-01T10:00:00+00:00",
                    answer="accepted",
                    in_calendar=False,
                )
            )
            await session.execute(
                delete(HeaderRow).where(HeaderRow.message_id == ids[3])  # the cancellation is gone
            )
        items = await today(client)
        assert [i["id"] for i in items] == ["invite:acc_1:m"]


async def test_hostile_numbers_and_times_make_a_mail_unread_not_a_broken_mailbox(
    start_email, fake_hub
):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        ids = await synced(client, fake_hub, graph, 3)
        far = ics(uid="far", seq=99999999999999999999999)
        early = ics(uid="early").replace(
            b"DTSTART:20990101T100000Z", b"DTSTART;TZID=Europe/Berlin:00010101T000000"
        )
        await step(client, Server({ids[0]: far, ids[1]: early, ids[2]: ics(uid="fine")}))
        rows = await facts(client)
        assert rows[ids[0]].uid == "" and rows[ids[1]].uid == "" and rows[ids[2]].uid == "fine"
        assert [i["id"] for i in await today(client)] == ["invite:acc_1:fine"]


async def test_a_failed_fact_write_does_not_stop_a_sync_step(start_email, fake_hub, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        (mid,) = await synced(client, fake_hub, graph, 1)
        monkeypatch.setattr(invites, "save_facts", broken)
        server = Server({mid: ics(uid="a")})
        await client.email.state.sync._invite_facts(server, "acc_1", ADDRESS)  # no error
        assert await today(client) == []


async def test_hostile_mails_and_a_failed_fact_write_still_open(start_email, fake_hub, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        far = graph.add(_raw=ics(uid="far", seq=99999999999999999999999))
        long = graph.add(
            _raw=ics(uid="long", start="99991231T100000Z").replace(
                b"DTEND:20990101T110000Z", b"DURATION:P2D"
            )
        )
        await client.email.state.sync.sync_account("acc_1")
        for mid in (far, long):
            assert (await client.get(f"/api/email/threads/acc_1/t?ids={mid}")).status_code == 200
        monkeypatch.setattr(invites, "save_facts", broken)
        assert (await client.get(f"/api/email/threads/acc_1/t?ids={far}")).status_code == 200
