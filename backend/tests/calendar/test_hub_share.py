"""X71: the agenda Calendar shares with the hub for one person."""

import asyncio
import re
from datetime import UTC, datetime

from omnikrux.calendar import hub_share
from omnikrux.hub.across import AgendaAnswer
from tests.calendar.test_events import cal_two  # noqa: F401 (fixture)
from tests.calendar.test_oncall import person, shifts
from tests.calendar.test_windows import MAINT, post
from tests.signin import as_person

URL = "/internal/hub/agenda?start=2026-12-01T00:00:00Z&end=2026-12-08T00:00:00Z"


async def test_agenda_has_meetings_shifts_and_windows(cal_two):  # noqa: F811
    ana = await person(cal_two, "Ana")
    await shifts(
        cal_two, person_ids=[ana], starts_at="2026-12-02T00:00:00Z", ends_at="2026-12-05T00:00:00Z"
    )
    await post(cal_two, **MAINT)
    freeze = await post(
        cal_two, kind="code_freeze", title="Holiday", start_date="2026-12-06", end_date="2026-12-06"
    )
    body = (await cal_two.client.get(URL)).json()
    AgendaAnswer.model_validate(body)
    by = {i["title"]: i for i in body["items"]}
    assert by["Standup"]["kind"] == "meeting" and by["Standup"]["shared"] is False
    assert by["Standup"]["detail"] == "Ops team"
    assert by["Standup"]["link"].startswith("#/calendar/event/acc_g%2Fops%2F")
    assert by["Ana is on call"]["shared"] is True and by["Ana is on call"]["kind"] == "on_call"
    assert by["Patch window"]["link"].startswith("#/calendar/window/")
    assert by["Holiday"]["start"].startswith("2026-12-06T00:00:00") and by["Holiday"][
        "end"
    ].startswith("2026-12-07T00:00:00")
    assert freeze.status_code == 200 and body["partial"] == []


async def test_nothing_without_access_and_bad_input(cal_two):  # noqa: F811
    nobody = as_person("calendar", None)
    assert (await cal_two.client.get(URL, headers=nobody)).json() == {"items": [], "partial": []}
    for bad in (
        "start=2026-12-01&end=2026-12-08T00:00:00Z",
        "start=x&end=y",
        "start=2026-12-08T00:00:00Z&end=2026-12-01T00:00:00Z",
    ):
        assert (await cal_two.client.get(f"/internal/hub/agenda?{bad}")).status_code == 400


async def test_an_account_that_cannot_be_read_is_a_gap(cal_two):  # noqa: F811
    cal_two.hub.accounts[1]["state"] = "sign_in_expired"
    body = (await cal_two.client.get(URL)).json()
    AgendaAnswer.model_validate(body)
    assert [g["name"] for g in body["partial"]] == ["acc_m@example.com"]
    assert "Standup" in [i["title"] for i in body["items"]]


async def test_long_text_still_validates(cal_two):  # noqa: F811
    cal_two.google.events["long_20261202T110000Z"] = {
        "id": "long_20261202T110000Z",
        "summary": "T" * 300,
        "location": "L" * 400,
        "start": {"dateTime": "2026-12-02T11:00:00Z"},
        "end": {"dateTime": "2026-12-02T12:00:00Z"},
    }
    body = (await cal_two.client.get(URL)).json()
    AgendaAnswer.model_validate(body)
    long = next(i for i in body["items"] if i["title"].startswith("TTT"))
    assert len(long["title"]) == 200 and len(long["detail"]) == 300


async def test_an_override_replaces_the_shift_it_covers(cal_two):  # noqa: F811
    ana, dan = await person(cal_two, "Ana"), await person(cal_two, "Dan")
    base = await shifts(
        cal_two, person_ids=[ana], starts_at="2026-12-02T00:00:00Z", ends_at="2026-12-05T00:00:00Z"
    )
    over = await shifts(
        cal_two,
        person_ids=[dan],
        starts_at="2026-12-03T00:00:00Z",
        ends_at="2026-12-04T00:00:00Z",
        override_of=base.json()[0]["id"],
    )
    assert over.status_code == 200, over.text
    body = (await cal_two.client.get(URL)).json()
    AgendaAnswer.model_validate(body)
    calls = sorted(
        (i["start"][:10], i["end"][:10], i["title"])
        for i in body["items"]
        if i["kind"] == "on_call"
    )
    assert calls == [
        ("2026-12-02", "2026-12-03", "Ana is on call"),
        ("2026-12-03", "2026-12-04", "Dan is on call"),
        ("2026-12-04", "2026-12-05", "Ana is on call"),
    ]


async def test_a_slow_sync_is_a_gap_and_keeps_shifts(cal_two, monkeypatch):  # noqa: F811
    ana = await person(cal_two, "Ana")
    await shifts(
        cal_two, person_ids=[ana], starts_at="2026-12-02T00:00:00Z", ends_at="2026-12-05T00:00:00Z"
    )

    async def slow(*_):
        await asyncio.sleep(1)

    monkeypatch.setattr(cal_two.app.state.events, "range", slow)
    monkeypatch.setattr(hub_share, "WAIT", 0.05)
    body = (await cal_two.client.get(URL)).json()
    AgendaAnswer.model_validate(body)
    assert [g["name"] for g in body["partial"]] == ["Calendar accounts"]
    assert [i["kind"] for i in body["items"]] == ["on_call"]


async def test_another_persons_meetings_stay_out(cal_two):  # noqa: F811
    cal_two.hub.reach["acc_g"] = {"u-ana"}
    cal_two.hub.reach["acc_m"] = {"u-ana"}
    bob = (await cal_two.client.get(URL, headers=as_person("calendar", person="u-bob"))).json()
    assert bob["items"] == []
    ana = (await cal_two.client.get(URL, headers=as_person("calendar", person="u-ana"))).json()
    assert "Standup" in [i["title"] for i in ana["items"]]


async def test_related_lists_windows_that_name_the_object(cal_two):  # noqa: F811
    from omnikrux.hub.across import RelatedAnswer

    old = {
        **MAINT,
        "title": "Old",
        "starts_at": "2020-01-01T00:00:00Z",
        "ends_at": "2020-01-01T01:00:00Z",
    }
    await post(
        cal_two, **{**MAINT, "starts_at": "2099-01-01T00:00:00Z", "ends_at": "2099-01-01T02:00:00Z"}
    )
    await post(cal_two, **old)
    await post(
        cal_two,
        kind="code_freeze",
        title="Freeze",
        start_date="2099-01-01",
        end_date="2099-01-02",
        systems=[{"name": "other"}],
    )
    url = "/internal/hub/related?kind=workload&cluster=c&namespace=n&name=DB1&workload_kind=Pod"
    body = (await cal_two.client.get(url)).json()
    RelatedAnswer.model_validate(body)
    assert [i["title"] for i in body["items"]] == ["Patch window"]  # named, not past
    assert body["items"][0]["group"] == "Maintenance" and "SECRET" not in str(body)
    gone = await cal_two.client.get(url, headers=as_person("calendar", None))
    assert gone.json() == {"items": [], "partial": []}


async def test_search_finds_my_events_by_title_or_place(cal_two):  # noqa: F811
    cal_two.app.state.clock = lambda: datetime(2026, 12, 5, tzinfo=UTC)
    found = (await cal_two.client.get("/internal/hub/search?q= STAND ")).json()
    assert [i["title"] for i in found["items"]] == ["Standup"] and found["items"][0][
        "group"
    ] == "Events"
    assert re.fullmatch(r"^#(/|kind=)\S{1,500}$", found["items"][0]["link"])
    assert (await cal_two.client.get("/internal/hub/search?q=zzz")).json()["items"] == []
    nobody = await cal_two.client.get(
        "/internal/hub/search?q=stand", headers=as_person("calendar", None)
    )
    assert nobody.json() == {"items": [], "partial": []}


async def test_search_never_shows_another_persons_calendar(cal_two):  # noqa: F811
    cal_two.app.state.clock = lambda: datetime(2026, 12, 5, tzinfo=UTC)
    cal_two.hub.reach["acc_g"] = {"u-other"}  # the Google account is not shared with u-ada
    url = "/internal/hub/search?q=stand"
    ada = await cal_two.client.get(url, headers=as_person("calendar", "viewer", "u-ada"))
    other = await cal_two.client.get(url, headers=as_person("calendar", "viewer", "u-other"))
    assert ada.json()["items"] == []
    assert [i["title"] for i in other.json()["items"]] == ["Standup"]


async def test_search_finds_open_and_done_tasks_for_who_may_see_them(cal_two):  # noqa: F811
    cal_two.app.state.clock = lambda: datetime(2026, 12, 5, tzinfo=UTC)
    tasks = "/api/calendar/tasks"
    done = (await cal_two.client.post(tasks, json={"title": "Rotate keys done"})).json()
    await cal_two.client.post(f"{tasks}/{done['id']}/move", json={"column": "done"})
    await cal_two.client.post(tasks, json={"title": "Rotate keys later", "due_date": "2026-12-09"})

    async def search(role):
        got = await cal_two.client.get(
            "/internal/hub/search", params={"q": "rotate"}, headers=as_person("calendar", role)
        )
        return got.json()["items"] if got.status_code == 200 else []

    found = [(i["title"], i["detail"]) for i in await search("viewer") if i["group"] == "Tasks"]
    assert found == [
        ("Rotate keys later", "Open, due 09 Dec 2026"),
        ("Rotate keys done", "Done, no due date"),
    ]
    assert await search(None) == []
    # done long ago: the board no longer loads it, so search does not offer it
    cal_two.app.state.clock = lambda: datetime(2027, 6, 1, tzinfo=UTC)
    assert [i["title"] for i in await search("viewer")] == ["Rotate keys later"]
