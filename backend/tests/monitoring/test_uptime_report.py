"""The monthly uptime mail (M29): once a month, from the 1st after 08:00 until the 7th, only
through an email contact point, and never twice."""

import asyncio
from datetime import UTC, datetime

import pytest

from omnikrux.monitoring.alerts.contact_points.types import DeliveryFailed
from omnikrux.monitoring.checks import report
from tests.monitoring.test_checks import API, GOOD, made
from tests.monitoring.test_contact_points import BASE, email_body

REPORT = f"{API}/report"


def t(day, hour=9, month=2):
    return datetime(2027, month, day, hour, tzinfo=UTC)


@pytest.fixture
def sent(monitoring_app, monkeypatch):
    """The mails that would go out."""
    _, app = monitoring_app
    mails: list = []

    async def deliver(cp, message):
        await asyncio.sleep(0)
        mails.append(message)

    monkeypatch.setattr(app.state.monitoring.senders.senders["email"], "deliver", deliver)
    monkeypatch.setattr(report, "RETRY_WAIT", 0)
    return mails


async def turned_on(http, app):
    cp = (await http.post(BASE, json=email_body())).json()["id"]
    await http.put(REPORT, json={"on": True, "contact_point_id": cp})
    # turning it on marks last month as done; step back one so January is the month due
    await app.state.monitoring.uptime_report._save(last_sent="2026-12")
    return cp


async def one_check(app):
    s = app.state.monitoring
    c = await made(s, name="Shop <b>")
    await s.checks.record(c.id, GOOD, datetime(2027, 1, 5, 10, tzinfo=UTC))
    await s.checks.record(c.id, GOOD, datetime(2027, 1, 5, 10, 5, tzinfo=UTC))


async def test_off_until_turned_on_and_a_start_after_the_first_sends_once(monitoring_app, sent):
    http, app = monitoring_app
    await one_check(app)
    r = app.state.monitoring.uptime_report
    await r.tick(t(3))
    assert sent == [] and (await http.get(REPORT)).json()["on"] is False
    await turned_on(http, app)
    await asyncio.gather(r.tick(t(3)), r.tick(t(3)))  # two starts at the same moment
    await r.tick(t(4))
    assert len(sent) == 1
    assert (await http.get(REPORT)).json()["last_sent"] == "2027-01"
    body = sent[0].get_body(("html",)).get_content()
    assert "Shop &lt;b&gt;" in body and "Shop <b>" not in body
    assert sent[0]["Subject"] == "Website uptime, January 2027"


@pytest.mark.parametrize(("day", "hour"), [(1, 7), (8, 9)])
async def test_not_before_08_on_the_1st_and_not_after_the_7th(monitoring_app, sent, day, hour):
    http, app = monitoring_app
    await one_check(app)
    await turned_on(http, app)
    await app.state.monitoring.uptime_report.tick(t(day, hour))
    assert sent == []


async def test_the_month_is_marked_and_no_checks_send_nothing(monitoring_app, sent):
    http, app = monitoring_app
    await turned_on(http, app)
    await app.state.monitoring.uptime_report.tick(t(1, 8))
    assert sent == [] and (await http.get(REPORT)).json()["last_sent"] == "2027-01"


async def failing(app, monkeypatch, **kw):
    """A sender that always fails; returns the list of tries."""
    tries = []

    async def deliver(cp, message):
        tries.append(1)
        raise DeliveryFailed("The mail server did not answer", **kw)

    monkeypatch.setattr(app.state.monitoring.senders.senders["email"], "deliver", deliver)
    monkeypatch.setattr(report, "RETRY_WAIT", 0)
    return tries


async def test_a_failed_mail_makes_one_round_a_day_not_one_every_few_seconds(
    monitoring_app, monkeypatch
):
    http, app = monitoring_app
    await one_check(app)
    await turned_on(http, app)
    tries = await failing(app, monkeypatch)
    r = app.state.monitoring.uptime_report
    for s in range(0, 30, 5):  # the runner ticks every 5 seconds
        await r.tick(t(2).replace(second=s))
    assert len(tries) == 3
    shown = (await http.get(REPORT)).json()
    assert shown["last_sent"] == "2026-12" and "did not answer" in shown["last_error"]
    await r.tick(t(3))  # the next day tries again
    assert len(tries) == 6
    await r.tick(t(8))  # but never after the 7th
    assert len(tries) == 6


async def test_a_mail_some_recipients_got_counts_as_sent_and_is_not_sent_again(
    monitoring_app, monkeypatch
):
    http, app = monitoring_app
    await one_check(app)
    await turned_on(http, app)
    tries = await failing(app, monkeypatch, retry=False, delivered_some=True)
    r = app.state.monitoring.uptime_report
    await r.tick(t(2))
    await r.tick(t(3))
    assert len(tries) == 1
    shown = (await http.get(REPORT)).json()
    assert shown["last_sent"] == "2027-01" and "did not answer" in shown["last_error"]


async def test_a_mail_that_cannot_be_retried_is_tried_once_that_day(monitoring_app, monkeypatch):
    http, app = monitoring_app
    await one_check(app)
    await turned_on(http, app)
    tries = await failing(app, monkeypatch, retry=False)
    r = app.state.monitoring.uptime_report
    await r.tick(t(2))
    await r.tick(t(2, 10))
    assert len(tries) == 1
    assert (await http.get(REPORT)).json()["last_sent"] == "2026-12"
    await r.tick(t(3))
    assert len(tries) == 2


async def test_two_ticks_while_a_send_waits_between_tries_make_one_round(
    monitoring_app, monkeypatch
):
    http, app = monitoring_app
    await one_check(app)
    await turned_on(http, app)
    tries = await failing(app, monkeypatch)
    monkeypatch.setattr(report, "RETRY_WAIT", 0.05)
    r = app.state.monitoring.uptime_report
    await asyncio.gather(r.tick(t(2)), r.tick(t(2)), r.tick(t(2)))
    assert len(tries) == 3


async def test_an_unexpected_error_gives_the_month_back(monitoring_app, monkeypatch):
    http, app = monitoring_app
    await one_check(app)
    await turned_on(http, app)

    async def boom(cp, message):
        raise RuntimeError("disk gone")

    monkeypatch.setattr(app.state.monitoring.senders, "send_email", boom)
    await app.state.monitoring.uptime_report.tick(t(2))
    assert (await http.get(REPORT)).json()["last_sent"] == "2026-12"


async def test_send_now_makes_one_try(monitoring_app, monkeypatch):
    http, app = monitoring_app
    await one_check(app)
    cp = (await http.post(BASE, json=email_body())).json()["id"]
    await http.put(REPORT, json={"on": False, "contact_point_id": cp})
    tries = await failing(app, monkeypatch)
    r = await http.post(f"{REPORT}/send")
    assert r.status_code == 502 and len(tries) == 1


async def test_a_deleted_contact_point_turns_it_off_and_says_so(monitoring_app, sent):
    http, app = monitoring_app
    cp = await turned_on(http, app)
    await app.state.monitoring.contact_points.delete(cp)
    shown = (await http.get(REPORT)).json()
    assert shown["on"] is False and "deleted" in shown["last_error"]


async def test_only_an_email_contact_point_can_be_picked_and_send_now_sends(monitoring_app, sent):
    http, app = monitoring_app
    hook = await http.post(
        BASE,
        json={
            "name": "Hook",
            "type": "webhook",
            "settings": {},
            "secrets": {"url": "https://x.test/h"},
        },
    )
    wrong = await http.put(
        REPORT, json={"on": True, "contact_point_id": hook.json().get("id", "x")}
    )
    assert wrong.status_code == 422
    assert (await http.post(f"{REPORT}/send")).status_code == 409  # no contact point yet
    await one_check(app)
    cp = (await http.post(BASE, json=email_body())).json()["id"]
    assert (await http.put(REPORT, json={"on": False, "contact_point_id": cp})).status_code == 200
    assert (await http.post(f"{REPORT}/send")).status_code == 200
    assert len(sent) == 1


async def test_sending_by_hand_counts_as_sent_and_the_mail_says_incidents_include_planned_time(
    monitoring_app, sent
):
    http, app = monitoring_app
    await one_check(app)
    cp = (await http.post(BASE, json=email_body())).json()["id"]
    await http.put(REPORT, json={"on": True, "contact_point_id": cp})
    await app.state.monitoring.uptime_report._save(last_sent="2000-01")
    assert (await http.post(f"{REPORT}/send")).status_code == 200
    assert (await http.get(REPORT)).json()["last_sent"] == report.previous_month(datetime.now(UTC))
    assert "Incidents include planned time." in sent[0].get_body(("plain",)).get_content()
