import json
import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace

import pytest

from omnikrux import backup, db
from omnikrux.config import Settings
from omnikrux.security.secrets import SecretBox

ACTOR = "command line"


def settings_for(folder, **extra) -> Settings:
    return Settings(data_dir=folder, **extra)


def rows(path, sql):
    with closing(sqlite3.connect(path)) as con:
        return con.execute(sql).fetchall()


def run(path, sql, *args):
    with closing(sqlite3.connect(path)) as con:
        con.execute(sql, args)
        con.commit()


@pytest.fixture
def hub(tmp_path):
    """A hub volume: its database at head, its key."""
    data = tmp_path / "hub"
    data.mkdir()
    database = data / "omnikrux.db"
    db.upgrade_file(database, db.HUB_CHAIN)
    with closing(sqlite3.connect(database)) as con:
        con.execute("PRAGMA journal_mode=WAL")
    run(database, "INSERT INTO hub_settings VALUES ('colour', 'before')")
    settings = settings_for(data)
    SecretBox.from_settings(settings)
    return settings


def audit_rows(settings):
    return rows(
        settings.data_dir / "omnikrux.db",
        "SELECT action, outcome, actor, app, message FROM audit WHERE action != 'audit_chain_start' ORDER BY id",
    )


def colour(settings):
    return rows(
        settings.data_dir / "omnikrux.db", "SELECT value FROM hub_settings WHERE key='colour'"
    )


async def backed_up(settings, folder):
    message = await backup.backup_command(settings, folder, ACTOR)
    [made] = folder.glob("hub-*")
    assert made.name in message
    return made


async def test_backup_is_consistent_while_writing_and_holds_no_key(tmp_path, hub):
    database = hub.data_dir / "omnikrux.db"
    run(database, "CREATE TABLE pairs (side TEXT)")
    stop = threading.Event()

    def write():
        with closing(sqlite3.connect(database, timeout=30)) as con:
            while not stop.is_set():
                con.execute("INSERT INTO pairs VALUES ('a')")
                con.execute("INSERT INTO pairs VALUES ('b')")
                con.commit()
                stop.wait(0.005)  # a busy app, not one that never lets go of the lock

    writer = threading.Thread(target=write)
    writer.start()
    try:
        made = await backed_up(hub, tmp_path / "out")
    finally:
        stop.set()
        writer.join()
    [(a, b)] = rows(made / "omnikrux.db", "SELECT total(side='a'), total(side='b') FROM pairs")
    assert a == b  # never half of a transaction
    assert sorted(p.name for p in made.iterdir()) == ["manifest.json", "omnikrux.db"]
    key = (hub.data_dir / "secret.key").read_bytes()
    assert all(key not in p.read_bytes() for p in made.iterdir())
    assert audit_rows(hub)[-1][:4] == ("backup", "succeeded", ACTOR, "hub")
    assert rows(database, "SELECT key FROM hub_settings WHERE key = 'last_backup:hub'")


async def test_restore_needs_the_flag_and_keeps_the_old_database(tmp_path, hub):
    database = hub.data_dir / "omnikrux.db"
    session = "('s', 'u', 'password', '2026-01-01', '2026-01-01')"
    run(database, f"INSERT INTO hub_sessions VALUES {session}")
    made = await backed_up(hub, tmp_path / "out")
    run(database, "UPDATE hub_settings SET value='after' WHERE key='colour'")

    with pytest.raises(backup.Refused, match="--overwrite"):
        await backup.restore(hub, made, ACTOR)
    assert colour(hub) == [("after",)]
    assert audit_rows(hub)[-1][:2] == ("restore", "failed")

    message = await backup.restore(hub, made, ACTOR, overwrite=True)
    assert colour(hub) == [("before",)]
    assert rows(database, "SELECT * FROM hub_sessions") == []  # everyone signs in again
    [kept] = hub.data_dir.glob("omnikrux.replaced-*.db")
    assert kept.name in message
    assert rows(kept, "SELECT value FROM hub_settings WHERE key='colour'") == [("after",)]
    assert audit_rows(hub)[-1][:2] == ("restore", "succeeded")
    assert not list(hub.data_dir.glob(".restore-*"))


async def test_hub_restore_keeps_revocations(tmp_path, hub):
    database = hub.data_dir / "omnikrux.db"
    run(database, AGENT, "t1", "h1")
    made = await backed_up(hub, tmp_path / "out")
    run(database, "UPDATE hub_tokens SET revoked_at='2026-06-01 00:00:00' WHERE id='t1'")
    await backup.restore(hub, made, ACTOR, overwrite=True)
    assert rows(database, "SELECT revoked_at IS NOT NULL FROM hub_tokens WHERE id='t1'") == [(1,)]


async def test_restore_refuses_while_the_app_has_the_database_open(tmp_path, hub):
    made = await backed_up(hub, tmp_path / "out")
    with closing(sqlite3.connect(hub.data_dir / "omnikrux.db")) as app:
        app.execute("SELECT * FROM hub_settings").fetchall()
        with pytest.raises(backup.Refused, match="Stop the app"):
            await backup.restore(hub, made, ACTOR, overwrite=True)


async def test_restore_refuses_a_newer_schema(tmp_path, hub):
    made = await backed_up(hub, tmp_path / "out")
    run(made / "omnikrux.db", "UPDATE alembic_version_hub SET version_num='h9999'")
    manifest = backup.read_manifest(made)
    manifest["sha256"] = backup._sha256(made / "omnikrux.db")
    (made / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(backup.Refused, match="newer"):
        await backup.restore(hub, made, ACTOR, overwrite=True)


async def test_restore_refuses_a_damaged_backup(tmp_path, hub):
    made = await backed_up(hub, tmp_path / "out")
    with (made / "omnikrux.db").open("ab") as file:
        file.write(b"x")
    with pytest.raises(backup.Refused, match="damaged"):
        await backup.restore(hub, made, ACTOR, overwrite=True)


async def test_restore_into_an_empty_volume_needs_the_exported_key(tmp_path, hub):
    made = await backed_up(hub, tmp_path / "out")
    exported = []
    await backup.export_key_command(hub, ACTOR, exported.append)
    assert audit_rows(hub)[-1][:2] == ("key_export", "succeeded")
    assert exported[0] not in str(audit_rows(hub))
    keyfile = tmp_path / "hub.key"
    keyfile.write_text(exported[0] + "\n")
    empty = settings_for(tmp_path / "new")

    with pytest.raises(backup.Refused, match="--key"):
        await backup.restore(empty, made, ACTOR)
    assert not (empty.data_dir / "omnikrux.db").exists()

    await backup.restore(empty, made, ACTOR, key_file=keyfile)
    assert (empty.data_dir / "secret.key").read_text() == exported[0]
    assert colour(empty) == [("before",)]
    assert audit_rows(empty)[-1][:2] == ("restore", "succeeded")


async def test_restore_test_passes_and_catches_a_broken_audit_chain(tmp_path, hub):
    await backup.backup_command(hub, tmp_path / "first", ACTOR)
    made = await backed_up(hub, tmp_path / "out")
    assert await backup.restore_test(hub, made, ACTOR) == "Restore test passed."
    assert audit_rows(hub)[-1][:2] == ("restore_test", "succeeded")
    database = hub.data_dir / "omnikrux.db"
    noted = "SELECT value FROM hub_settings WHERE key='last_restore_test:hub'"
    [first] = rows(database, noted)

    run(made / "omnikrux.db", "UPDATE audit SET actor='someone else' WHERE action='backup'")
    manifest = backup.read_manifest(made)
    manifest["sha256"] = backup._sha256(made / "omnikrux.db")
    (made / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(backup.Refused, match="audit chain is broken"):
        await backup.restore_test(hub, made, ACTOR)
    assert audit_rows(hub)[-1][:2] == ("restore_test", "failed")
    assert rows(database, noted) == [first]  # a failed test is not the last one passed
    assert not list(hub.data_dir.glob(".restore-test-*"))


def test_the_command_line(tmp_path, hub, monkeypatch, capsys):
    monkeypatch.setattr(backup, "get_settings", lambda: hub)
    assert backup.main(["backup", str(tmp_path / "out"), "--by", "Alice"]) == 0
    [made] = (tmp_path / "out").iterdir()
    assert audit_rows(hub)[-1][2] == "command line (Alice)"
    assert backup.main(["restore", str(made)]) == 1
    assert "--overwrite" in capsys.readouterr().err
    assert backup.main(["export-key"]) == 0
    assert capsys.readouterr().out.strip() == (hub.data_dir / "secret.key").read_text()


def test_no_database_is_said_plainly(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(backup, "get_settings", lambda: settings_for(tmp_path))
    assert backup.main(["backup", str(tmp_path / "out")]) == 1
    assert "no database" in capsys.readouterr().err


@pytest.mark.parametrize("app", ["email", "compliance", "secops", "assistant"])
async def test_an_app_backs_up_and_restores_through_the_hub(tmp_path, monkeypatch, app):
    data = tmp_path / app
    data.mkdir()
    database = data / "omnikrux.db"
    db.upgrade_file(database, getattr(db, f"{app.upper()}_CHAIN"))
    run(database, "CREATE TABLE marker (value TEXT)")
    written = []

    class Audit:
        def __init__(self, client, app_id):
            pass

        async def begin_app(self, entry):
            written.append([entry.app, entry.action, entry.actor])
            return len(written) - 1

        async def finish(self, record_id, outcome, message=None):
            written[record_id].append(outcome)
            return True

    monkeypatch.setattr("omnikrux.appkit.RemoteAudit", Audit)
    settings = settings_for(data, join_key="k" * 32, hub_url="http://hub.test")

    await backup.backup_command(settings, tmp_path / "out", ACTOR)
    [made] = (tmp_path / "out").glob(f"{app}-*")
    run(database, "INSERT INTO marker VALUES ('after')")
    await backup.restore(settings, made, ACTOR, overwrite=True)

    assert rows(database, "SELECT * FROM marker") == []
    assert written == [
        [app, "backup", ACTOR, "succeeded"],
        [app, "restore", ACTOR, "succeeded"],
    ]


async def test_an_app_without_the_hub_address_changes_nothing(tmp_path):
    data = tmp_path / "email"
    data.mkdir()
    db.upgrade_file(data / "omnikrux.db", db.EMAIL_CHAIN)
    with pytest.raises(backup.Refused):
        await backup.backup_command(settings_for(data), tmp_path / "out", ACTOR)
    assert not (tmp_path / "out").exists()


async def test_testing_on_an_empty_volume_does_not_block_the_restore(tmp_path, hub):
    made = await backed_up(hub, tmp_path / "out")
    empty = settings_for(tmp_path / "new")
    empty.data_dir.mkdir()
    key = hub.data_dir / "secret.key"
    with pytest.raises(backup.Refused, match="restore first"):
        await backup.restore_test(empty, made, ACTOR, key_file=key)
    assert not (empty.data_dir / "omnikrux.db").exists()
    (empty.data_dir / "omnikrux.db").touch()  # an empty file left behind is no database
    await backup.restore(empty, made, ACTOR, key_file=key)
    assert colour(empty) == [("before",)]


async def test_a_half_made_database_can_be_restored_over(tmp_path, hub):
    made = await backed_up(hub, tmp_path / "out")
    database = hub.data_dir / "omnikrux.db"
    database.unlink()
    run(database, "PRAGMA journal_mode=WAL")  # a first start that stopped before its migrations
    run(database, "CREATE TABLE left_over (x)")
    await backup.restore(hub, made, ACTOR, overwrite=True)
    assert colour(hub) == [("before",)]


async def test_restore_looks_again_for_a_running_app_before_replacing(tmp_path, hub, monkeypatch):
    made = await backed_up(hub, tmp_path / "out")
    database = hub.data_dir / "omnikrux.db"
    run(database, "UPDATE hub_settings SET value='after' WHERE key='colour'")
    stage, started = backup.stage, []

    def stage_then_start_the_app(source, target):
        manifest = stage(source, target)
        started.append(sqlite3.connect(database))
        started[0].execute("SELECT * FROM hub_settings").fetchall()
        return manifest

    monkeypatch.setattr(backup, "stage", stage_then_start_the_app)
    try:
        with pytest.raises(backup.Refused, match="Stop the app"):
            await backup.restore(hub, made, ACTOR, overwrite=True)
    finally:
        started[0].close()
    assert colour(hub) == [("after",)]
    assert not list(hub.data_dir.glob("omnikrux.replaced-*"))


async def test_restore_test_refuses_a_nearly_full_volume(tmp_path, hub, monkeypatch):
    made = await backed_up(hub, tmp_path / "out")
    size = (made / "omnikrux.db").stat().st_size
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda path: SimpleNamespace(free=size))
    with pytest.raises(backup.Refused, match="free space"):
        await backup.restore_test(hub, made, ACTOR)
    assert audit_rows(hub)[-1][:2] == ("restore_test", "failed")
    assert not list(hub.data_dir.glob(".restore-test-*"))


async def test_a_backup_is_synced_to_disk_before_it_gets_its_name(tmp_path, hub, monkeypatch):
    synced = []
    sync = backup._sync

    def record(path):
        synced.append(path.name)
        sync(path)

    monkeypatch.setattr(backup, "_sync", record)
    made = backup.make_backup(hub, tmp_path / "out")
    assert synced == ["omnikrux.db", "manifest.json", f".{made.name}.partial", "out"]


def test_a_log_that_stays_stops_the_swap(tmp_path):
    database = tmp_path / "omnikrux.db"
    run(database, "PRAGMA journal_mode=WAL")
    with closing(sqlite3.connect(database)) as other:
        other.execute("CREATE TABLE t (x)")
        other.commit()
        with pytest.raises(backup.Refused, match="Nothing was replaced"):
            backup._flush(database)


async def test_a_key_that_cannot_be_written_leaves_the_database_as_it_was(
    tmp_path, hub, monkeypatch
):
    made = await backed_up(hub, tmp_path / "out")
    keyfile = tmp_path / "hub.key"
    keyfile.write_bytes((hub.data_dir / "secret.key").read_bytes())
    (hub.data_dir / "secret.key").unlink()
    run(hub.data_dir / "omnikrux.db", "UPDATE hub_settings SET value='after' WHERE key='colour'")
    write = backup.write_private

    def no_key(path, data):
        if path.name == "secret.key":
            raise OSError("disk full")
        write(path, data)

    monkeypatch.setattr(backup, "write_private", no_key)
    with pytest.raises(OSError, match="disk full"):
        await backup.restore(hub, made, ACTOR, overwrite=True, key_file=keyfile)
    assert colour(hub) == [("after",)]
    assert not (hub.data_dir / "secret.key").exists()
    assert not list(hub.data_dir.glob("omnikrux.replaced-*"))


AGENT = (
    "INSERT INTO hub_tokens (id, name, hash, created_by, created_by_id, created_at, expires_at, "
    "applies_since, asks_delete) VALUES (?, 'ci', ?, 'a', 'a', '2026-01-01', '2027-01-01', "
    "'2026-02-01 00:00:00', 0)"
)


async def test_hub_restore_does_not_let_an_agent_apply_again(tmp_path, hub):
    database = hub.data_dir / "omnikrux.db"
    run(database, AGENT, "t1", "h1")
    run(database, AGENT, "t2", "h2")
    made = await backed_up(hub, tmp_path / "out")
    run(database, "UPDATE hub_tokens SET applies_since=NULL, asks_delete=1 WHERE id='t1'")
    await backup.restore(hub, made, ACTOR, overwrite=True)
    got = rows(database, "SELECT id, applies_since, asks_delete FROM hub_tokens ORDER BY id")
    assert got == [("t1", None, 1), ("t2", "2026-02-01 00:00:00", 0)]


async def test_hub_restore_with_no_running_database_asks_again(tmp_path, hub):
    database = hub.data_dir / "omnikrux.db"
    run(database, AGENT, "t1", "h1")
    made = await backed_up(hub, tmp_path / "out")
    database.unlink()
    await backup.restore(hub, made, ACTOR)
    assert rows(database, "SELECT applies_since, asks_delete FROM hub_tokens") == [(None, 1)]


def test_every_apps_database_can_be_backed_up():
    assert set(backup.CHAINS.values()) == set(db._VERSION_TABLES)


def _junk(database):
    database.write_bytes(bytes(range(256)) * 64)


def _emptied(database):
    database.write_bytes(b"")


def _broken_index(database):
    with closing(sqlite3.connect(database)) as con:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        page = con.execute("PRAGMA page_size").fetchone()[0]
        [root] = con.execute(
            "SELECT rootpage FROM sqlite_master WHERE name='sqlite_autoindex_hub_tokens_1'"
        ).fetchone()
    with open(database, "r+b") as file:
        file.seek((root - 1) * page)
        file.write(b"\xff" * page)


@pytest.mark.parametrize("damage", [_junk, _emptied, _broken_index])
async def test_a_damaged_hub_database_can_be_restored_over(tmp_path, hub, damage):
    database = hub.data_dir / "omnikrux.db"
    run(database, AGENT, "t1", "h1")
    run(
        database,
        "INSERT INTO hub_invites (id, hash, email, name, grants, created_by, created_at, "
        "expires_at) VALUES ('i1', 'h', 'b@example.com', 'B', '[]', 'a', '2026-01-01', "
        "'2027-01-01')",
    )
    made = await backed_up(hub, tmp_path / "out")
    damage(database)
    message = await backup.restore(hub, made, ACTOR, overwrite=True)
    assert "could not be read" in message
    assert colour(hub) == [("before",)]
    assert rows(database, "SELECT revoked_at IS NOT NULL FROM hub_tokens") == [(1,)]
    assert rows(database, "SELECT * FROM hub_invites") == []


async def test_hub_restore_lists_the_people_who_come_back(tmp_path, hub):
    database = hub.data_dir / "omnikrux.db"
    user = "INSERT INTO hub_users (id, kind, issuer, subject, email, name, groups, created_at, totp_step) VALUES ('u1', 'local', 'local', 'ann', 'ann@example.com', 'Ann', '[]', '2026-01-01', 0)"
    run(database, user)
    run(
        database,
        "INSERT INTO hub_grants (id, subject_kind, subject, role, app, created_at) "
        "VALUES ('g1', 'user', 'u1', 'admin', 'hub', '2026-01-01')",
    )
    made = await backed_up(hub, tmp_path / "out")
    run(database, "DELETE FROM hub_users WHERE id = 'u1'")
    message = await backup.restore(hub, made, ACTOR, overwrite=True)
    assert "ann@example.com (admin)" in message


async def test_hub_restore_lists_the_people_whose_password_changed_since(tmp_path, hub):
    database = hub.data_dir / "omnikrux.db"
    run(
        database,
        "INSERT INTO hub_users (id, kind, issuer, subject, email, name, groups, created_at, totp_step, password_hash) "
        "VALUES ('u2', 'local', 'local', 'bob', 'bob@example.com', 'Bob', '[]', '2026-01-01', 0, 'old')",
    )
    made = await backed_up(hub, tmp_path / "out")
    run(database, "UPDATE hub_users SET password_hash = 'new' WHERE id = 'u2'")
    message = await backup.restore(hub, made, ACTOR, overwrite=True)
    assert "got a new password since the backup: bob@example.com" in message
