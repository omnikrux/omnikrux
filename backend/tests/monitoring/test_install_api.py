"""The install routes' small caches."""

from types import SimpleNamespace

from omnikrux.monitoring.install import api


async def test_contacts_seen_forgets_removed_source(monkeypatch):
    async def now(services, record):
        return "out"

    clock = iter([0.0, 1000.0])
    monkeypatch.setattr(api, "_contacts_now", now)
    monkeypatch.setattr(api, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    api._contacts_seen.clear()
    services = object()

    def record(cluster_id):
        return SimpleNamespace(
            cluster_id=cluster_id,
            state="installed",
            updated_at=1,
            contacts_digest=None,
            alertmanager_source_id=None,
        )

    await api._contacts(services, record("gone"))
    await api._contacts(services, record("kept"))  # long after: the old entry is dropped
    assert [slot[1] for slot in api._contacts_seen] == ["kept"]
    api._contacts_seen.clear()
