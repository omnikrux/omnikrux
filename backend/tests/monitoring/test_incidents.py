"""Incidents (X196a): one per firing target, the timeline, and telling who is on call step by
step. The watch is driven by `tick(at)` with fixed times: nothing here sleeps."""

import asyncio
import logging
import sqlite3
from datetime import timedelta

import pytest
from sqlalchemy import create_engine

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.db import MONITORING_CHAIN, upgrade_chain
from omnikrux.monitoring.hub_share import attention, everybody
from omnikrux.monitoring.incidents import store as incident_store
from omnikrux.monitoring.incidents.store import IncidentSettings, line
from omnikrux.monitoring.incidents.watch import IncidentWatch
from omnikrux.monitoring.models import IncidentRow, now
from omnikrux.security.identity import Grant
from tests.monitoring.test_hub_share import asked, fire, person
from tests.monitoring.test_rules_api import add_rule, monitoring_records, rule_body

API = "/api/monitoring/incidents"
ADDRESS = "fay@example.org"
FAY = {"id": "p1", "name": "Fay Lin"}
SAM = {"id": "p2", "name": "Sam Roe"}


class FakeHub:
    """The hub as Monitoring calls it: Calendar's on-call answer through the relay, the
    channels and notify. It knows an address, as the real hub does, and never gives it back."""

    def __init__(self, primary=FAY, secondary=SAM):
        self.on_call = {"primary": primary, "secondary": secondary, "configured": True}
        self.relay_error: Exception | None = None
        self.notify_fails = 0
        self.notify_error: Exception = HubUnreachable("ClientConnectorError")
        self.calls: list[tuple[str, str, dict | None]] = []

    async def call(self, method, path, body=None):
        if path == "/internal/changes":  # the change timeline, tested in test_servers.py
            return {"stored": 0}
        self.calls.append((method, path, body))
        if path == "/internal/relay/calendar/oncall":
            if self.relay_error is not None:
                raise self.relay_error
            return self.on_call
        if path == "/internal/relay/calendar/windows":
            return {"windows": []}
        if path == "/internal/channels":
            return {
                "channels": [{"id": "c1", "kind": "email", "name": "Ops mail", "is_default": True}],
                "default_id": "c1",
            }
        if path == "/internal/notify":
            if self.notify_fails:
                self.notify_fails -= 1
                raise self.notify_error
            if body.get("bell_only"):
                return {"results": []}
            message = f"Sent to {ADDRESS}".replace(ADDRESS, "the person's address")
            return {
                "results": [{"channel_id": "c1", "kind": "email", "ok": True, "message": message}],
                "told": "person",
            }
        raise AssertionError(path)

    def notices(self) -> list[dict]:
        return [b for m, p, b in self.calls if p == "/internal/notify"]


async def setup(monitoring_app, linked_project, *, hub=None, channel="c1", wait=5, **rule):
    http, app = monitoring_app
    services = app.state.monitoring
    services.hub = hub
    await services.incidents.put_settings(IncidentSettings(channel_id=channel, wait_minutes=wait))
    rule = (
        await add_rule(http, rule_body(linked_project.project_id, severity="critical", **rule))
    )["rule"]
    return http, app, services, rule


def watch(services) -> IncidentWatch:
    return IncidentWatch(services, services.incidents, enabled=False)


async def only(services):
    [row] = await services.incidents.watched()
    return row


async def kinds(services, id) -> list[str]:
    return [e.kind for e in await services.incidents.events(id)]


async def texts(services, id) -> list[str]:
    said = [e.text for e in await services.incidents.events(id)]
    assert said[0].startswith(("The alert fired", "Opened by"))
    return ["The alert fired" if t.startswith("The alert fired") else t for t in said]


async def test_primary_then_secondary_then_the_bell_and_then_it_stops(
    monitoring_app, linked_project
):
    hub = FakeHub()
    http, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    row = await only(services)
    assert (row.title, row.severity, row.target_id) == (
        "API latency high",
        "critical",
        rule["targets"][0]["id"],
    )
    [primary] = hub.notices()
    assert primary["on_call_person"] == "p1" and primary["channels"] == ["c1"]
    assert primary["title"] == "For Fay Lin: Incident: API latency high"
    assert primary["link"] == f"/#/monitoring/incidents/{row.id}"

    await w.tick(t0 + timedelta(minutes=4))
    assert len(hub.notices()) == 1  # not yet

    await w.tick(t0 + timedelta(minutes=5))
    secondary = hub.notices()[1]
    assert secondary["on_call_person"] == "p2"
    assert secondary["title"] == (
        f"For Sam Roe: You are Secondary. Fay was told at {t0:%H:%M} UTC and has not answered. "
        "Incident: API latency high"
    )

    await w.tick(t0 + timedelta(minutes=10))
    bell = hub.notices()[2]
    assert bell["bell_only"] is True and bell["level"] == "critical"
    assert bell["title"] == "Nobody has answered: API latency high"

    for minutes in (15, 60, 600):
        await w.tick(t0 + timedelta(minutes=minutes))
    assert len(hub.notices()) == 3
    assert await texts(services, row.id) == [
        "The alert fired",
        "Mailed Fay Lin",
        "Mailed Sam Roe",
        "Nobody has answered: a notice is in the bell",
    ]

    body = (await http.get(f"{API}/{row.id}")).json()
    assert set(body) == {
        "id", "title", "state", "severity", "opened_at", "taken_by", "taken_at", "ok_since",
        "closed_at", "closed_by", "what", "rule_id", "target_id", "project_name", "by_hand",
        "firing", "events", "instructions_url", "proof", "down_seconds", "link", "recovered",
        "on_status_page", "public_text", "status_page",
    }  # fmt: skip
    assert (body["state"], body["firing"], body["by_hand"]) == ("nobody", True, False)
    assert set(body["events"][0]) == {"id", "at", "kind", "who", "text"}


async def test_primary_takes_it_in_time_and_nobody_else_is_told(monitoring_app, linked_project):
    hub = FakeHub()
    http, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    row = await only(services)
    took = await http.post(f"{API}/{row.id}/take", json={})
    assert took.status_code == 200, took.text
    assert took.json()["state"] == "taken"
    await w.tick(t0 + timedelta(minutes=30))
    assert len(hub.notices()) == 1

    again = await http.post(f"{API}/{row.id}/take", json={})  # saw nobody, somebody has it
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "taken"
    assert again.json()["detail"]["by"] == took.json()["taken_by"]
    over = await http.post(f"{API}/{row.id}/take", json={"over": took.json()["taken_by"]})
    assert over.status_code == 200, over.text


async def test_two_takes_at_the_same_moment_one_wins(monitoring_app, linked_project):
    http, _app, services, _rule = await setup(monitoring_app, linked_project, hub=FakeHub())
    made = await http.post(API, json={"title": "Checkout down", "severity": "critical"})
    assert made.status_code == 201, made.text
    id = made.json()["id"]
    answers = await asyncio.gather(*(http.post(f"{API}/{id}/take", json={}) for _ in range(2)))
    assert sorted(a.status_code for a in answers) == [200, 409]
    assert (await kinds(services, id)).count("took") == 1


async def test_the_same_person_in_both_roles_is_told_once(monitoring_app, linked_project):
    hub = FakeHub(primary=FAY, secondary=FAY)
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    await w.tick(t0 + timedelta(minutes=5))
    row = await only(services)
    assert [n.get("on_call_person") for n in hub.notices()] == ["p1", None]  # then the bell
    assert "Secondary is Fay Lin, who was already told, so the next step goes on" in await texts(
        services, row.id
    )


async def test_nobody_on_call_goes_on_to_the_bell(monitoring_app, linked_project):
    # an override or a day off is Calendar's to work out: here it answers nobody (None)
    hub = FakeHub(primary=None, secondary=None)
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    await watch(services).tick(now())
    row = await only(services)
    assert [n.get("bell_only") for n in hub.notices()] == [True]
    assert await texts(services, row.id) == [
        "The alert fired",
        "Nobody is Primary on call now, so the next step goes on",
        "Nobody is Secondary on call now, so the next step goes on",
        "Nobody has answered: a notice is in the bell",
    ]


async def test_calendar_missing_or_the_hub_too_old_says_which(monitoring_app, linked_project):
    hub = FakeHub()
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    cases = [
        (HubAnswered(404, {"code": "app_not_installed"}), "Calendar is not installed"),
        (HubAnswered(503, {"code": "app_not_responding"}), "Calendar is not answering"),
        (HubAnswered(400, {"code": "bad_relay_path"}), "the hub or Calendar is too old"),
        (HubUnreachable("x"), "the hub is not answering"),
    ]
    for error, words in cases:
        hub.relay_error, hub.calls = error, []
        for row in await services.incidents.watched():  # start each case from a fresh one
            await services.incidents.change(row.id, {"closed_at": now(), "holds": None})
        await fire(app, rule)
        await watch(services).tick(now())
        [row] = [r for r in await services.incidents.watched() if r.closed_at is None]
        said = await texts(services, row.id)
        assert any(t.startswith("Nobody on call could be told: ") and words in t for t in said)
        assert said[-1] == "Nobody has answered: a notice is in the bell"
        assert [n.get("bell_only") for n in hub.notices()] == [True]


async def test_a_failed_message_is_tried_once_more_then_counts_as_done(
    monitoring_app, linked_project
):
    hub = FakeHub()
    hub.notify_fails = 2
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    await w.tick(t0 + timedelta(seconds=10))
    assert len(hub.notices()) == 1  # waits 30 seconds before the second try
    await w.tick(t0 + timedelta(seconds=30))
    row = await only(services)
    assert len(hub.notices()) == 3
    assert "Could not tell Fay Lin: the hub is not answering" in await texts(services, row.id)
    # counted as finished, so Secondary is told at once rather than minutes later
    assert hub.notices()[-1]["title"].startswith(
        "For Sam Roe: You are Secondary. Primary could not be told."
    )
    assert row.step == 2


async def test_a_restart_between_storing_a_step_and_sending_it(monitoring_app, linked_project):
    hub = FakeHub()
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    await watch(services).tick(t0)
    row = await only(services)
    # as if it stopped after claiming step 2 and before its message went out
    await services.incidents.change(
        row.id, {"sending": 2, "tries": 1, "next_at": t0 + timedelta(minutes=5)}
    )
    hub.calls = []
    await watch(services).tick(t0 + timedelta(minutes=5))  # a new process
    assert [n["on_call_person"] for n in hub.notices()] == ["p2"]  # sent, not forgotten
    row = await only(services)
    assert (row.step, row.sending) == (2, None)
    await watch(services).tick(t0 + timedelta(minutes=9))  # another restart, between steps
    assert len(hub.notices()) == 1
    await watch(services).tick(t0 + timedelta(minutes=10))
    assert [n.get("bell_only") for n in hub.notices()] == [None, True]


async def test_two_loops_at_once_open_one_incident_and_tell_once(monitoring_app, linked_project):
    hub = FakeHub()
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    await asyncio.gather(watch(services).tick(t0), watch(services).tick(t0))
    assert len(await services.incidents.watched()) == 1
    assert len(hub.notices()) == 1


async def test_a_silence_stops_the_steps_and_its_end_resumes_them(monitoring_app, linked_project):
    hub = FakeHub()
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    await fire(app, rule, silenced=True)
    await w.tick(t0 + timedelta(minutes=5))
    await w.tick(t0 + timedelta(minutes=20))
    assert len(hub.notices()) == 1
    await fire(app, rule)
    await w.tick(t0 + timedelta(minutes=21))
    row = await only(services)
    assert len(hub.notices()) == 2 and hub.notices()[1]["on_call_person"] == "p2"
    assert await kinds(services, row.id) == ["fired", "told", "silenced", "silence_ended", "told"]


async def test_back_to_ok_closes_by_itself_and_firing_again_opens_a_new_one(
    monitoring_app, linked_project
):
    hub = FakeHub()
    http, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    first = await only(services)
    await fire(app, rule, state="ok")
    await w.tick(t0 + timedelta(minutes=1))
    assert (await http.get(f"{API}/{first.id}")).json()["ok_since"] is not None
    await fire(app, rule)
    await w.tick(t0 + timedelta(minutes=2))  # firing again: the same incident
    await fire(app, rule, state="ok")
    await w.tick(t0 + timedelta(minutes=3))
    await w.tick(t0 + timedelta(minutes=33))
    closed = await services.incidents.get(first.id)
    assert closed.closed_at is not None and closed.holds is None
    assert (await http.get(f"{API}/{first.id}")).json()["recovered"] is True
    assert await kinds(services, first.id) == [
        "fired",
        "told",
        "ok",
        "firing_again",
        "ok",
        "closed",
    ]
    assert (await texts(services, first.id))[-1] == (
        "Closed by itself: back to OK and nobody had taken it"
    )
    await fire(app, rule)
    await w.tick(t0 + timedelta(minutes=34))
    [second] = await services.incidents.watched()
    assert second.id != first.id

    listed = (await http.get(API, params={"state": "closed"})).json()
    assert [i["id"] for i in listed["items"]] == [first.id] and listed["told"] == "on"


async def test_a_deleted_rule_writes_a_line_then_closes_after_30_minutes(
    monitoring_app, linked_project
):
    http, app, services, rule = await setup(monitoring_app, linked_project, hub=FakeHub())
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    row = await only(services)
    rules = "/api/monitoring/alerts/rules"
    review = (await http.get(f"{rules}/{rule['id']}/delete-review")).json()
    gone = await http.delete(f"{rules}/{rule['id']}", params={"token": review["token"]})
    assert gone.status_code == 200, gone.text
    await w.tick(t0 + timedelta(minutes=1))
    assert (await kinds(services, row.id))[-1] == "rule_deleted"
    await w.tick(t0 + timedelta(minutes=31))
    assert (await texts(services, row.id))[-1] == (
        "Closed by itself: the alert rule was deleted and nobody had taken it"
    )
    assert (await http.get(f"{API}/{row.id}")).json()["recovered"] is False


async def test_an_open_incident_by_hand_does_not_stop_the_round(monitoring_app, linked_project):
    hub = FakeHub()
    http, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    made = await http.post(API, json={"title": "Checkout down", "severity": "warning"})
    assert made.status_code == 201, made.text
    await fire(app, rule)
    await watch(services).tick(now())
    assert "For Fay Lin: Incident: API latency high" in [n["title"] for n in hub.notices()]


async def test_by_hand_notes_severity_close_and_the_audit(monitoring_app, linked_project):
    http, _app, services, _rule = await setup(monitoring_app, linked_project, hub=FakeHub())
    made = await http.post(API, json={"title": "  Checkout down ", "severity": "warning"})
    assert made.status_code == 201, made.text
    body = made.json()
    id = body["id"]
    assert (body["title"], body["by_hand"], body["firing"], body["state"]) == (
        "Checkout down",
        True,
        None,
        "nobody",
    )
    assert (await http.post(f"{API}/{id}/notes", json={"text": "x" * 2001})).status_code == 422
    assert (await http.post(f"{API}/{id}/notes", json={"text": "Looking"})).status_code == 201
    sev = await http.put(f"{API}/{id}/severity", json={"severity": "critical"})
    assert sev.json()["severity"] == "critical"
    shut = await http.post(f"{API}/{id}/close", json={"what": "Restarted the pods"})
    assert (shut.json()["state"], shut.json()["what"]) == ("fixed", "Restarted the pods")
    again = await http.post(f"{API}/{id}/close", json={})
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "closed")
    assert await kinds(services, id) == ["opened", "note", "severity", "closed"]

    no_tell = await http.post(API, json={"title": "Quiet", "severity": "info", "tell": False})
    assert (await kinds(services, no_tell.json()["id"])) == ["opened", "not_told"]

    actions = [
        r["action"] for r in await monitoring_records(http) if r["action"].startswith("incident")
    ]
    assert actions == [
        "incident_open",
        "incident_note",
        "incident_severity",
        "incident_close",
        "incident_open",
    ]


async def test_an_incident_link_stays_inside_omnikrux(monitoring_app, linked_project):
    http, app, _services, _ = await setup(monitoring_app, linked_project, hub=FakeHub())
    good = "#kind=pods?cluster=c1&namespace=shop&name=web-1"
    body = {"title": "Pod down", "severity": "warning"}
    made = await http.post(API, json={**body, "link": good})
    assert (made.status_code, made.json()["link"]) == (201, good)
    assert (await http.post(API, json={**body, "link": ""})).json()["link"] is None
    bad = (
        "https://evil.example/#/x",
        "javascript:alert(1)",
        "//evil.example",
        "#javascript:x",
        "#/a\nb",
        "#/a b",
        '#/"><script>',
        "#/" + "a" * 500,
    )
    for link in bad:
        refused = await http.post(API, json={**body, "link": link})
        assert refused.status_code == 422, link
    everyone = await everybody(asked(app, person(Grant("viewer", "calendar"))))
    assert "pods" not in str(everyone)
    await http.post(f"{API}/{made.json()['id']}/close", json={})
    closed = await everybody(asked(app, person(Grant("viewer", "calendar"))))
    assert [i["recovered"] for i in closed["items"] if i["state"] == "fixed"] == [False]


async def test_settings_need_a_known_channel(monitoring_app, linked_project):
    http, _app, _services, _ = await setup(
        monitoring_app, linked_project, hub=FakeHub(), channel=None
    )
    assert (await http.get(API)).json()["told"] == "off"
    bad = await http.put(f"{API}/settings", json={"channel_id": "nope"})
    assert (bad.status_code, bad.json()["detail"]["code"]) == (422, "unknown_channel")
    good = {"open_for": "warning", "channel_id": "c1", "wait_minutes": 10, "everybody": False}
    assert (await http.put(f"{API}/settings", json=good)).json() == good
    assert (await http.get(f"{API}/settings")).json() == good
    assert (await http.put(f"{API}/settings", json={"wait_minutes": 61})).status_code == 422
    # the settings page picks from the channels: names and kinds only
    assert (await http.get(f"{API}/channels")).json() == {
        "channels": [{"id": "c1", "kind": "email", "name": "Ops mail"}]
    }


async def test_no_channel_says_nobody_is_told(monitoring_app, linked_project):
    hub = FakeHub()
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub, channel=None)
    await fire(app, rule)
    await watch(services).tick(now())
    row = await only(services)
    assert hub.notices() == []
    assert await texts(services, row.id) == [
        "The alert fired",
        "Nobody is told yet: choose a channel in the incident settings",
    ]


async def test_monitoring_alone_without_hub_or_calendar_still_opens_incidents(
    monitoring_app, linked_project
):
    http, app, services, rule = await setup(monitoring_app, linked_project, hub=None)
    await fire(app, rule)
    await watch(services).tick(now())
    row = await only(services)
    said = await texts(services, row.id)
    assert "Nobody on call could be told: this Monitoring runs without the hub" in said
    assert said[-1] == "No notice in the bell: this Monitoring runs without the hub"
    assert (await http.get(API)).json()["items"][0]["id"] == row.id


async def test_the_address_never_shows_in_monitoring(monitoring_app, linked_project, caplog):
    caplog.set_level(logging.DEBUG)
    hub = FakeHub()
    http, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    for minutes in (0, 5, 10):
        await w.tick(t0 + timedelta(minutes=minutes))
    row = await only(services)
    await http.post(f"{API}/{row.id}/close", json={"what": "fixed"})
    seen = [
        (await http.get(API, params={"state": "closed"})).text,
        (await http.get(f"{API}/{row.id}")).text,
        (await http.get("/api/audit")).text,
        caplog.text,
        str(await texts(services, row.id)),
    ]
    assert all(ADDRESS not in s for s in seen)


async def test_today_shows_the_incident_instead_of_its_alert(monitoring_app, linked_project):
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=FakeHub())
    await fire(app, rule)
    await watch(services).tick(now())
    row = await only(services)
    body = await attention(asked(app, person(Grant("viewer", "monitoring"))))
    [item] = body["items"]
    assert (item["id"], item["label"], item["link"]) == (
        f"incident:{row.id}",
        "Incident",
        f"#/monitoring/incidents/{row.id}",
    )
    assert item["detail"].startswith("Nobody has it yet")


async def test_the_everybody_page_gives_only_its_fields_and_nothing_when_off(
    monitoring_app, linked_project
):
    http, app, services, _ = await setup(monitoring_app, linked_project, hub=FakeHub())
    made = await http.post(API, json={"title": "Checkout down", "severity": "critical"})
    id = made.json()["id"]
    await http.post(f"{API}/{id}/close", json={"what": "Rolled back"})
    outsider = asked(app, person(Grant("viewer", "calendar")))
    body = await everybody(outsider)
    assert body["everybody"] is True
    [item] = body["items"]
    assert set(item) == {
        "id",
        "title",
        "severity",
        "state",
        "since",
        "until",
        "who",
        "what",
        "recovered",
    }
    assert (item["title"], item["state"], item["what"]) == ("Checkout down", "fixed", "Rolled back")

    off = IncidentSettings(channel_id="c1", everybody=False)
    await services.incidents.put_settings(off)
    assert await everybody(outsider) == {"everybody": False, "items": []}


def test_the_migration_runs_on_a_database_with_rows(tmp_path):
    path = tmp_path / "old.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        connection.exec_driver_sql("BEGIN")
        upgrade_chain(connection, MONITORING_CHAIN, "m0005")
        connection.exec_driver_sql(
            "INSERT INTO monitoring_projects (id, name, kind, created_at, updated_at) "
            "VALUES ('p1', 'Shop', 'custom', '2026-01-01', '2026-01-01')"
        )
    with engine.begin() as connection:
        connection.exec_driver_sql("BEGIN")
        upgrade_chain(connection, MONITORING_CHAIN)
    engine.dispose()
    db = sqlite3.connect(path)
    try:
        assert db.execute("SELECT id, name FROM monitoring_projects").fetchall() == [("p1", "Shop")]
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {
            "monitoring_incidents",
            "monitoring_incident_events",
            "monitoring_incident_settings",
        } <= tables
        db.execute(
            "INSERT INTO monitoring_incidents (id, title, severity, opened_at, by_hand, holds) "
            "VALUES ('a', 'x', 'critical', '2026-01-01', 0, 't1')"
        )
        try:
            db.execute(
                "INSERT INTO monitoring_incidents (id, title, severity, opened_at, by_hand, holds)"
                " VALUES ('b', 'y', 'critical', '2026-01-01', 0, 't1')"
            )
            raise AssertionError("two incidents held the same target")
        except sqlite3.IntegrityError:
            pass
    finally:
        db.close()


async def test_a_timeout_may_have_sent_so_it_is_never_sent_twice(monitoring_app, linked_project):
    hub = FakeHub()
    hub.notify_fails, hub.notify_error = 1, HubUnreachable("TimeoutError")
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    await w.tick(t0 + timedelta(minutes=1))
    row = await only(services)
    assert len(hub.notices()) == 1
    assert (await texts(services, row.id))[-1] == (
        "Sent for Fay Lin, but the hub did not confirm it in time"
    )
    assert row.step == 1


async def test_a_step_in_flight_is_left_alone_by_another_loop(monitoring_app, linked_project):
    hub = FakeHub()
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    await watch(services).tick(t0)
    row = await only(services)
    # loop A has just claimed step 2 (a lease of 30 seconds) and is still sending
    await services.incidents.change(
        row.id, {"sending": 2, "tries": 1, "next_at": t0 + timedelta(minutes=5, seconds=30)}
    )
    hub.calls = []
    await watch(services).tick(t0 + timedelta(minutes=5, seconds=10))
    assert hub.notices() == []
    await watch(services).tick(t0 + timedelta(minutes=5, seconds=30))  # A died: sent again
    assert [n["on_call_person"] for n in hub.notices()] == ["p2"]


@pytest.mark.parametrize("bell", [False, True])
@pytest.mark.parametrize("how", ["take", "close"])
async def test_taken_or_closed_during_the_round_tells_nobody(
    monitoring_app, linked_project, how, bell
):
    hub = FakeHub()
    http, app, services, rule = await setup(monitoring_app, linked_project, hub=hub)
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    if bell:
        await w.tick(t0 + timedelta(minutes=5))  # Secondary told, the bell is next
    row = await only(services)
    sent = len(hub.notices())
    read = services.incidents.watched

    reads = []

    async def then_somebody_acts():  # the round has read the rows it tells, then a person acts
        rows = await read()
        reads.append(1)
        if len(reads) < 2:  # the first read is for following the alerts
            return rows
        services.incidents.watched = read
        body = {} if how == "take" else {"what": "fixed"}
        assert (await http.post(f"{API}/{row.id}/{how}", json=body)).status_code == 200
        return rows

    services.incidents.watched = then_somebody_acts
    await w.tick(t0 + timedelta(minutes=10 if bell else 5))
    assert services.incidents.watched is read  # the person acted inside this round
    assert len(hub.notices()) == sent


async def test_back_to_firing_in_another_loop_stops_the_self_close(monitoring_app, linked_project):
    _, app, services, rule = await setup(monitoring_app, linked_project, hub=FakeHub())
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    await fire(app, rule, state="ok")
    await w.tick(t0 + timedelta(minutes=1))
    stale = await only(services)
    await services.incidents.change(stale.id, {"seen": "firing"})  # another loop saw it fire
    await w._follow(stale, t0 + timedelta(minutes=40), {stale.target_id: "ok"})
    assert (await services.incidents.get(stale.id)).closed_at is None


async def test_prune_keeps_a_year_and_the_newest_and_any_that_hold_a_target(
    monitoring_app, monkeypatch
):
    _, app = monitoring_app
    store = app.state.monitoring.incidents
    monkeypatch.setattr(incident_store, "KEEP_MOST", 2)
    t0 = now()

    async def closed(id, days_ago, holds=None):
        at = t0 - timedelta(days=days_ago)
        row = IncidentRow(
            id=id, title=id, severity="info", opened_at=at, closed_at=at, by_hand=True,
            holds=holds, step=3, tries=0,
        )  # fmt: skip
        assert await store.open(row, [line(id, at, "closed", "x")])

    for id, days in (("new", 1), ("mid", 2), ("old", 3), ("ancient", 400)):
        await closed(id, days)
    await closed("held", 500, holds="t1")
    await store.open(
        IncidentRow(id="open", title="o", severity="info", opened_at=t0 - timedelta(days=900),
                    by_hand=True, step=3, tries=0),
        [],
    )  # fmt: skip
    await store.prune(t0)
    left = {r.id for r in await store.lately(t0 - timedelta(days=9999), 100)}
    assert left == {"new", "mid", "held", "open"}
    assert await store.events("old") == []


GUIDE = "https://wiki.example.org/runbooks/api-latency"


async def test_the_instructions_link_is_on_the_incident_and_in_every_message(
    monitoring_app, linked_project
):
    hub = FakeHub()
    http, app, services, rule = await setup(
        monitoring_app, linked_project, hub=hub, instructions_url=f"  {GUIDE} "
    )
    assert rule["instructions_url"] == GUIDE
    await fire(app, rule)
    t0 = now()
    w = watch(services)
    await w.tick(t0)
    row = await only(services)
    assert (await http.get(f"{API}/{row.id}")).json()["instructions_url"] == GUIDE
    await w.tick(t0 + timedelta(minutes=5))
    await w.tick(t0 + timedelta(minutes=10))
    for notice in hub.notices():
        assert notice["title"].endswith(f" Instructions: {GUIDE}")
        assert len(notice["title"]) <= 200


async def test_a_link_too_long_for_a_notice_title_stays_on_the_incident_page():
    from omnikrux.monitoring.incidents.instructions import with_instructions

    long = "https://wiki.example.org/" + "a" * 300
    assert with_instructions("Incident: x", long) == "Incident: x"
    assert with_instructions("x" * 300, GUIDE).endswith(f" Instructions: {GUIDE}")
    assert len(with_instructions("x" * 300, GUIDE)) == 200


async def test_the_link_is_read_live_so_a_deleted_rule_gives_none_and_a_change_shows(
    monitoring_app, linked_project
):
    http, app, services, rule = await setup(
        monitoring_app, linked_project, hub=FakeHub(), instructions_url=GUIDE
    )
    await fire(app, rule)
    w = watch(services)
    await w.tick(now())
    row = await only(services)
    rules = "/api/monitoring/alerts/rules"
    body = rule_body(linked_project.project_id, severity="critical")
    body |= {"instructions_url": GUIDE + "-2", "base_version": rule["version"]}
    saved = await http.put(f"{rules}/{rule['id']}", json=body)
    assert saved.status_code == 200, saved.text
    assert (await http.get(f"{API}/{row.id}")).json()["instructions_url"] == GUIDE + "-2"
    review = (await http.get(f"{rules}/{rule['id']}/delete-review")).json()
    await http.delete(f"{rules}/{rule['id']}", params={"token": review["token"]})
    assert (await http.get(f"{API}/{row.id}")).json()["instructions_url"] is None


@pytest.mark.parametrize(
    "bad",
    [
        "javascript:alert(1)",
        "https://user:pass@wiki.example.org/x",
        "https://user@wiki.example.org/x",
        "ftp://wiki.example.org/x",
        "https:///nohost",
        "https://wiki.example.org/" + "a" * 500,
        "https://wiki.example.org/a b",
    ],
)
async def test_a_bad_instructions_link_is_refused_for_rules_and_checks(
    monitoring_app, linked_project, bad
):
    http, _ = monitoring_app
    r = await http.post(
        "/api/monitoring/alerts/rules",
        json=rule_body(linked_project.project_id, instructions_url=bad),
    )
    assert r.status_code == 422 and r.json()["detail"]["field"] == "instructions_url"
    c = await http.post(
        "/api/monitoring/checks",
        json={"name": "Site", "url": "https://site.test/", "instructions_url": bad},
    )
    assert c.status_code == 422


async def test_a_check_keeps_its_link_and_an_empty_one_clears_it(monitoring_app):
    http, _ = monitoring_app
    made = await http.post(
        "/api/monitoring/checks",
        json={"name": "Site", "url": "https://site.test/", "instructions_url": GUIDE},
    )
    assert made.status_code == 201, made.text
    assert made.json()["instructions_url"] == GUIDE
    again = await http.put(
        f"/api/monitoring/checks/{made.json()['id']}",
        json={"name": "Site", "url": "https://site.test/", "instructions_url": " "},
    )
    assert again.json()["instructions_url"] is None
