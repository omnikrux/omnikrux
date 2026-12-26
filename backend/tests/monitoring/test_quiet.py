"""Quiet maintenance windows (M24): what Calendar says is quiet stays quiet, and only that."""

import asyncio
from datetime import timedelta

from omnikrux.appkit import HubUnreachable
from omnikrux.monitoring.alerts.evaluate import fingerprint
from omnikrux.monitoring.alerts.store import InstanceRecord
from omnikrux.monitoring.models import now
from omnikrux.monitoring.quiet import Ask, quiet_answer
from omnikrux.security.identity import Grant
from tests.monitoring.test_checks import BAD, fail, made, watching
from tests.monitoring.test_checks import T0 as STARTED
from tests.monitoring.test_hub_share import asked, person
from tests.monitoring.test_incidents import FakeHub, only, setup, watch

T0 = STARTED - timedelta(minutes=8)  # rounds older than the real clock, as in a long run


class Calendar(FakeHub):
    """The hub with Calendar's quiet windows behind the relay."""

    def __init__(self):
        super().__init__()
        self.reads = 0
        self.windows: list[dict] = []
        self.down: Exception | None = None

    async def call(self, method, path, body=None, **kw):
        if path == "/internal/relay/calendar/windows":
            self.reads += 1
            if self.down is not None:
                raise self.down
            return {"windows": self.windows}
        return await super().call(method, path, body)


def window(names, start, end, title="Patch night", id="w1"):
    return {
        "id": id,
        "title": title,
        "starts_at": start.isoformat(),
        "ends_at": end.isoformat(),
        "names": names,
    }


async def fire_in(app, rule, project):
    alerts = app.state.monitoring.alerts
    target_id = rule["targets"][0]["id"]
    labels = {"alertname": "API latency high", "project": project}
    at = now()
    await alerts.replace_instances(
        target_id,
        [
            InstanceRecord(
                target_id=target_id,
                fingerprint=fingerprint(labels),
                labels=labels,
                state="firing",
                active_since=at,
                fired_at=at,
                value=1.0,
                last_notified_at=None,
                silenced=False,
            )
        ],
    )
    await alerts.set_eval(
        target_id, state="firing", message=None, at=at, next_eval_at=None, failures=0
    )


async def test_a_check_in_a_quiet_window_opens_nothing_and_the_end_lets_it_open(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    # the window names it in other letters and with spaces around it
    hub.windows = [window(["  SHOP Database "], T0, T0 + timedelta(hours=1))]
    w = await watching(services)
    c = await made(services, name="shop database")
    other = await made(services, name="Other site", url="https://other.test/")
    await fail(services, c, T0)
    await fail(services, other, T0)
    await w.tick(T0 + timedelta(minutes=1))
    [inc] = await services.incidents.watched()
    assert inc.title == "Other site"  # only the named check is quiet
    await fail(services, c, T0 + timedelta(minutes=70))
    await w.tick(T0 + timedelta(minutes=71))
    assert sorted(i.title for i in await services.incidents.watched()) == [
        "Other site",
        "shop database",
    ]


async def test_an_open_incident_goes_quiet_and_goes_on_when_the_window_ends(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    w = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await w.tick(T0 + timedelta(minutes=1))
    [inc] = await services.incidents.watched()
    hub.windows = [window(["site"], T0, T0 + timedelta(minutes=30))]
    await w.tick(T0 + timedelta(minutes=11))
    await services.checks.record(c.id, BAD, T0 + timedelta(minutes=29))
    await w.tick(T0 + timedelta(minutes=29))
    await services.checks.record(c.id, BAD, T0 + timedelta(minutes=31))
    await w.tick(T0 + timedelta(minutes=31))
    said = [(e.kind, e.text) for e in await services.incidents.events(inc.id)]
    assert ("silenced", "Silenced by quiet window Patch night") in said
    assert ("silence_ended", "The silence ended and it still fires") in said


async def test_a_calendar_that_stops_answering_quiets_at_most_five_more_minutes(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    hub.windows = [window(["site"], T0, T0 + timedelta(hours=2))]
    w = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await w.tick(T0 + timedelta(minutes=1))  # read: quiet
    hub.down = HubUnreachable("ClientConnectorError")
    await w.tick(T0 + timedelta(minutes=3))  # not answering, the last answer still counts
    assert await services.incidents.watched() == []
    await services.checks.record(c.id, BAD, T0 + timedelta(minutes=7))
    await w.tick(T0 + timedelta(minutes=7))  # more than 5 minutes: alerts go out
    assert len(await services.incidents.watched()) == 1


async def test_an_unreadable_answer_also_ages_out_after_five_minutes(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    hub.windows = [window(["site"], T0, T0 + timedelta(hours=2))]
    assert await services.quiet.for_check(T0 + timedelta(minutes=1), "site")
    hub.down = ValueError("not json")
    assert await services.quiet.for_check(T0 + timedelta(minutes=3), "site")
    assert await services.quiet.for_check(T0 + timedelta(minutes=7), "site") is None


async def test_two_callers_at_once_both_see_the_window(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    hub.windows = [window(["site"], T0, T0 + timedelta(hours=2))]
    at = T0 + timedelta(minutes=1)
    one, two = await asyncio.gather(
        services.quiet.for_check(at, "site"), services.quiet.for_check(at, "site")
    )
    assert one and two


async def test_out_of_order_times_and_a_failing_calendar_cause_one_read(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    hub.windows = [window(["site"], T0, T0 + timedelta(hours=2))]
    hub.down = HubUnreachable("ClientConnectorError")
    for seconds in (5, 2, 4, 1, 3):
        await services.quiet.for_check(T0 + timedelta(seconds=seconds), "site")
    assert hub.reads == 1
    await services.quiet.for_check(T0 + timedelta(seconds=20), "site")  # too soon to try again
    assert hub.reads == 1
    hub.down = None
    assert await services.quiet.for_check(T0 + timedelta(seconds=40), "site")
    assert hub.reads == 2


async def test_an_older_calendar_quiets_nothing(monitoring_app):
    from omnikrux.appkit import HubAnswered

    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    hub.down = HubAnswered(400, {"code": "bad_relay_path"})
    w = await watching(services)
    c = await made(services)
    await fail(services, c, T0)
    await w.tick(T0 + timedelta(minutes=1))
    assert len(await services.incidents.watched()) == 1


async def test_a_rule_of_a_quiet_project_is_silenced_and_the_end_resumes_it(
    monitoring_app, linked_project
):
    name = linked_project.project_name
    t0 = now()
    hub = Calendar()  # the window is there before anything reads Calendar
    hub.windows = [window([name.upper()], t0 - timedelta(minutes=1), t0 + timedelta(minutes=30))]
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire_in(app, rule, name)
    w = watch(services)
    await w.tick(t0)
    assert await services.incidents.watched() == []  # quiet: no incident, nobody told
    assert hub.notices() == []
    hub.windows = []  # the window is over (the overview reads the real clock, so end it here)
    services.quiet._read_at = None
    await w.tick(t0 + timedelta(minutes=31))  # and it still fires
    row = await only(services)
    assert row.title == "API latency high"


async def test_a_rule_of_another_project_is_not_quiet(monitoring_app, linked_project):
    hub = Calendar()
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    t0 = now()
    hub.windows = [window(["somewhere else"], t0 - timedelta(minutes=1), t0 + timedelta(hours=1))]
    await fire_in(app, rule, linked_project.project_name)
    await watch(services).tick(t0)
    assert len(await services.incidents.watched()) == 1


async def test_a_renamed_check_is_not_quieted_and_the_form_is_told(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    hub.windows = [window(["shop-db"], T0, T0 + timedelta(hours=1))]
    w = await watching(services)
    c = await made(services, name="shop database")  # renamed: no longer "shop-db"
    await fail(services, c, T0)
    await w.tick(T0 + timedelta(minutes=1))
    assert len(await services.incidents.watched()) == 1  # the alert arrives
    answer = await quiet_answer(Ask(names=["shop-db", "shop database"]), asked(app, _operator()))
    assert answer == {"allowed": True, "known": ["shop database"]}  # the form says not found


async def test_names_are_told_only_to_someone_who_may_use_them(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    await made(services, name="shop database")
    answer = await quiet_answer(
        Ask(names=["shop database"]), asked(app, person(Grant("viewer", "monitoring")))
    )
    assert answer == {"allowed": False, "known": []}


def _operator():
    return person(Grant("operator", "monitoring"))


async def test_only_a_monitoring_operator_may_keep_things_quiet(monitoring_app):
    _, app = monitoring_app
    viewer = person(Grant("viewer", "monitoring"))
    nobody = person()
    for who, allowed in ((_operator(), True), (viewer, False), (nobody, False)):
        answer = await quiet_answer(Ask(names=[]), asked(app, who))
        assert answer["allowed"] is allowed


async def test_the_alert_list_says_which_window_keeps_it_quiet(monitoring_app, linked_project):
    name = linked_project.project_name
    t0 = now()
    hub = Calendar()
    hub.windows = [window([name], t0 - timedelta(minutes=1), t0 + timedelta(minutes=30))]
    http, app, _, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire_in(app, rule, name)
    [firing] = (await http.get("/api/monitoring/alerts/overview")).json()["firing"]
    assert (
        firing["silenced"] == 1
        and firing["quiet"] == "Quiet: Patch night"
        and firing["quiet_until"]
    )


async def test_an_older_time_far_from_the_last_read_does_not_read_again(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    hub = services.hub = Calendar()
    hub.windows = [window(["site"], T0, T0 + timedelta(hours=2))]
    for minutes in (30, 5, 20, 1):
        assert await services.quiet.for_check(T0 + timedelta(minutes=minutes), "site")
    assert hub.reads == 1
