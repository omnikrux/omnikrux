"""Plain servers (M26): reports are cleaned, kept, averaged and thinned; the key shows once.
Times are fixed: nothing sleeps."""

import hashlib
from datetime import timedelta
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from omnikrux.monitoring.hub_share import ServerReport, server_report
from omnikrux.monitoring.models import ServerSampleRow
from omnikrux.monitoring.servers.store import MINUTE, TEN, clean
from tests.monitoring.test_checks import T0
from tests.monitoring.test_job_checks import ADDRESS, FakeHub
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
