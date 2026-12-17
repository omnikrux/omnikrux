"""X71: the agenda Calendar shares with the hub for one person."""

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
