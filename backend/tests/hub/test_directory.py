"""Heartbeats the hub refuses, and which app owns a path."""

from datetime import UTC, datetime

import pytest

from omnikrux.audit.store import AuditLog
from omnikrux.db import HUB_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.hub.apps import AppDirectory, Heartbeat, HeartbeatRefused


def beat(app_id: str, prefixes: list[str], **changes) -> Heartbeat:
    changes = {"base_url": "http://127.0.0.1:8082"} | changes
    return Heartbeat(
        id=app_id,
        title=app_id.title(),
        version="0.1.0",
        needs_hub="0.1.0",
        prefixes=prefixes,
        ui_entry=f"/apps/{app_id}/entry.js",
        started_at=datetime(2026, 12, 1, tzinfo=UTC),
        **changes,
    )


@pytest.fixture
async def directory(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path}/hub.db")
    await init_db(engine, (HUB_CHAIN,))
    sessionmaker = make_sessionmaker(engine)
    directory = AppDirectory(sessionmaker, AuditLog(sessionmaker, None), join_keys={})  # type: ignore[arg-type]
    yield directory
    await directory.close()
    await engine.dispose()


@pytest.mark.parametrize(
    "prefix",
    [
        "/api/clusters",
        "/api/health",
        "/api/hub/x",
        "/x",
        "/api/",
        "/api/clusters/*/",
        "/api/clusters/*/retry",
        "/api/clusters/*/uses",
        "/api/clusters/*/re",
        "/api/clusters/*/pods/*",
        "/api/clusters/x/pods",
        "/api/*/pods",
    ],
)
async def test_hub_paths_and_non_api_prefixes_are_refused(directory, prefix):
    with pytest.raises(HeartbeatRefused):
        await directory.heartbeat(beat("kubernetes", [prefix]))


async def test_a_prefix_another_app_owns_is_refused(directory):
    await directory.heartbeat(beat("kubernetes", ["/api/actions"]))
    with pytest.raises(HeartbeatRefused):
        await directory.heartbeat(beat("monitoring", ["/api/actions"]))


async def test_longest_prefix_owns_the_path_and_registrations_persist(directory, tmp_path):
    await directory.heartbeat(beat("kubernetes", ["/api/actions", "/api/watch"]))
    await directory.heartbeat(beat("monitoring", ["/api/monitoring", "/api/actions/monitoring-"]))
    assert directory.owner("/api/actions/monitoring-abc/apply").id == "monitoring"
    assert directory.owner("/api/actions/xyz/apply").id == "kubernetes"
    assert directory.owner("/apps/monitoring/entry.js").id == "monitoring"
    assert directory.owner("/api/other") is None
    await directory.heartbeat(beat("kubernetes", ["/api/actions", "/api/clusters/*/pods"]))
    assert directory.owner("/api/clusters/c1/pods/default/web/yaml").id == "kubernetes"
    assert directory.owner("/api/clusters/c1/retry") is None
    assert directory.owner("/api/clusters//pods/default/web/yaml") is None
    assert directory.owner("/api/clusters/c1") is None
    fresh = AppDirectory(directory._sessionmaker, directory._audit, join_keys={})
    await fresh.load()
    assert [a.id for a in fresh.apps()] == ["kubernetes", "monitoring"]
    assert fresh.owner("/api/clusters/c1/pods/default/web/yaml").id == "kubernetes"


async def test_an_app_counts_as_alive_before_its_heartbeat_is_saved(directory, monkeypatch):
    """CA-164: a slow database write never makes healthy apps look not responding."""
    import asyncio

    saved = asyncio.Event()
    real = directory._sessionmaker

    class HeldCommit:
        def __init__(self):
            self._context = real()

        async def __aenter__(self):
            session = await self._context.__aenter__()
            commit = session.commit

            async def held():
                await saved.wait()
                await commit()

            session.commit = held
            return session

        async def __aexit__(self, *exc):
            return await self._context.__aexit__(*exc)

    monkeypatch.setattr(directory, "_sessionmaker", HeldCommit)
    beats = [
        asyncio.create_task(directory.heartbeat(beat("kubernetes", ["/api/actions"]))),
        asyncio.create_task(directory.heartbeat(beat("monitoring", ["/api/monitoring"]))),
    ]
    await asyncio.sleep(0.2)
    for app_id in ("kubernetes", "monitoring"):
        assert directory.get(app_id).state(directory.now()) == "running"
    saved.set()
    await asyncio.wait_for(asyncio.gather(*beats), 5)
    monkeypatch.undo()
    directory._apps.clear()
    await directory.load()  # the rows were still written
    assert {app.id for app in directory.apps()} == {"kubernetes", "monitoring"}


async def test_an_app_cannot_take_another_apps_paths(directory):
    with pytest.raises(HeartbeatRefused):
        await directory.heartbeat(beat("calendar", ["/api/email/send"]))
    await directory.heartbeat(beat("email", ["/api/email"]))
    assert directory.owner("/api/email/send").id == "email"


async def test_each_apps_real_prefixes_are_accepted(directory):
    from omnikrux.assistant.app import PREFIXES as assistant
    from omnikrux.calendar.app import PREFIXES as calendar
    from omnikrux.compliance.app import PREFIXES as compliance
    from omnikrux.email.app import PREFIXES as email
    from omnikrux.infra.app import PREFIXES as infra
    from omnikrux.kubernetes.main import PREFIXES as kubernetes
    from omnikrux.monitoring.app import PREFIXES as monitoring
    from omnikrux.secops.app import PREFIXES as secops

    for app_id, prefixes in (
        ("kubernetes", kubernetes),
        ("monitoring", monitoring),
        ("email", email),
        ("calendar", calendar),
        ("infra", infra),
        ("compliance", compliance),
        ("secops", secops),
        ("assistant", assistant),
    ):
        await directory.heartbeat(beat(app_id, prefixes))


async def test_an_app_cannot_ask_for_needs_that_are_not_its_own(directory):
    with pytest.raises(HeartbeatRefused):
        await directory.heartbeat(beat("calendar", ["/api/calendar"], needs=["mail.read"]))
    await directory.heartbeat(beat("calendar", ["/api/calendar"], needs=["calendar"]))


@pytest.mark.parametrize(
    ("url", "ok"),
    [
        ("http://169.254.169.254", False),
        ("http://evil.example:80", False),
        ("http://email:8084", True),
        ("http://127.0.0.1:9001", True),
    ],
)
async def test_an_apps_address_is_its_service_name_or_loopback(directory, url, ok):
    if ok:
        await directory.heartbeat(beat("email", ["/api/email"], base_url=url))
    else:
        with pytest.raises(HeartbeatRefused):
            await directory.heartbeat(beat("email", ["/api/email"], base_url=url))


async def test_app_hosts_setting_adds_a_name(tmp_path, directory):
    other = AppDirectory(
        directory._sessionmaker, directory._audit, join_keys={}, app_hosts=("mail.lan",)
    )
    await other.heartbeat(beat("email", ["/api/email"], base_url="http://mail.lan:8084"))


async def test_kubernetes_cannot_claim_a_monitoring_action_path(directory):
    with pytest.raises(HeartbeatRefused):
        await directory.heartbeat(beat("kubernetes", ["/api/actions/monitoring-x"]))
    await directory.heartbeat(beat("monitoring", ["/api/actions/monitoring-"]))


async def test_rights_saved_before_the_limits_are_not_loaded(directory):
    await directory.heartbeat(beat("calendar", ["/api/calendar"], needs=["calendar"]))
    directory._apps["calendar"].needs = ["mail.read"]
    assert directory._saved_too_much(directory._apps["calendar"])
    directory._apps["calendar"].needs = ["calendar"]
    assert not directory._saved_too_much(directory._apps["calendar"])
