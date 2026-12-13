"""migrate-from-single: an old single-image volume becomes the hub's and Monitoring's."""

import hashlib
import re
import sqlite3
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import create_async_engine

from omnikrux.db import HUB_CHAIN, MIGRATIONS_DIR, MONITORING_CHAIN, init_db, upgrade_chain
from omnikrux.hub.migrate import main

NOW = "2026-11-30 10:00:00.000000"


def upgrade(path: Path, chain: Path) -> None:
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        upgrade_chain(connection, chain)
    engine.dispose()


def old_volume(folder: Path) -> bytes:
    folder.mkdir()
    key = Fernet.generate_key()
    (folder / "secret.key").write_bytes(key)
    db_path = folder / "omnikrux.db"
    upgrade(db_path, MIGRATIONS_DIR)
    db = sqlite3.connect(db_path)
    db.execute(
        "INSERT INTO clusters (id, name, source, context_name, server, provider, environment,"
        " kubeconfig_encrypted, created_at, updated_at) VALUES"
        " ('c1', 'kind-dev', 'file', 'kind-dev', 'https://127.0.0.1:6443', 'kind',"
        " 'development', ?, ?, ?)",
        (Fernet(key).encrypt(b"{}"), NOW, NOW),
    )
    db.execute(
        "INSERT INTO audit (started_at, actor, action, cluster_id, cluster_name, provider, kind,"
        " outcome) VALUES (?, 'local', 'delete', 'c1', 'kind-dev', 'kind', 'Pod', 'succeeded')",
        (NOW,),
    )
    db.execute(
        "INSERT INTO monitoring_sources (id, name, type, reach, auth_type, auth_settings,"
        " header_names, created_at, updated_at) VALUES"
        " ('s1', 'prom', 'prometheus', 'url', 'none', '{}', '[]', ?, ?)",
        (NOW, NOW),
    )
    db.commit()
    db.close()
    return key


def digest(folder: Path) -> str:
    sha = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        sha.update(path.name.encode() + path.read_bytes())
    return sha.hexdigest()


def schema(path: Path) -> set[tuple]:
    db = sqlite3.connect(path)
    rows = db.execute("SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'")
    # Whitespace aside: a baseline's CREATE text is laid out by hand.
    out = {
        (kind, name, re.sub(r"\s*([(),])\s*", r"\1", " ".join((sql or "").split())))
        for kind, name, sql in rows
        if not name.startswith("alembic_version")
    }
    db.close()
    return out


def rows(path: Path, sql: str) -> list[tuple]:
    db = sqlite3.connect(path)
    out = db.execute(sql).fetchall()
    db.close()
    return out


@pytest.fixture
def volumes(tmp_path):
    old, hub, monitoring = tmp_path / "old", tmp_path / "hub", tmp_path / "monitoring"
    key = old_volume(old)
    hub.mkdir()
    monitoring.mkdir()
    return old, hub, monitoring, key


def run(old: Path, hub: Path, monitoring: Path) -> int:
    return main(["--from", str(old), "--hub", str(hub), "--monitoring", str(monitoring)])


def test_moves_each_part_and_leaves_the_old_volume_as_it_was(volumes, tmp_path, capsys):
    old, hub, monitoring, key = volumes
    before = digest(old)
    assert run(old, hub, monitoring) == 0
    assert "Moved 1 clusters" in capsys.readouterr().out
    assert digest(old) == before

    assert (hub / "secret.key").read_bytes() == key
    assert (monitoring / "secret.key").read_bytes() == key
    assert rows(hub / "omnikrux.db", "SELECT id FROM clusters") == [("c1",)]
    assert rows(hub / "omnikrux.db", "SELECT kind, opened_by FROM audit") == [("Pod", None)]
    assert rows(monitoring / "omnikrux.db", "SELECT id FROM monitoring_sources") == [("s1",)]
    # Each side holds its own tables only, exactly as a new install of its chain makes them.
    fresh_hub, fresh_monitoring = tmp_path / "fresh-hub.db", tmp_path / "fresh-monitoring.db"
    upgrade(fresh_hub, HUB_CHAIN)
    upgrade(fresh_monitoring, MONITORING_CHAIN)
    assert schema(hub / "omnikrux.db") == schema(fresh_hub)
    # The hub image holds no Monitoring chain: the Monitoring app upgrades its own file on start.
    upgrade(monitoring / "omnikrux.db", MONITORING_CHAIN)
    assert schema(monitoring / "omnikrux.db") == schema(fresh_monitoring)
    # A later start upgrades nothing it shouldn't: the chains are at their heads.
    upgrade(hub / "omnikrux.db", HUB_CHAIN)
    upgrade(monitoring / "omnikrux.db", MONITORING_CHAIN)


def test_running_again_on_filled_volumes_refuses(volumes, capsys):
    old, hub, monitoring, _ = volumes
    assert run(old, hub, monitoring) == 0
    filled = digest(hub), digest(monitoring)
    assert run(old, hub, monitoring) == 1
    assert "already holds OmniKrux data" in capsys.readouterr().err
    assert (digest(hub), digest(monitoring)) == filled


def test_a_key_that_does_not_open_the_clusters_leaves_the_new_volumes_empty(volumes, capsys):
    old, hub, monitoring, _ = volumes
    (old / "secret.key").write_bytes(Fernet.generate_key())
    assert run(old, hub, monitoring) == 1
    assert "doesn't open its clusters" in capsys.readouterr().err
    assert list(hub.iterdir()) == [] and list(monitoring.iterdir()) == []


def test_a_failure_halfway_leaves_the_new_volumes_empty(volumes, monkeypatch, capsys):
    old, hub, monitoring, _ = volumes
    from omnikrux.hub import migrate

    def broken(path, keep, version_table, revision):
        if version_table == "alembic_version_monitoring":
            raise OSError("disk full")
        return keep_only(path, keep, version_table, revision)

    keep_only = migrate._keep_only
    monkeypatch.setattr(migrate, "_keep_only", broken)
    assert run(old, hub, monitoring) == 1
    assert "disk full" in capsys.readouterr().err
    assert list(hub.iterdir()) == [] and list(monitoring.iterdir()) == []


def test_not_an_old_volume(tmp_path, capsys):
    for name in ("old", "hub", "monitoring"):
        (tmp_path / name).mkdir()
    assert run(tmp_path / "old", tmp_path / "hub", tmp_path / "monitoring") == 1
    assert "is that the old volume" in capsys.readouterr().err


def test_a_hub_that_started_meanwhile_keeps_its_database(volumes, monkeypatch, capsys):
    old, hub, monitoring, _ = volumes
    from omnikrux.hub import migrate

    def hub_starts(path, chain):
        upgrade(path, chain)
        (hub / "omnikrux.db").write_bytes(b"the hub's own")

    monkeypatch.setattr(migrate, "upgrade_file", hub_starts)
    assert run(old, hub, monitoring) == 1
    capsys.readouterr()
    assert [f.name for f in hub.iterdir()] == ["omnikrux.db"]
    assert (hub / "omnikrux.db").read_bytes() == b"the hub's own"
    assert list(monitoring.iterdir()) == []


async def test_a_new_image_on_an_old_volume_says_to_migrate(volumes):
    old, *_ = volumes
    engine = create_async_engine(f"sqlite+aiosqlite:///{old / 'omnikrux.db'}")
    try:
        with pytest.raises(RuntimeError, match="--profile migrate run --rm migrate"):
            await init_db(engine, (HUB_CHAIN,))
    finally:
        await engine.dispose()


def test_remembering_account_ids_keeps_the_accounts_already_there(tmp_path):
    path = tmp_path / "hub.db"
    engine = create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        upgrade_chain(connection, HUB_CHAIN, "h0003")
    engine.dispose()
    db = sqlite3.connect(path)
    db.execute(
        "INSERT INTO cloud_accounts (id, provider, source, scope, name, principal, settings,"
        " created_at, updated_at) VALUES ('a1', 'aws', 'cli', 's', 'n', 'p', '{}', ?, ?)",
        (NOW, NOW),
    )
    db.commit()
    db.close()
    upgrade(path, HUB_CHAIN)
    assert rows(path, "SELECT id FROM cloud_accounts") == [("a1",)]
    assert rows(path, "SELECT * FROM cloud_account_ids") == []
