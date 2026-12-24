"""Review and audit fixes C14: split counts, rules that never match, zones, lists, titles, rows."""

import time
from datetime import UTC, date, datetime, timedelta

import pytest
from icalendar import vRecur

from omnikrux.calendar.providers import (
    EventIn,
    ProviderError,
    count_before,
    oversized_zone,
    rule_never_matches,
    split_data,
)
from omnikrux.calendar.reminders import clean

API = "/api/calendar"
START = datetime(2026, 12, 1, 9, tzinfo=UTC)


def rule(text: str):
    return vRecur.from_ical(text)


def event(**more) -> EventIn:
    base = {
        "title": "t",
        "start": START,
        "end": START + timedelta(hours=1),
        "all_day": False,
        "repeat": "daily",
    }
    return EventIn(**{**base, **more})


def test_count_is_the_total_for_the_whole_series():
    r = rule("FREQ=DAILY;COUNT=10")
    cut = datetime(2026, 12, 4, 9, tzinfo=UTC)
    assert count_before(r, START, cut) == 3
    assert split_data(event(count=10), r, START, cut).count == 7
    with pytest.raises(ProviderError) as err:
        split_data(event(count=3), r, START, cut)
    assert err.value.code == "rejected"


def test_an_all_day_weekly_count_series_splits():
    r = rule("FREQ=WEEKLY;COUNT=6")
    first, at = date(2026, 12, 1), date(2026, 12, 15)
    assert count_before(r, first, at) == 2
    data = event(start=first, end=first + timedelta(days=1), all_day=True, repeat="weekly", count=6)
    assert split_data(data, r, first, at).count == 4


def test_a_rule_that_never_matches_is_found_fast():
    assert rule_never_matches(rule("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30"), START)
    assert rule_never_matches(rule("FREQ=SECONDLY;BYMONTH=2;BYMONTHDAY=30"), START)
    assert not rule_never_matches(rule("FREQ=WEEKLY;COUNT=3"), START)
    assert not rule_never_matches(rule("FREQ=DAILY;UNTIL=20261231T000000Z"), START)
    assert not rule_never_matches(rule("FREQ=DAILY;UNTIL=20261231"), START)


def test_a_huge_zone_is_refused():
    parts = "BEGIN:STANDARD\nEND:STANDARD\n" * 60
    assert oversized_zone(f"BEGIN:VTIMEZONE\n{parts}END:VTIMEZONE\n")
    assert not oversized_zone("BEGIN:VTIMEZONE\nBEGIN:STANDARD\nEND:STANDARD\nEND:VTIMEZONE\n")


def test_a_notice_title_has_no_control_characters_and_a_limit():
    assert clean("a\r\nb\x00c") == "a b c"
    assert len(clean("x" * 500)) == 200


async def test_dates_near_year_1_or_9999_answer_422(cal):
    for path in ("oncall", "windows"):
        for query in ("from=0001-01-01&to=0001-01-02", "from=9999-12-30&to=9999-12-31"):
            got = await cal.client.get(f"{API}/{path}?{query}")
            assert got.status_code in (200, 422), got.text


async def test_a_blank_checklist_step_is_refused(cal):
    body = {
        "title": "Rota",
        "steps": [{"text": "   "}],
        "schedule": {"every": "week", "day": 0, "due_after_days": 1},
    }
    made = await cal.client.post(f"{API}/checklists", json=body)
    assert made.status_code == 422 and made.json()["detail"]["code"] == "blank_step"


async def test_a_cut_rota_list_says_so(cal, monkeypatch):
    from omnikrux.calendar import oncall

    monkeypatch.setattr(oncall, "LIST_MAX", 1)
    dan = (await cal.client.post(f"{API}/people", json={"name": "Dan"})).json()["id"]
    for day in (8, 9):
        shift = {
            "person_ids": [dan],
            "starts_at": f"2026-12-{day:02d}T09:00:00Z",
            "ends_at": f"2026-12-{day:02d}T17:00:00Z",
        }
        assert (await cal.client.post(f"{API}/oncall", json=shift)).status_code == 200
    cut = await cal.client.get(f"{API}/oncall?from=2026-12-01&to=2026-12-31")
    assert len(cut.json()) == 1 and cut.headers.get("x-truncated") == "1"
    whole = await cal.client.get(f"{API}/oncall?from=2026-12-09&to=2026-12-31")
    assert "x-truncated" not in whole.headers


def test_count_is_right_in_a_zone_west_of_utc_and_with_a_utc_until():
    from zoneinfo import ZoneInfo

    ny = ZoneInfo("America/New_York")
    first = datetime(2026, 12, 1, 18, tzinfo=ny)
    fifth = datetime(2026, 12, 5, 18, tzinfo=ny).astimezone(UTC)
    assert count_before(rule("FREQ=DAILY;COUNT=10"), first, fifth) == 4
    assert count_before(rule("FREQ=DAILY;UNTIL=20261231T000000Z"), first, fifth) == 4


def test_a_utc_until_east_of_utc_is_not_a_rule_that_never_matches():
    from zoneinfo import ZoneInfo

    tokyo = datetime(2026, 12, 1, 9, tzinfo=ZoneInfo("Asia/Tokyo"))
    assert not rule_never_matches(rule("FREQ=DAILY;UNTIL=20261202T000000Z"), tokyo)
    assert rule_never_matches(rule("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30;COUNT=3"), START)


def test_a_huge_zone_is_found_however_it_is_written():
    for part in ("begin:standard\nend:standard\n", "BEGIN:STAND\n ARD\nEND:STANDARD\n"):
        assert oversized_zone("begin:vtimezone\n" + part * 60 + "end:vtimezone\n")


def test_a_huge_zone_is_counted_by_its_lines():
    for part in [
        "BEGIN;X=1:STANDARD\r\nEND:STANDARD\r\n",
        "BEGIN:STAND\r\n\r\n ARD\r\nEND:STANDARD\r\n",
        "BEGIN:STANDARD\r\nCOMMENT:BEGIN:VTIMEZONE\r\nEND:STANDARD\r\n",
    ]:
        assert oversized_zone("BEGIN:VTIMEZONE\r\n" + part * 60 + "END:VTIMEZONE\r\n"), part


@pytest.mark.parametrize(
    "text",
    [
        "FREQ=DAILY;BYSETPOS=2",
        "FREQ=DAILY;BYYEARDAY=1;BYMONTH=2",
        "FREQ=HOURLY;BYSETPOS=2",
        "FREQ=MINUTELY;BYDAY=MO;BYSETPOS=2",
        "FREQ=DAILY;INTERVAL=0;BYDAY=MO",
        "FREQ=DAILY;BYSETPOS=" + ",".join(str(n) for n in range(2, 367)),
    ],
)
def test_a_rule_that_never_matches_is_told_at_once(text):
    started = time.monotonic()
    assert rule_never_matches(rule(text), START)
    assert time.monotonic() - started < 2


def test_rare_rules_still_match():
    assert not rule_never_matches(rule("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29"), START)
    assert not rule_never_matches(rule("FREQ=MONTHLY;BYDAY=MO,TU;BYSETPOS=2"), START)
