"""Heartbeats the hub refuses, and which app owns a path."""

from datetime import UTC, datetime

import pytest

from omnikrux.audit.store import AuditLog
from omnikrux.db import HUB_CHAIN, init_db, make_engine, make_sessionmaker
from omnikrux.hub.apps import AppDirectory, Heartbeat, HeartbeatRefused


def beat(app_id: str, prefixes: list[str], **changes) -> Heartbeat:
    return Heartbeat(
        id=app_id,
        title=app_id.title(),
        version="0.1.0",
        needs_hub="0.1.0",
        base_url="http://127.0.0.1:8082",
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
    directory = AppDirectory(sessionmaker, AuditLog(sessionmaker, None), join_key="k" * 40)  # type: ignore[arg-type]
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
    fresh = AppDirectory(directory._sessionmaker, directory._audit, join_key="k" * 40)
    await fresh.load()
    assert [a.id for a in fresh.apps()] == ["kubernetes", "monitoring"]
    assert fresh.owner("/api/clusters/c1/pods/default/web/yaml").id == "kubernetes"
