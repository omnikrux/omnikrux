"""Plain servers (M26): reports are cleaned, kept, averaged and thinned; the key shows once.
Times are fixed: nothing sleeps."""

import hashlib
import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.hub_share import ServerReport, server_report
from omnikrux.monitoring.incidents.store import IncidentSettings
from omnikrux.monitoring.incidents.watch import over
from omnikrux.monitoring.models import ServerSampleRow
from omnikrux.monitoring.quiet import Ask, quiet_answer
from omnikrux.monitoring.servers.changes import ServerChanges
from omnikrux.monitoring.servers.store import MINUTE, TEN, clean
from tests.monitoring.test_checks import T0
from tests.monitoring.test_hub_share import asked
from tests.monitoring.test_incidents import watch
from tests.monitoring.test_job_checks import ADDRESS, FakeHub
from tests.monitoring.test_quiet import Calendar, _operator, window
from tests.monitoring.test_rules_api import monitoring_records, refusal

API = "/api/monitoring/servers"
GIB = 2**30


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def after(minutes: float):
    return T0 + timedelta(minutes=minutes)


def report(**more) -> dict:
    return {
        "version": 1,
        "program": "1",
        "host": "shop-1",
        "os": "Debian GNU/Linux 12",
        "kernel": "6.1.0",
        "cores": 4,
        "uptime": 3600,
        "cpu": 12.5,
        "load": [0.5, 0.4, 0.3],
        "memory": [2 * GIB, 8 * GIB],
        "swap": [0, 0],
        "disks": [{"mount": "/", "used": 45 * GIB, "total": 100 * GIB}],
        "net": [1000, 2000],
        "io": [300, 400],
        "temperatures": [{"name": "cpu", "c": 51.0}],
        "failed_services": [],
    } | more


async def add(services, name="shop-1", key="k1", **limits):
    values = {"name": name, "limits": {"silent_minutes": 5, "disk": 90, "memory": 95, "cpu": None,
              "temperature": None} | limits, "paused": False, "created_by": "ana"}  # fmt: skip
    return await services.servers.add(values, digest(key), T0)


# Cleaning: nothing from a server is trusted


def test_clean_keeps_numbers_and_works_out_percentages_and_the_boot_time():
    facts, latest, sample = clean(report(), T0)
    assert facts["boot_at"] == (T0 - timedelta(hours=1)).isoformat() and facts["cores"] == 4
    assert latest["memory"] == [2 * GIB, 8 * GIB] and latest["disks"][0]["mount"] == "/"
    assert sample == {"cpu": 12.5, "memory": 25.0, "swap": None, "disk": 45.0, "load1": 0.5,
                      "rx": 1000.0, "tx": 2000.0, "read": 300.0, "written": 400.0,
                      "temperature": 51.0}  # fmt: skip


@pytest.mark.parametrize(
    "bad",
    [
        {"cpu": float("nan")},
        {"cpu": float("inf")},
        {"cpu": 101},
        {"cpu": -1},
        {"cpu": True},
        {"cpu": "12"},
        {"cpu": 10**400},
        {"memory": [9 * GIB, 8 * GIB]},  # more used than there is
        {"memory": "lots"},
        {"load": None},
    ],
)
def test_a_bad_number_is_unknown_never_a_wrong_number(bad):
    sample = clean(report(**bad), T0)[2]
    key = next(iter(bad))
    assert sample[{"load": "load1"}.get(key, key)] is None


def test_text_loses_markup_and_control_characters_and_lists_are_cut():
    facts, latest, _ = clean(
        report(
            host="<script>alert(1)</script>\x00\x1b[31m" + "x" * 500,
            os="   ",
            disks=[{"mount": f"/d{i}", "used": 1, "total": 2} for i in range(50)] + ["not a disk"],
            failed_services=["nginx.service", "<b>", 5] * 20,
            unknown={"anything": 1},
        ),
        T0,
    )
    assert "<" not in facts["host"] and "\x00" not in facts["host"] and "\x1b" not in facts["host"]
    assert len(facts["host"]) == 120 and facts["os"] is None
    assert len(latest["disks"]) == 32 and "unknown" not in latest
    assert len(latest["failed_services"]) == 20 and set(latest["failed_services"]) == {
        "nginx.service",
        "b",
    }


# The store


async def test_a_report_is_kept_once_per_30_seconds_and_a_wrong_key_is_unknown(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    row = await add(services)
    assert row.state == "waiting"
    assert not await services.servers.report(digest("wrong"), report(), T0)
    assert await services.servers.report(digest("k1"), report(), T0)
    assert await services.servers.report(digest("k1"), report(cpu=99), T0 + timedelta(seconds=10))
    stored = await services.servers.get(row.id)
    assert stored.state == "ok" and '"cpu": 12.5' in stored.latest  # the second was not kept
    assert len(await services.servers.samples(row.id, MINUTE, T0 - timedelta(hours=1))) == 1


async def test_names_are_unique_ignoring_case_and_there_are_at_most_100(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    await add(services)
    assert await add(services, name="SHOP-1", key="k2") == "name_taken"
    await add(services, name="Ölbox", key="k4")
    assert await add(services, name="ölbox", key="k5") == "name_taken"  # not only ASCII
    for i in range(99):
        await add(services, name=f"s{i}", key=f"key{i}")
    assert await add(services, name="one more", key="k3") == "too_many"


async def test_history_has_a_gap_where_reports_stopped_and_averages_every_10_minutes(
    monitoring_app,
):
    _, app = monitoring_app
    services = app.state.monitoring
    row = await add(services)
    start = T0.replace(minute=0, second=0) - timedelta(hours=2)
    for m in [*range(10), *range(30, 41)]:  # silent from minute 10 to 30
        await services.servers.report(
            digest("k1"), report(cpu=float(m)), start + timedelta(minutes=m)
        )
    day = await services.servers.history(row.id, 24, start + timedelta(minutes=41))
    assert day["step"] == MINUTE
    cpus = [p["cpu"] for p in day["points"]]
    assert cpus[:10] == [float(m) for m in range(10)] and cpus[10] is None and cpus[11] == 30.0
    week = await services.servers.history(row.id, 168, start + timedelta(minutes=41))
    assert week["step"] == TEN
    # bucket 0 to 9 is averaged, 10 and 20 had nothing (a gap), 30 to 39 is averaged
    assert [p["cpu"] for p in week["points"]] == [4.5, None, 34.5]


async def test_thinning_keeps_minutes_a_day_and_averages_30_days(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    row = await add(services)
    await services.servers.report(digest("k1"), report(), T0)
    await services.servers.report(digest("k1"), report(), after(11))  # makes the average of T0
    assert len(await services.servers.samples(row.id, TEN, T0 - timedelta(hours=1))) == 1
    await services.servers.thin(T0 + timedelta(hours=25))
    assert await services.servers.samples(row.id, MINUTE, T0 - timedelta(hours=1)) == []
    assert len(await services.servers.samples(row.id, TEN, T0 - timedelta(hours=1))) == 1
    await services.servers.thin(T0 + timedelta(days=31))
    assert await services.servers.samples(row.id, TEN, T0 - timedelta(hours=1)) == []


async def test_deleting_a_server_removes_its_samples(monitoring_app):
    _, app = monitoring_app
    services = app.state.monitoring
    row = await add(services)
    await services.servers.report(digest("k1"), report(), T0)
    assert await services.servers.remove(row.id)
    async with services.servers._sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(ServerSampleRow)) == 0
    assert not await services.servers.report(digest("k1"), report(), after(5))


# The routes


async def test_the_key_shows_only_when_made_and_never_in_the_audit_log(monitoring_app):
    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub({"address": ADDRESS + "/", "saved": True, "servers": True})
    made = await http.post(API, json={"name": "shop-1"})
    assert made.status_code == 201
    out = made.json()
    key = out["key"]
    assert len(key) == 43 and out["limits"]["disk"] == 90 and out["state"] == "waiting"
    assert out["commands"] == [
        f"curl -fsSL {ADDRESS}/server/install.sh -o omnikrux-server.sh",
        "sudo sh omnikrux-server.sh",
    ]
    assert key not in str(out["commands"])
    for later in (await http.get(API), await http.get(f"{API}/{out['id']}")):
        assert key not in later.text
    renewed = (await http.post(f"{API}/{out['id']}/key")).json()["key"]
    assert renewed != key
    services = app.state.monitoring
    assert not await services.servers.report(digest(key), report(), T0)  # the old key stopped
    assert await services.servers.report(digest(renewed), report(), T0)
    changed = await http.put(
        f"{API}/{out['id']}", json={"name": "shop-2", "limits": {"disk": 80}, "paused": True}
    )
    assert changed.json()["limits"]["disk"] == 80 and changed.json()["paused"]
    assert (await http.delete(f"{API}/{out['id']}")).status_code == 204
    records = await monitoring_records(http)
    assert [(r["action"], r["outcome"]) for r in records if r["action"].startswith("server")] == [
        ("server_add", "succeeded"),
        ("server_key", "succeeded"),
        ("server_change", "succeeded"),
        ("server_remove", "succeeded"),
    ]
    assert key not in str(records) and renewed not in str(records)


@pytest.mark.parametrize(
    "bad",
    [
        {"name": ""},
        {"name": " "},
        {"name": "x" * 81},
        {"name": "a", "limits": {"silent_minutes": 2}},
        {"name": "a", "limits": {"silent_minutes": 1441}},
        {"name": "a", "limits": {"disk": 49}},
        {"name": "a", "limits": {"disk": 100}},
        {"name": "a", "limits": {"memory": 101}},
        {"name": "a", "limits": {"cpu": 49}},
        {"name": "a", "limits": {"temperature": 39}},
        {"name": "a", "limits": {"temperature": 111}},
        {"name": "a", "limits": {"other": 1}},
        {"name": "a", "key": "mine"},
    ],
)
async def test_limits_are_checked(monitoring_app, bad):
    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub({"address": ADDRESS, "saved": True, "servers": True})
    assert (await http.post(API, json=bad)).status_code == 422


async def test_limits_can_be_turned_off(monitoring_app):
    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub({"address": ADDRESS, "saved": True, "servers": True})
    off = dict.fromkeys(("silent_minutes", "disk", "memory", "cpu", "temperature"))
    out = (await http.post(API, json={"name": "a", "limits": off})).json()
    assert out["limits"] == off


@pytest.mark.parametrize(
    ("hub", "status", "message"),
    [
        (None, 409, "Update the hub first"),
        (FakeHub({"address": ADDRESS, "saved": True, "ping": True}), 409, "Update the hub first"),
        (FakeHub({"address": ADDRESS, "saved": False, "servers": True}), 409, "Set the public"),
        (
            FakeHub({"address": "http://omni.example.com", "saved": True, "servers": True}),
            409,
            "Servers need an https",
        ),
    ],
)
async def test_no_server_without_a_hub_that_takes_reports(monitoring_app, hub, status, message):
    http, app = monitoring_app
    app.state.monitoring.hub = hub
    refused = await http.post(API, json={"name": "a"})
    assert refused.status_code == status and refusal(refused)[2].startswith(message)
    assert (await http.get(API)).json() == []


async def test_same_name_is_refused_and_history_takes_four_spans(monitoring_app):
    http, app = monitoring_app
    app.state.monitoring.hub = FakeHub({"address": ADDRESS, "saved": True, "servers": True})
    first = (await http.post(API, json={"name": "a"})).json()
    assert refusal(await http.post(API, json={"name": "A"}))[:2] == (409, "name_taken")
    for hours in (1, 24, 168, 720):
        assert (await http.get(f"{API}/{first['id']}/history?hours={hours}")).status_code == 200
    assert (await http.get(f"{API}/{first['id']}/history?hours=2")).status_code == 422
    assert (await http.get(f"{API}/nope/history")).status_code == 404


async def test_the_internal_route_takes_a_digest_and_never_a_key(monitoring_app):
    _, app = monitoring_app
    await add(app.state.monitoring)
    good = ServerReport(digest=digest("k1"), report=report())
    assert await server_report(good, SimpleNamespace(app=app)) == {"known": True}
    other = ServerReport(digest=digest("zz"), report=report())
    assert await server_report(other, SimpleNamespace(app=app)) == {"known": False}
    for bad in (
        {"digest": "k1", "report": {}},
        {"digest": digest("k1"), "report": {}, "key": "k1"},
    ):
        with pytest.raises(ValidationError):
            ServerReport(**bad)


# Incidents: silent, and numbers over their limit


class Hub(Calendar):
    """The hub answering its lightest call, with Calendar behind it; `off` cuts it."""

    def __init__(self):
        super().__init__()
        self.off = False

    async def call(self, method, path, body=None, **kw):
        if path == "/internal/public-address":
            if self.off:
                raise HubUnreachable("ClientConnectorError")
            return {"address": ADDRESS, "saved": True, "servers": True}
        return await super().call(method, path, body)


async def watched(monitoring_app, **limits):
    services = monitoring_app[1].state.monitoring
    services.hub = hub = Hub()
    await services.incidents.put_settings(IncidentSettings(channel_id="c1", open_for="warning"))
    return services, hub, await add(services, **limits), watch(services)


def full(percent: float) -> dict:
    return report(disks=[{"mount": "/", "used": percent * GIB, "total": 100 * GIB}])


async def minutes(services, w, start, end, sent=None):
    """Each minute: the report (when `sent` gives one for that minute), then a round."""
    for m in range(start, end):
        if sent is not None and (body := sent(m)) is not None:
            assert await services.servers.report(digest("k1"), body, after(m))
        await w.tick(after(m))


async def opened(services) -> list:
    return [r for r in await services.incidents.watched() if r.closed_at is None]


async def test_omnikrux_off_for_an_hour_calls_nobody_silent_and_wakes_nobody(monitoring_app):
    services, hub, row, w = await watched(monitoring_app)
    await minutes(services, w, 0, 10, lambda m: report())
    # OmniKrux is off from minute 10 to 70; the program waits up to 5 minutes between tries
    w = watch(services)
    await minutes(services, w, 70, 80, lambda m: report() if m >= 75 else None)
    # the hub cannot be reached for 30 minutes: no report can come, nobody is judged
    hub.off = True
    await minutes(services, w, 80, 110)
    hub.off = False
    await minutes(services, w, 110, 120, lambda m: report() if m >= 114 else None)
    assert await opened(services) == [] and hub.notices() == []
    assert (await services.servers.get(row.id)).state == "ok"
    # it really stops: silent after its 5 minutes, told, and the next report closes it
    await minutes(services, w, 120, 126)
    [incident] = await opened(services)
    assert incident.severity == "critical" and incident.holds == f"server:{row.id}:silent"
    assert incident.title == "shop-1 has not reported for 5 minutes"
    assert len(hub.notices()) == 1
    await minutes(services, w, 126, 127, lambda m: report())
    assert (await services.incidents.get(incident.id)).closed_at is None  # settles first
    await minutes(services, w, 127, 157, lambda m: report())
    assert (await services.incidents.get(incident.id)).closed_at is not None


async def test_a_server_that_drops_out_twice_keeps_one_incident_and_one_page(monitoring_app):
    services, hub, _row, w = await watched(monitoring_app)
    await minutes(services, w, 0, 10, lambda m: report())
    await minutes(services, w, 10, 17)
    await minutes(services, w, 17, 18, lambda m: report())
    await minutes(services, w, 18, 25)
    assert len(await opened(services)) == 1
    assert len({n["link"] for n in hub.notices()}) == 1  # one incident, so one page


async def test_a_number_around_its_limit_opens_one_incident(monitoring_app):
    services, _hub, row, w = await watched(monitoring_app)
    await minutes(services, w, 0, 10, lambda m: full(93))
    assert await opened(services) == []  # not yet 10 minutes over
    await minutes(services, w, 10, 11, lambda m: full(93))
    [incident] = await opened(services)
    assert incident.title == "Disk / on shop-1 is 93% full (limit 90%)"
    assert incident.severity == "warning"
    await minutes(services, w, 11, 40, lambda m: full(85 if m % 2 else 93))
    assert [r.id for r in await opened(services)] == [incident.id]
    await minutes(services, w, 40, 51, lambda m: full(85))  # 10 minutes under: closed at once
    assert (await services.incidents.get(incident.id)).closed_at is not None
    assert await services.incidents.holding(f"server:{row.id}:disk") is None


async def test_the_quiet_form_knows_server_names(monitoring_app):
    app = monitoring_app[1]
    await add(app.state.monitoring, name="Shop-1")
    answer = await quiet_answer(Ask(names=[" shop-1 ", "shop-2"]), asked(app, _operator()))
    assert answer == {"allowed": True, "known": [" shop-1 "]}


async def test_in_a_quiet_window_nothing_opens_and_its_end_lets_it_open(monitoring_app):
    services, hub, _row, w = await watched(monitoring_app)
    hub.windows = [window(["  SHOP-1 "], T0, after(20))]
    await minutes(services, w, 0, 20, lambda m: full(95))
    assert await opened(services) == [] and hub.notices() == []
    await minutes(services, w, 20, 21, lambda m: full(95))
    [incident] = await opened(services)
    assert incident.title.startswith("Disk / on shop-1 is 95% full")


def test_a_gap_in_the_samples_judges_nothing():
    def run(minutes):
        return [SimpleNamespace(at=after(m), cpu=95.0) for m in minutes]

    assert over(run(range(11)), "cpu", 90, after(10)) == ("firing", 95.0)
    assert over(run([0, 1, 2, 7, 8, 9, 10]), "cpu", 90, after(10)) == (None, None)


async def test_a_paused_server_opens_nothing_and_its_incidents_close(monitoring_app):
    services, _hub, row, w = await watched(monitoring_app)
    await minutes(services, w, 0, 11, lambda m: full(95))
    [incident] = await opened(services)
    await services.servers.change(
        row.id, {"name": "shop-1", "limits": json.loads(row.limits), "paused": True}
    )
    await minutes(services, w, 11, 40, lambda m: full(95))
    assert await opened(services) == []
    said = [e.text for e in await services.incidents.events(incident.id)]
    assert "The server was paused" in said and said[-1].startswith("Closed by itself: the server")


async def test_while_silent_only_silent_opens_and_the_others_stay(monitoring_app):
    services, _hub, _row, w = await watched(monitoring_app)
    await minutes(services, w, 0, 11, lambda m: full(95))
    [disk] = await opened(services)
    await minutes(services, w, 11, 30)  # the server stops
    rows = await opened(services)
    assert {r.holds.rsplit(":", 1)[1] for r in rows} == {"disk", "silent"}
    await minutes(services, w, 30, 31, lambda m: full(50))  # back, and the disk was cleaned
    left = await opened(services)  # the silent one settles for 30 minutes
    assert disk.id in {r.id for r in left}  # closed after 10 minutes under, not before


async def test_with_the_engine_off_old_samples_go_and_a_stopped_server_reads_silent(monitoring_app):
    http, app = monitoring_app
    services = app.state.monitoring
    row = await add(services)
    assert not services.incident_watch.enabled
    for m in (-25 * 60, -25 * 60 + 1, -60):
        assert await services.servers.report(digest("k1"), report(), after(m))
    services.incident_watch._pruned_at = None  # the loop already ran once at start
    await services.incident_watch.housekeep(after(0))
    async with services.sessionmaker() as session:
        left = await session.scalar(select(func.count()).where(ServerSampleRow.step == MINUTE))
    assert left == 1  # only the one inside 24 hours
    got = (await http.get(f"{API}/{row.id}")).json()
    assert got["state"] == "silent"
    assert got["state_since"].startswith(
        after(-60).strftime("%Y-%m-%dT%H:%M")
    )  # the last report, not the day it became ok


# What servers tell the hub's change timeline


class Timeline:
    def __init__(self) -> None:
        self.bodies: list[dict] = []
        self.down = False
        self.fail: set[str] = set()  # server names answered with a 500

    async def call(self, method, path, body=None, *, person=None):
        assert (method, path) == ("POST", "/internal/changes")
        if self.down:
            raise HubUnreachable("down")
        if body["place"]["name"] in self.fail:
            raise HubAnswered(500, "broken")
        self.bodies.append(body)
        return {"stored": len(body["changes"])}


async def told(services, hub, minutes: float) -> dict:
    await services.servers.changes.send(hub, await services.servers.list(), after(minutes))
    return hub.bodies[-1]


async def send_reports(services, *steps) -> None:
    for minutes, more in steps:  # the uptime follows the clock unless a step says otherwise
        body = report(**({"uptime": 3600 + minutes * 60} | more))
        assert await services.servers.report(digest("k1"), body, after(minutes))


async def test_a_restart_with_a_kernel_update_is_one_restart_and_one_change(monitoring_app):
    _, app = monitoring_app
    services, hub = app.state.monitoring, Timeline()
    row = await add(services)
    await send_reports(services, (0, {}))
    body = await told(services, hub, 0)
    assert body["changes"] == []  # the first report is the baseline
    assert body["place"] == {"kind": "server", "id": row.id, "name": "shop-1"}
    await send_reports(services, (1, {"uptime": 3600 + 59}), (2, {"uptime": 3600 + 125}))
    assert (await told(services, hub, 2))["changes"] == []  # the clock's jitter
    await send_reports(services, (10, {"uptime": 60, "kernel": "6.2.0", "host": "shop-2"}))
    restarted, changed = (await told(services, hub, 10))["changes"]
    assert (restarted["action"], restarted["at"]) == ("restarted", after(9).isoformat())
    assert (changed["action"], changed["after"], changed["name"]) == (
        "changed",
        after(2).isoformat(),
        "shop-1",
    )
    assert changed["what"] == [
        {"field": "host name", "before": "shop-1", "after": "shop-2"},
        {"field": "kernel", "before": "6.1.0", "after": "6.2.0"},
    ]
    assert (await told(services, hub, 11))["changes"] == []  # sent once


async def test_a_silent_or_paused_server_is_a_gap_and_a_removed_one_is_told_once(monitoring_app):
    _, app = monitoring_app
    services, hub = app.state.monitoring, Timeline()
    row = await add(services)
    await send_reports(services, (0, {}), (1, {}))
    first = (await told(services, hub, 1))["watch"]
    assert (first["state"], first["since"], first["at"]) == (
        "watching",
        T0.isoformat(),
        after(1).isoformat(),
    )
    silent = (await told(services, hub, 30))["watch"]
    assert (silent["state"], silent["why"]) == ("not_watching", "The server does not report.")
    await send_reports(services, (40, {}))
    again = (await told(services, hub, 40))["watch"]
    assert (again["state"], again["since"]) == ("watching", after(40).isoformat())
    await services.servers.remove(row.id)
    removed = await told(services, hub, 41)
    assert removed["watch"]["why"] == "It was removed from OmniKrux."
    count = len(hub.bodies)
    await services.servers.changes.send(hub, [], after(42))
    assert len(hub.bodies) == count


async def test_a_hub_that_does_not_answer_keeps_the_report_and_the_change(monitoring_app):
    _, app = monitoring_app
    services, hub = app.state.monitoring, Timeline()
    await add(services)
    hub.down = True
    await send_reports(services, (0, {}), (1, {"cores": 8}))
    await services.servers.changes.send(hub, await services.servers.list(), after(1))
    assert hub.bodies == []
    assert json.loads((await services.servers.list())[0].facts)["cores"] == 8
    hub.down = False
    (change,) = (await told(services, hub, 2))["changes"]
    assert change["what"] == [{"field": "processor cores", "before": "4", "after": "8"}]


async def test_a_server_removed_before_a_restart_is_still_told(monitoring_app):
    _, app = monitoring_app
    services, hub = app.state.monitoring, Timeline()
    row = await add(services)
    await send_reports(services, (0, {}))
    await told(services, hub, 0)
    await services.servers.remove(row.id)
    path = services.servers.changes.told.path
    services.servers.changes = ServerChanges(path)  # the app starts again
    removed = await told(services, hub, 1)
    assert removed["place"] == {"kind": "server", "id": row.id, "name": "shop-1"}
    assert removed["watch"]["why"] == "It was removed from OmniKrux."
    count = len(hub.bodies)
    await ServerChanges(path).send(hub, [], after(2))
    assert len(hub.bodies) == count  # told once, then forgotten


async def test_one_server_the_hub_fails_on_does_not_hold_up_the_others(monitoring_app):
    _, app = monitoring_app
    services, hub = app.state.monitoring, Timeline()
    await add(services)
    await add(services, name="shop-2", key="k2")
    await send_reports(services, (0, {}))
    assert await services.servers.report(digest("k2"), report(), after(0))
    hub.fail = {"shop-1"}
    await services.servers.changes.send(hub, await services.servers.list(), after(0))
    assert [b["place"]["name"] for b in hub.bodies] == ["shop-2"]
