"""C21: the hub's `/calendar-feed/{secret}.ics` and `/shared-board/{secret}`: shut until an Admin
turns on "Links without sign-in", the person checked on every call, one 404 for every miss, the
secret never sent on or logged, and no cookie, cache or script."""

import json
import logging

import aiohttp
from fastapi import FastAPI

from omnikrux.appkit import secure_app
from omnikrux.config import Settings
from omnikrux.hub.models import HubSetting
from omnikrux.hub.open_links import BOARD_POLICY, board_page
from omnikrux.hub.people.credentials import digest, new_secret
from omnikrux.security.identity import Grant
from omnikrux.serve import HIDE_CALLBACK
from tests.hub.split import KEYS, bind, serving, split
from tests.hub.test_across import register

FEED, BOARD = new_secret(), new_secret()
ICS = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"
NASTY = '<script>alert("x")</script> & "quotes"'
ANSWER = {
    "title": NASTY,
    "read_at": "2026-12-02T10:00:00+00:00",
    "columns": [
        {
            "name": "To do",
            "tasks": [{"title": NASTY, "label": "<b>certs</b>", "due": "2026-12-09"}],
        },
        {"name": "Done", "tasks": []},
    ],
}


def calendar_fake(person: dict) -> FastAPI:
    """`person["id"]`: the account Calendar names for both links."""
    app = FastAPI()
    secure_app(app, Settings(join_key=KEYS["calendar"], in_container=False))
    app.state.seen = []

    @app.post("/internal/hub/open-link")
    async def open_link(body: dict):
        app.state.seen.append(body)
        links = {(digest(FEED), "feed"): ICS, (digest(BOARD), "board"): ANSWER}
        found = links.get((body["digest"], body["kind"]))
        if found is None:
            return {"known": False}
        return {"known": True, "person": person["id"], "answer": found}

    return app


async def take(method: str, url: str, **kw):
    async with aiohttp.ClientSession() as http, http.request(method, url, **kw) as r:
        return r.status, await r.text(), r


async def switch(s, on: bool) -> None:
    async with s.hub.state.sessionmaker() as session:
        await session.merge(HubSetting(key="open_links", value=json.dumps({"on": on})))
        await session.commit()


async def person_with_calendar(s, role: str = "admin") -> tuple[str, dict]:
    people = s.hub.state.people
    user = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
    grant = await people.add_grant("user", user.id, Grant(role, "calendar"))
    return user.id, grant


async def test_off_by_default_and_off_shuts_every_link_without_asking(tmp_path):
    async with split(tmp_path, apps=(), signed_in=False) as s:
        sock, person = bind(), {}
        fake = calendar_fake(person)
        async with serving(fake, [sock]):
            await register(s, "calendar", sock)
            person["id"], _ = await person_with_calendar(s)
            assert (await take("GET", f"{s.public}/calendar-feed/{FEED}.ics"))[0] == 404
            assert (await take("GET", f"{s.public}/shared-board/{BOARD}"))[0] == 404
            assert fake.state.seen == []  # shut means Calendar is never asked
            await switch(s, True)
            assert (await take("GET", f"{s.public}/calendar-feed/{FEED}.ics"))[0] == 200
            await switch(s, False)
            assert (await take("GET", f"{s.public}/calendar-feed/{FEED}.ics"))[0] == 404


async def test_feed_answer_headers_and_only_a_digest_is_sent(tmp_path):
    async with split(tmp_path, apps=(), signed_in=False) as s:
        sock, person = bind(), {}
        fake = calendar_fake(person)
        async with serving(fake, [sock]):
            await register(s, "calendar", sock)
            person["id"], _ = await person_with_calendar(s)
            await switch(s, True)
            status, text, r = await take("GET", f"{s.public}/calendar-feed/{FEED}.ics")
            assert (status, text) == (200, ICS)
            assert r.headers["content-type"] == "text/calendar; charset=utf-8"
            assert r.headers["cache-control"] == "private, no-store"
            assert r.headers["x-robots-tag"] == "noindex"
            assert r.headers["referrer-policy"] == "no-referrer"
            assert "set-cookie" not in r.headers
            assert fake.state.seen == [{"digest": digest(FEED), "kind": "feed"}]
            assert (await take("HEAD", f"{s.public}/calendar-feed/{FEED}.ics"))[0] == 200
            for method in ("POST", "PUT", "DELETE"):
                got = await take(method, f"{s.public}/calendar-feed/{FEED}.ics")
                assert got[0] == 405
            # a feed secret never opens the board and the other way round; no `.ics`, no feed
            asked = len(fake.state.seen)
            assert (await take("GET", f"{s.public}/shared-board/{FEED}"))[0] == 404
            assert (await take("GET", f"{s.public}/calendar-feed/{BOARD}.ics"))[0] == 404
            assert (await take("GET", f"{s.public}/calendar-feed/{FEED}"))[0] == 404
            assert len(fake.state.seen) == asked + 2  # a wrong shape never asks Calendar


async def test_turned_off_or_no_calendar_role_gives_the_same_404(tmp_path):
    async with split(tmp_path, apps=(), signed_in=False) as s:
        sock, person = bind(), {}
        async with serving(calendar_fake(person), [sock]):
            await register(s, "calendar", sock)
            person["id"], grant = await person_with_calendar(s)
            await switch(s, True)
            url = f"{s.public}/calendar-feed/{FEED}.ics"
            assert (await take("GET", url))[0] == 200
            await s.hub.state.people.remove_grant(grant["id"])  # lost Calendar
            missing = await take("GET", url)
            await s.hub.state.people.add_grant("user", person["id"], Grant("viewer", "calendar"))
            assert (await take("GET", url))[0] == 200
            await s.hub.state.people.remove_person(person["id"])  # the account is gone
            gone = await take("GET", url)
            never = await take("GET", f"{s.public}/calendar-feed/{new_secret()}.ics")
    assert missing[:2] == gone[:2] == never[:2] == (404, "There is no such address.")


async def test_board_page_is_text_with_no_script_and_misses_look_alike(tmp_path):
    async with split(tmp_path, apps=(), signed_in=False) as s:
        sock, person = bind(), {}
        async with serving(calendar_fake(person), [sock]):
            await register(s, "calendar", sock)
            person["id"], _ = await person_with_calendar(s)
            await switch(s, True)
            status, page, r = await take("GET", f"{s.public}/shared-board/{BOARD}")
            ended = await take("GET", f"{s.public}/shared-board/{new_secret()}")
            bad = await take("GET", f"{s.public}/shared-board/short")
    assert status == 200 and r.headers["content-type"] == "text/html; charset=utf-8"
    assert r.headers["content-security-policy"] == BOARD_POLICY
    assert "script-src" not in BOARD_POLICY and "default-src 'none'" in BOARD_POLICY
    assert "<script" not in page and "&lt;script&gt;" in page and "<b>" not in page
    assert (
        "Read only" in page and "Refreshes about every minute" in page and "Due 9 Dec 2026" in page
    )
    assert "set-cookie" not in r.headers and r.headers["cache-control"] == "private, no-store"
    assert ended[:2] == bad[:2] == (404, "There is no such address.")


async def test_a_board_link_needs_its_maker_to_still_be_admin(tmp_path):
    async with split(tmp_path, apps=(), signed_in=False) as s:
        sock, person = bind(), {}
        async with serving(calendar_fake(person), [sock]):
            await register(s, "calendar", sock)
            person["id"], _ = await person_with_calendar(s, "viewer")
            await switch(s, True)
            board = await take("GET", f"{s.public}/shared-board/{BOARD}")
            feed = await take("GET", f"{s.public}/calendar-feed/{FEED}.ics")
    assert board[:2] == (404, "There is no such address.") and feed[0] == 200


async def test_wrong_tries_lock_one_address_out(tmp_path):
    async with split(tmp_path, apps=(), signed_in=False) as s:
        sock = bind()
        async with serving(calendar_fake({"id": "nobody"}), [sock]):
            await register(s, "calendar", sock)
            await switch(s, True)
            codes = [
                (await take("GET", f"{s.public}/shared-board/{'a' * 43}"))[0] for _ in range(7)
            ]
    assert codes == [404] * 5 + [429] * 2


async def test_calendar_missing_gives_503(tmp_path):
    async with split(tmp_path, apps=(), signed_in=False) as s:
        await switch(s, True)
        assert (await take("GET", f"{s.public}/calendar-feed/{FEED}.ics"))[0] == 503


async def test_the_setting_is_read_by_anyone_signed_in_and_changed_by_an_admin(tmp_path):
    async with split(tmp_path, apps=()) as s:
        url = f"{s.public}/api/hub/open-links"
        status, text, _ = await take("GET", url)
        assert status == 200 and json.loads(text)["on"] is False
        assert json.loads(text)["address"]
        status, text, _ = await take("PUT", url, json={"on": True}, headers={"Origin": s.public})
        assert status == 200, text
        assert json.loads(text)["on"] is True
        status, text, _ = await take("GET", f"{s.public}/api/audit?action=open_links_change")
        assert status == 200 and json.loads(text)["records"], text


def test_the_board_page_escapes_every_field():
    page = board_page(ANSWER)
    assert NASTY not in page and page.count("<script") == 0
    assert "<title>&lt;script&gt;" in page


def test_the_access_log_never_holds_the_secret():
    for path in (f"/calendar-feed/{FEED}.ics", f"/shared-board/{BOARD}?a=b"):
        record = logging.LogRecord(
            "uvicorn.access",
            20,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("c", "GET", path, "1.1", 200),
            None,
        )
        HIDE_CALLBACK.filter(record)
        message = record.getMessage()
        assert FEED not in message and BOARD not in message and "/..." in message
