"""C21: links without sign-in, Calendar's side. Only the digest is kept, the address is shown
once, one feed per person, board links for Calendar Admins only, and the hub's question by digest
answers at most once a minute per link."""

import hashlib
from datetime import date, timedelta

from sqlalchemy import select

from omnikrux.calendar import feed
from omnikrux.calendar.models import Link, Task
from tests.calendar.conftest import NOW
from tests.signin import as_person

API = "/api/calendar/links"
OPEN = "/internal/hub/open-link"


def dig(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


async def make(cal, headers=None, **body):
    return await cal.client.post(API, json=body, headers=headers)


async def rows(cal) -> list[Link]:
    async with cal.app.state.sessionmaker() as session:
        return list(await session.scalars(select(Link)))


async def test_feed_is_one_per_person_shown_once_and_only_its_digest_is_kept(cal):
    first = await make(cal, kind="feed", parts=["team", "tasks", "tasks"])
    assert first.status_code == 200, first.text
    made = first.json()
    assert len(made["secret"]) == 43 and made["parts"] == ["tasks", "team"]
    assert cal.hub.audits[-1]["action"] == "calendar_link_add"
    assert made["secret"] not in str(cal.hub.audits[-1])
    stored = await rows(cal)
    assert [r.secret_digest for r in stored] == [dig(made["secret"])]
    listed = (await cal.client.get(API)).json()
    assert listed["feed"]["id"] == made["id"] and "secret" not in listed["feed"]
    opened = await cal.client.post(OPEN, json={"digest": dig(made["secret"]), "kind": "feed"})
    assert opened.json()["known"] is True  # its answer is now cached
    again = (await make(cal, kind="feed", parts=["oncall"])).json()
    assert [r.id for r in await rows(cal)] == [again["id"]]  # the old address stops at once
    gone = await cal.client.post(OPEN, json={"digest": dig(made["secret"]), "kind": "feed"})
    assert gone.json() == {"known": False}
    assert (await make(cal, kind="feed", parts=[])).json()["detail"]["code"] == "no_parts"


async def test_a_viewer_has_a_feed_but_no_board_and_sees_no_boards(cal):
    viewer = as_person("calendar", "viewer", person="u-bo")
    assert (await make(cal, viewer, kind="feed", parts=["tasks"])).status_code == 200
    assert (await make(cal, viewer, kind="board", title="Ops")).status_code == 403
    board = (await make(cal, kind="board", title="Ops")).json()
    seen = (await cal.client.get(API, headers=viewer)).json()
    assert seen["boards"] is None and seen["feed"]["parts"] == ["tasks"]
    # someone else's feed or a board is not theirs to remove
    ada_feed = (await make(cal, kind="feed", parts=["tasks"])).json()
    assert (await cal.client.delete(f"{API}/{ada_feed['id']}", headers=viewer)).status_code == 404
    assert (await cal.client.delete(f"{API}/{board['id']}", headers=viewer)).status_code == 404
    assert (await cal.client.delete(f"{API}/{board['id']}")).status_code == 204
    assert cal.hub.audits[-1]["action"] == "calendar_link_remove"


async def test_board_links_have_a_title_an_end_and_a_limit(cal):
    assert (await make(cal, kind="board", title="  ")).json()["detail"]["code"] == "no_title"
    assert (await make(cal, kind="board", title="x" * 81)).status_code == 422
    assert (await make(cal, kind="board", title="Ops", days=366)).status_code == 422
    made = (await make(cal, kind="board", title=" Ops ")).json()
    assert made["title"] == "Ops"
    assert made["ends_at"] == (NOW + timedelta(days=30)).isoformat()
    for n in range(9):
        assert (await make(cal, kind="board", title=f"B{n}", days=365)).status_code == 200
    assert (await make(cal, kind="board", title="One more")).json()["detail"]["code"] == "too_many"
    cal.app.state.clock = lambda: NOW + timedelta(days=31)  # the first one ended
    assert (await make(cal, kind="board", title="One more")).status_code == 200
    assert len([r for r in await rows(cal) if r.kind == "board"]) == 10  # the ended one is gone


async def test_open_link_unknown_ended_or_wrong_kind_are_all_unknown(cal):
    board = (await make(cal, kind="board", title="Ops", days=1)).json()
    feed_link = (await make(cal, kind="feed", parts=["tasks"])).json()
    ask = cal.client.post
    assert (await ask(OPEN, json={"digest": "0" * 64, "kind": "board"})).json() == {"known": False}
    wrong = {"digest": dig(feed_link["secret"]), "kind": "board"}  # a feed never opens a board
    assert (await ask(OPEN, json=wrong)).json() == {"known": False}
    assert (await ask(OPEN, json={"digest": "nothex", "kind": "board"})).status_code == 422
    known = (await ask(OPEN, json={"digest": dig(board["secret"]), "kind": "board"})).json()
    assert known["known"] and known["person"] == "u-ada"
    cal.app.state.clock = lambda: NOW + timedelta(days=1, seconds=1)
    ended = await ask(OPEN, json={"digest": dig(board["secret"]), "kind": "board"})
    assert ended.json() == {"known": False}


async def add_task(cal, title, lane="todo", **more):
    async with cal.app.state.sessionmaker() as session:
        session.add(Task(id=f"t_{title[:8]}_{lane}", title=title, lane=lane, position=0, **more))
        await session.commit()


async def test_board_answer_has_titles_labels_and_dates_only(cal):
    await add_task(
        cal,
        "Renew <script>alert(1)</script>, now",
        label="certs",
        due_date=date(2026, 12, 9),
        notes="secret note",
        owner_id="u-bo",
        owner="Bo Brown",
    )
    await add_task(cal, "Old done", lane="done", updated_at=(NOW - timedelta(days=15)))
    await add_task(cal, "New done", lane="done", updated_at=(NOW - timedelta(days=2)))
    secret = (await make(cal, kind="board", title="Ops")).json()["secret"]
    got = (await cal.client.post(OPEN, json={"digest": dig(secret), "kind": "board"})).json()
    board = got["answer"]
    assert board["title"] == "Ops" and board["read_at"] == NOW.isoformat()
    tasks = {c["name"]: c["tasks"] for c in board["columns"]}
    assert tasks["To do"] == [
        {"title": "Renew <script>alert(1)</script>, now", "label": "certs", "due": "2026-12-09"}
    ]
    assert [t["title"] for t in tasks["Done"]] == ["New done"]  # done for 14 days only
    assert "secret note" not in str(got) and "Bo Brown" not in str(got) and "u-bo" not in str(got)


async def test_answers_are_worked_out_once_a_minute_and_used_is_written_hourly(cal, monkeypatch):
    secret = (await make(cal, kind="feed", parts=["tasks"])).json()["secret"]
    built = []
    real = feed.build

    async def counted(state, person, parts):
        built.append(person)
        return await real(state, person, parts)

    monkeypatch.setattr(feed, "build", counted)
    clock = {"t": 1000.0}
    monkeypatch.setattr("omnikrux.calendar.links.monotonic", lambda: clock["t"])
    body = {"digest": dig(secret), "kind": "feed"}
    for _ in range(5):  # a phone asking again and again
        got = (await cal.client.post(OPEN, json=body)).json()
        assert got["known"] and got["answer"].startswith("BEGIN:VCALENDAR")
    assert built == ["u-ada"]
    clock["t"] += 61
    await cal.client.post(OPEN, json=body)
    assert built == ["u-ada", "u-ada"]
    (row,) = await rows(cal)
    assert row.last_used_at is not None
    used = row.last_used_at
    cal.app.state.clock = lambda: NOW + timedelta(minutes=30)
    await cal.client.post(OPEN, json=body)
    assert (await rows(cal))[0].last_used_at == used  # not written again within the hour
    cal.app.state.clock = lambda: NOW + timedelta(hours=2)
    await cal.client.post(OPEN, json=body)
    assert (await rows(cal))[0].last_used_at != used


async def test_the_public_port_and_a_missing_join_key_never_reach_open_link(cal):
    import httpx

    async with httpx.AsyncClient(base_url=cal.base) as bare:
        got = await bare.post(OPEN, json={"digest": "0" * 64, "kind": "feed"})
    assert got.status_code in (401, 403)


async def test_a_token_can_neither_make_nor_remove_a_link(cal):
    from tests.calendar.test_time_off import machine

    mine = (await make(cal, kind="feed", parts=["tasks"])).json()
    for role, body in (
        ("viewer", {"kind": "feed", "parts": ["tasks"]}),
        ("admin", {"kind": "board", "title": "Board", "days": 7}),
    ):
        got = await cal.client.post(API, json=body, headers=machine("token", "u-ada", role))
        assert got.status_code == 403 and got.json()["detail"]["code"] == "people_only"
    gone = await cal.client.delete(
        f"{API}/{mine['id']}", headers=machine("token", "u-ada", "viewer")
    )
    assert gone.status_code == 403
    assert len(await rows(cal)) == 1
