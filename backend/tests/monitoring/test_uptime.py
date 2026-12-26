"""Uptime per website and month (M29): seconds are counted from each run, time that was not
measured is counted nowhere, and a check made late in the month says since when."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from omnikrux.monitoring.checks.store import cut
from omnikrux.monitoring.models import CheckDayRow
from tests.monitoring.test_checks import API, BAD, GOOD, made

JAN = "2027-01"


def t(day, hour=0, minute=0, month=1):
    return datetime(2027, month, day, hour, minute, tzinfo=UTC)


async def days(s):
    async with s.sessionmaker() as session:
        return list(await session.scalars(select(CheckDayRow)))


async def test_a_check_made_on_the_20th_says_since_and_is_not_a_full_month(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s)
    await s.checks.record(c.id, GOOD, t(20, 10))
    await s.checks.record(c.id, GOOD, t(20, 10, 5))
    [r] = await s.checks.uptime(JAN, t(31, 23, 59))
    assert (r["percent"], r["since"], r["incidents"]) == (100.0, "2027-01-20", 0)
    assert r["measured_percent"] < 1  # five minutes of the eleven whole days it has existed


async def test_the_day_counting_began_is_not_missed_time(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s, every_minutes=60)
    await s.checks.record(c.id, GOOD, t(30, 23))
    [r] = await s.checks.uptime(JAN, t(30, 23, 30))
    assert (r["percent"], r["measured_percent"]) == (None, None)  # nothing whole to speak of yet
    at = t(30, 23)
    while at <= t(31, 12):
        await s.checks.record(c.id, GOOD, at)
        at += timedelta(hours=1)
    [r] = await s.checks.uptime(JAN, t(31, 12))
    assert r["measured_percent"] == 100.0  # not the 23 hours before the first look


async def test_a_check_made_on_the_first_says_since(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s)
    await s.checks.record(c.id, GOOD, t(1, 20))
    await s.checks.record(c.id, GOOD, t(1, 20, 5))
    [r] = await s.checks.uptime(JAN, t(3, 0))
    assert r["since"] == "2027-01-01"  # the hours before 20:00 are not counted, so say it


async def test_time_over_midnight_is_shared_between_the_two_days(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s)
    await s.checks.record(c.id, GOOD, t(31, 23, 58))
    await s.checks.record(c.id, GOOD, t(1, 0, 3, month=2))
    assert {x.day: x.up for x in await days(s)} == {"2027-01-31": 120, "2027-02-01": 180}
    [feb] = await s.checks.uptime("2027-02", t(1, 12, month=2))
    assert feb["since"] is None  # it began on the 31st: February has no "since"


async def test_only_two_intervals_of_a_gap_are_counted(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s)  # every 5 minutes
    await s.checks.record(c.id, GOOD, t(10, 0))
    await s.checks.record(c.id, GOOD, t(10, 0, 5))
    await s.checks.record(c.id, GOOD, t(11, 0))  # OmniKrux was off for a day
    [r] = await s.checks.uptime(JAN, t(12, 0))
    assert sum(x.up for x in await days(s)) == 5 * 60 + 10 * 60  # not 24 hours
    assert r["percent"] == 100.0 and r["measured_percent"] < 5


async def test_down_time_counts_and_a_quiet_window_makes_it_planned(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s)
    await s.checks.record(c.id, GOOD, t(5, 0, 0))
    await s.checks.record(c.id, BAD, t(5, 0, 5))
    await s.checks.record(c.id, BAD, t(5, 0, 6))  # fails now (two in a row)
    await s.checks.record(c.id, BAD, t(5, 0, 11))  # 5 minutes down
    await s.checks.record(c.id, BAD, t(5, 0, 16), quiet=True)  # 5 minutes in a quiet window
    await s.checks.record(c.id, GOOD, t(5, 0, 21))  # 5 minutes down again
    [r] = await s.checks.uptime(JAN, t(6, 0))
    assert (r["down_seconds"], r["planned_seconds"]) == (600, 300)
    assert (r["incidents"], r["longest_seconds"]) == (1, 900)
    assert r["percent"] < 100


async def test_a_paused_check_counts_nothing_while_paused(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s)
    await s.checks.record(c.id, GOOD, t(5, 0, 0))
    await s.checks.change(c.id, {"paused": True}, t(5, 0, 1))
    await s.checks.record(c.id, GOOD, t(5, 0, 3))  # a call that was out while pausing
    await s.checks.change(c.id, {"paused": False}, t(5, 6, 0))
    await s.checks.record(c.id, GOOD, t(5, 6, 0))
    await s.checks.record(c.id, GOOD, t(5, 6, 5))
    assert sum(x.up for x in await days(s)) == 300  # only the five minutes after resuming


@pytest.mark.parametrize(("up", "down", "shown"), [(99999, 1, 99.99), (1, 0, 100.0), (2, 1, 66.66)])
def test_percent_is_cut_never_rounded_up(up, down, shown):
    assert cut(up, up + down) == shown


async def test_the_route_lists_websites_only_and_checks_the_month(monitoring_app):
    http, app = monitoring_app
    s = app.state.monitoring
    web = await made(s, name="Web")
    await s.checks.add(
        {
            "kind": "job",
            "name": "Job",
            "url": "",
            "every_minutes": 60,
            "grace_minutes": 5,
            "cert_days": 14,
            "severity": "critical",
            "paused": False,
            "expect_status": None,
            "expect_text": None,
        },
        t(1),
    )
    rows = (await http.get(f"{API}/uptime?month=2027-01")).json()
    assert [r["id"] for r in rows] == [web.id] and rows[0]["percent"] is None
    assert (await http.get(f"{API}/uptime?month=2027-13")).json()["detail"]["code"] == "bad_month"
    assert (await http.get(f"{API}/uptime")).status_code == 200


def test_a_float_never_lands_a_cent_low():
    assert cut(29, 100) == 29.0 and cut(5, 3) == 100.0 and cut(1, 3) == 33.33


async def test_a_day_without_a_stop_is_measured_100(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s)
    at = t(1, 0)
    while at <= t(3, 0):  # the runner looks a little after next_at each time
        await s.checks.record(c.id, GOOD, at)
        at += timedelta(seconds=300.4)
    [r] = await s.checks.uptime(JAN, t(3, 0))
    assert r["measured_percent"] == 100.0


async def test_the_hour_not_looked_at_yet_is_not_missed(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s, every_minutes=60)
    at = t(1, 0)
    while at <= t(2, 1):
        await s.checks.record(c.id, GOOD, at)
        at += timedelta(hours=1)
    [r] = await s.checks.uptime(JAN, t(2, 1, 59))
    assert r["measured_percent"] == 100.0


async def test_old_day_rows_go_with_any_look_of_the_day(monitoring_app):
    _, app = monitoring_app
    s = app.state.monitoring
    c = await made(s)
    async with s.sessionmaker.begin() as session:
        session.add(
            CheckDayRow(
                check_id=c.id, day="2020-01-01", up=1, down=0, planned=0, ms_sum=0, ms_count=0
            )
        )
    await s.checks.record(c.id, GOOD, t(3, 7, 7))
    assert "2020-01-01" not in {x.day for x in await days(s)}
