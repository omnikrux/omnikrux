"""Backup and restore of one process's own data: its SQLite database. The secret key that
opens what the database holds encrypted is exported apart, never into a backup.

    python -m omnikrux.backup backup DIR           a new backup folder inside DIR
    python -m omnikrux.backup export-key > FILE    the secret key, to keep somewhere else
    python -m omnikrux.backup test BACKUP          restore it aside and check it opens
    python -m omnikrux.backup restore BACKUP       while the app is stopped

`test` and `restore` take `--key FILE` (an exported key); `restore` replaces a database only
with `--overwrite` and keeps the old one next to it. All take `--by NAME` for the audit record.
It runs in the app's own container, and every run is written to the hub's audit log."""

import argparse
import asyncio
import errno
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, closing
from datetime import UTC, datetime
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import make_url

from omnikrux import db
from omnikrux.audit.models import AuditRecord
from omnikrux.audit.store import Action, AppAuditEntry, AuditLog, AuditUnavailable
from omnikrux.config import Settings, get_settings
from omnikrux.security.secrets import write_private

log = logging.getLogger(__name__)

CHAINS = {
    "hub": db.HUB_CHAIN,
    "monitoring": db.MONITORING_CHAIN,
    "email": db.EMAIL_CHAIN,
    "calendar": db.CALENDAR_CHAIN,
    "infra": db.INFRA_CHAIN,
    "compliance": db.COMPLIANCE_CHAIN,
    "secops": db.SECOPS_CHAIN,
    "assistant": db.ASSISTANT_CHAIN,
}
DB_FILE = "omnikrux.db"
MANIFEST = "manifest.json"
NOTED = ("backup", "restore_test")  # the hub keeps when each app last did these


class Refused(Exception):
    """Said to the user as it is, in plain words."""


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")


def _database(settings: Settings) -> Path:
    url = make_url(settings.db_url)
    if url.get_backend_name() != "sqlite" or not url.database:
        raise Refused("Only an SQLite database can be backed up with this command.")
    return Path(url.database)


def _url(path: Path) -> str:
    return f"sqlite+aiosqlite:///{path}"


def _version(path: Path) -> tuple[str, str]:
    """Which app's database this is, and the schema revision it is at."""
    with closing(sqlite3.connect(path, timeout=30)) as con:
        tables = {name for (name,) in con.execute("SELECT name FROM sqlite_master")}
        found = [app for app, chain in CHAINS.items() if db._VERSION_TABLES[chain] in tables]
        if len(found) != 1:
            raise Refused(f"{path} is not one OmniKrux app's database.")
        row = con.execute(f"SELECT version_num FROM {db._VERSION_TABLES[CHAINS[found[0]]]}")
        if (revision := row.fetchone()) is None:
            raise Refused(f"{path} has no schema version.")
        return found[0], revision[0]


def _own_app(path: Path) -> str:
    if not path.is_file():
        raise Refused(
            f"There is no database at {path}. (The Kubernetes app keeps no data of its own.)"
        )
    return _version(path)[0]


def _refuse_other_app(database: Path, app: str) -> None:
    """Only a database that is clearly another app's stops a restore or a test: a damaged or
    half-made one is what they are for."""
    try:
        own = _version(database)[0]
    except (Refused, sqlite3.DatabaseError):
        return
    if own != app:
        raise Refused(f"This is a {app} backup: run the command in the {app} container.")


def _check_schema(app: str, revision: str) -> None:
    from alembic.script import ScriptDirectory
    from alembic.util import CommandError

    try:
        ScriptDirectory(str(CHAINS[app])).get_revision(revision)
    except CommandError:
        raise Refused(
            f"The backup's schema ({revision}) is newer than this image knows. "
            "Update OmniKrux to the version that made it, or later."
        ) from None


# The key


def _key(settings: Settings, given: Path | None = None) -> bytes | None:
    if given is not None:
        key = given.read_bytes().strip()
    elif settings.secret_key:
        key = settings.secret_key.encode()
    elif (path := settings.data_dir / "secret.key").is_file():
        key = path.read_bytes().strip()
    else:
        return None
    try:
        Fernet(key)
    except ValueError:
        raise Refused("That secret key is not a valid key.") from None
    return key


def _fingerprint(key: bytes | None) -> str | None:
    return None if key is None else hashlib.sha256(key).hexdigest()


def _check_key(manifest: dict, key: bytes | None) -> None:
    wanted = manifest["key_fingerprint"]
    if wanted is not None and _fingerprint(key) != wanted:
        raise Refused(
            "The secret key doesn't match this backup: what it holds encrypted couldn't be "
            "read. Pass the key exported with it: --key FILE."
        )


# Backup


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _sync(path: Path) -> None:
    """Make a file, or a folder's list of names, survive a power cut."""
    folder = path.is_dir()
    if folder and os.name == "nt":  # Windows can't open a folder
        return
    fd = os.open(path, os.O_RDONLY if folder else os.O_RDWR)
    try:
        os.fsync(fd)
    except OSError as exc:  # some network filesystems can't sync a folder
        if not folder or exc.errno not in (errno.EINVAL, errno.ENOTSUP):
            raise
    finally:
        os.close(fd)


def make_backup(settings: Settings, folder: Path) -> Path:
    """A consistent copy of the database while the app runs, in `folder`/<app>-<time>/. It is
    built under another name, so a backup that stopped halfway never looks like one."""
    source = _database(settings)
    app = _own_app(source)
    need = source.stat().st_size + 100 * 2**20  # the copy, and room for the app to go on
    near = next(p for p in (folder, *folder.parents) if p.exists())
    if (free := shutil.disk_usage(near).free) < need:
        raise Refused(
            f"Not enough free space for a backup: it needs about {need // 2**20} MB and "
            f"{free // 2**20} MB are free in {near}."
        )
    target = folder / f"{app}-{_stamp()}"
    partial = target.with_name(f".{target.name}.partial")
    partial.mkdir(parents=True, mode=0o700)
    copy = partial / DB_FILE
    try:
        with closing(sqlite3.connect(source, timeout=30)) as con:
            con.execute("VACUUM INTO ?", (str(copy),))  # one read transaction: consistent
        os.chmod(copy, 0o600)
        _sync(copy)
        manifest = {
            "app": app,
            "made_at": datetime.now(UTC).isoformat(),
            "schema": _version(copy)[1],
            "sha256": _sha256(copy),
            "key_fingerprint": _fingerprint(_key(settings)),
        }
        write_private(partial / MANIFEST, json.dumps(manifest, indent=2).encode())
        _sync(partial / MANIFEST)
        _sync(partial)
        partial.rename(target)
    except BaseException:
        for file in partial.glob("*"):
            file.unlink()
        partial.rmdir()
        raise
    _sync(folder)
    return target


def read_manifest(backup: Path) -> dict:
    try:
        manifest = json.loads((backup / MANIFEST).read_text(encoding="utf-8"))
        if manifest["app"] not in CHAINS or "key_fingerprint" not in manifest:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused(f"{backup} is not an OmniKrux backup folder.") from None
    app = manifest["app"]
    if not CHAINS[app].is_dir():  # an image holds only its own app's migrations
        raise Refused(f"This is a {app} backup: run the command in the {app} container.")
    return manifest


def stage(backup: Path, target: Path) -> dict:
    """Copy the backup's database to `target`, check it and bring it to this image's schema."""
    manifest = read_manifest(backup)
    source = backup / DB_FILE
    if not source.is_file() or _sha256(source) != manifest.get("sha256"):
        raise Refused("The backup's database is missing or damaged (its checksum differs).")
    write_private(target, b"")  # private before anything is in it
    shutil.copyfile(source, target)  # in pieces: the app may share the memory limit
    with closing(sqlite3.connect(target)) as con:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise Refused("The backup's database is damaged.")
    app, revision = _version(target)
    if app != manifest["app"]:
        raise Refused(f"The backup says it is {manifest['app']}, but its database is {app}'s.")
    _check_schema(app, revision)
    db.upgrade_file(target, CHAINS[app])
    return manifest


# The audit log


async def note_backup(sessionmaker, record_id: int) -> None:
    """Hub only: keep when an app last backed up and last passed a restore test (the compliance
    self-checks read it; the records themselves may be pruned before a year is up)."""
    from omnikrux.hub.models import HubSetting  # only the hub image has it

    try:
        async with sessionmaker() as session:
            row = await session.get(AuditRecord, record_id)
            if row is None or row.outcome != "succeeded" or row.action not in NOTED:
                return
            # Only the app's own run counts: nobody records another app's backup for it.
            if row.app not in CHAINS or row.opened_by != (None if row.app == "hub" else row.app):
                return
            finished = row.finished_at.replace(tzinfo=UTC).isoformat()
            await session.merge(HubSetting(key=f"last_{row.action}:{row.app}", value=finished))
            await session.commit()
    except Exception:
        log.warning("Could not note the time of audit record %s", record_id, exc_info=True)


@asynccontextmanager
async def _audit(settings: Settings, app: str, database: Path) -> AsyncIterator[tuple]:
    """(the audit log to write to, the hub's sessions or None): the hub writes into `database`
    itself, an app asks the hub."""
    if app == "hub":
        engine = db.make_engine(_url(database))
        sessions = db.make_sessionmaker(engine)
        try:
            yield AuditLog(sessions, None), sessions
        finally:
            await engine.dispose()
        return
    from omnikrux.appkit import HubClient, RemoteAudit

    if not settings.join_key:
        raise Refused("OMNIKRUX_JOIN_KEY isn't set, so the hub can't record this.")
    hub = HubClient(settings.hub_url, settings.join_key)
    try:
        yield RemoteAudit(hub, app), None
    finally:
        await hub.close()


def _entry(app: str, actor: str, action: Action, backup: str | None) -> AppAuditEntry:
    kind = "Secret key" if action == "key_export" else "Backup"
    details = None if backup is None else {"backup": backup}
    return AppAuditEntry(actor=actor, app=app, action=action, kind=kind, name=app, details=details)


async def _audited(
    settings: Settings,
    app: str,
    actor: str,
    action: Action,
    backup: str | None,
    work: Callable[[], str],
) -> str:
    """Run `work` between the audit record's begin and end ("no audit, no change"); what it
    answers, or raises, is the record's message."""
    async with _audit(settings, app, _database(settings)) as (audit, sessions):
        record = await audit.begin_app(_entry(app, actor, action, backup))
        try:
            message = work()
        except Exception as exc:
            await audit.finish(record, "failed", str(exc) or type(exc).__name__)
            raise
        await audit.finish(record, "succeeded", message)
        if sessions is not None:
            await note_backup(sessions, record)
    return message


# Commands


async def backup_command(settings: Settings, folder: Path, actor: str) -> str:
    app = _own_app(_database(settings))
    return await _audited(
        settings,
        app,
        actor,
        "backup",
        None,
        lambda: f"Backed up to {make_backup(settings, folder)}",
    )


async def export_key_command(settings: Settings, actor: str, write: Callable) -> str:
    app = _own_app(_database(settings))

    def work() -> str:
        if settings.secret_key:
            raise Refused(
                "The secret key is in OMNIKRUX_SECRET_KEY, not in this volume: keep that value."
            )
        key = _key(settings)
        if key is None:
            raise Refused("This app has no secret key yet: it has stored no secrets.")
        write(key.decode())
        return "The secret key was exported."

    return await _audited(settings, app, actor, "key_export", None, work)


async def restore_test(
    settings: Settings, backup: Path, actor: str, key_file: Path | None = None
) -> str:
    manifest = read_manifest(backup)
    app = manifest["app"]
    database = _database(settings)
    if database.is_file():
        _refuse_other_app(database, app)
    if app == "hub" and not database.is_file():  # it would create one with nowhere to record
        raise Refused("There is no hub database here to record the test in: restore first.")
    async with _audit(settings, app, database) as (audit, sessions):
        record = await audit.begin_app(_entry(app, actor, "restore_test", backup.name))
        try:
            copy = backup / DB_FILE  # the scratch copy lands on the app's own volume
            need = 2 * copy.stat().st_size if copy.is_file() else 0
            if (free := shutil.disk_usage(database.parent).free) < need:
                raise Refused(
                    f"Not enough free space next to the database: the test needs about "
                    f"{need // 2**20 + 1} MB and {free // 2**20} MB are free."
                )
            with tempfile.TemporaryDirectory(dir=database.parent, prefix=".restore-test-") as work:
                scratch = Path(work) / DB_FILE
                stage(backup, scratch)
                _check_key(manifest, _key(settings, key_file))
                if app == "hub":
                    await _check_chain(scratch)
        except Exception as exc:  # noqa: BLE001 (any failure is a failed test, and recorded)
            message = f"Restore test failed: {str(exc) or type(exc).__name__}"
            await audit.finish(record, "failed", message)
            raise Refused(message) from None
        message = "Restore test passed."
        await audit.finish(record, "succeeded", message)
        if sessions is not None:
            await note_backup(sessions, record)
    return message


async def _check_chain(database: Path) -> None:
    engine = db.make_engine(_url(database))
    try:
        status = await AuditLog(db.make_sessionmaker(engine), None).check()
    finally:
        await engine.dispose()
    if not status.intact:
        raise Refused(f"The audit chain is broken at record {status.broken_id}.")


def _in_use(database: Path) -> bool:
    """Whether another connection has the database open (the app is still running). If not,
    its write-ahead log is folded into it, so no old log is left to move."""
    with closing(sqlite3.connect(database, timeout=0, isolation_level=None)) as con:
        try:
            con.execute("PRAGMA locking_mode=EXCLUSIVE")
            con.execute("BEGIN EXCLUSIVE")
            con.execute("ROLLBACK")
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.OperationalError as exc:
            return "locked" in str(exc) or "busy" in str(exc)
        except sqlite3.DatabaseError:  # damaged: a reason to restore, not to refuse
            return False
    return False


def _flush(database: Path) -> None:
    """Fold the write-ahead log into the file, which is about to be moved on its own."""
    with closing(sqlite3.connect(database)) as con:
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    if database.with_name(database.name + "-wal").exists():
        raise Refused("The restored database couldn't be written out. Nothing was replaced.")


def _swap(staged: Path, database: Path, stamp: str) -> tuple[Path | None, Callable[[], None]]:
    """Put `staged` where the database is; the old one, with its write-ahead log, is kept next
    to it. Returns where it went and the undo."""
    kept = database.with_name(f"{database.stem}.replaced-{stamp}{database.suffix}")
    moved: list[tuple[Path, Path]] = []
    try:
        for suffix in ("", "-wal", "-shm", "-journal"):
            old = database.with_name(database.name + suffix)
            if old.exists():  # a log left behind would be replayed onto the restored file
                new = kept.with_name(kept.name + suffix)
                os.replace(old, new)
                moved.append((old, new))
        os.replace(staged, database)
    except OSError:
        for old, new in moved:
            os.replace(new, old)
        raise

    def undo() -> None:
        os.replace(database, staged)
        for old, new in moved:
            os.replace(new, old)

    return kept if moved else None, undo


def _place_key(settings: Settings, key: bytes, stamp: str) -> None:
    """Write the exported key into the volume, keeping one it replaces."""
    path = settings.data_dir / "secret.key"
    kept = path.with_name(f"secret.replaced-{stamp}.key")
    if path.is_file():
        if path.read_bytes().strip() == key:
            return
        os.replace(path, kept)
    try:
        write_private(path, key)
    except OSError:
        if kept.exists():
            os.replace(kept, path)
        raise


async def restore(
    settings: Settings,
    backup: Path,
    actor: str,
    *,
    overwrite: bool = False,
    key_file: Path | None = None,
) -> str:
    manifest = read_manifest(backup)
    app = manifest["app"]
    database = _database(settings)
    database.parent.mkdir(parents=True, exist_ok=True)
    stamp = _stamp()
    exists = database.is_file() and database.stat().st_size > 0
    if exists:
        _refuse_other_app(database, app)

    def prepare(staged: Path) -> bytes | None:
        """Every check, made before anything is replaced."""
        if exists and not overwrite:
            raise Refused(
                f"{database} already exists. To replace it (the old one is kept), add --overwrite."
            )
        if exists and _in_use(database):
            raise Refused("The database is in use. Stop the app first, then restore.")
        stage(backup, staged)
        env = settings.secret_key
        if key_file is not None and env and _key(settings, key_file) != env.encode():
            raise Refused("OMNIKRUX_SECRET_KEY is set and differs from that key file.")
        key = _key(settings, key_file)
        _check_key(manifest, key)
        return key if key_file is not None and not settings.secret_key else None

    def replace(staged: Path, key: bytes | None) -> str:
        # Staging takes a while: the app may have been started since the first look.
        if database.is_file() and _in_use(database):
            raise Refused("The database is in use. Stop the app first, then restore.")
        kept, undo = _swap(staged, database, stamp)
        if key is not None:  # after the database: a stop in between leaves the old key in place
            try:
                _place_key(settings, key, stamp)
            except OSError:
                undo()
                raise
        note = f" The replaced database is kept as {kept.name}." if kept else ""
        return f"Restored {backup.name}.{note}"

    with tempfile.TemporaryDirectory(dir=database.parent, prefix=".restore-") as work:
        staged = Path(work) / DB_FILE
        if app != "hub":
            return await _audited(
                settings,
                app,
                actor,
                "restore",
                backup.name,
                lambda: replace(staged, prepare(staged)),
            )
        return await _restore_hub(settings, backup, actor, database, staged, prepare, replace)


def _readable(database: Path) -> bool:
    """Whether what a restore keeps from the running database (revocations) can be trusted: both
    tables are there and whole, their indexes too. An emptied file holds neither."""
    wanted = ("hub_tokens", "hub_invites")
    try:
        with closing(sqlite3.connect(database, timeout=30)) as con:
            tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
            return tables.issuperset(wanted) and all(
                con.execute(f"PRAGMA integrity_check({t})").fetchone()[0] == "ok" for t in wanted
            )
    except sqlite3.DatabaseError:
        return False


async def _restore_hub(settings, backup, actor, database, staged, prepare, replace) -> str:
    """The hub's audit log is in the database being replaced: the record goes into the restored
    one before it takes its place, so it is never missing. A refusal goes into the current one."""
    entry = _entry("hub", actor, "restore", backup.name)
    try:
        key = prepare(staged)
        with closing(sqlite3.connect(staged)) as con:
            con.execute("DELETE FROM hub_sessions")  # nobody signed out since is signed back in
            # An agent asks again, unless the running database still says it may apply.
            con.execute("UPDATE hub_tokens SET applies_since = NULL, asks_delete = 1")
            lost = database.is_file() and not _readable(database)
            back: list[str] = []
            changed: list[str] = []
            if lost:  # what was revoked can't be known: cancel everything that was open
                con.execute(
                    "UPDATE hub_tokens SET revoked_at = ? WHERE revoked_at IS NULL",
                    (datetime.now(UTC).isoformat(sep=" "),),
                )
                con.execute("DELETE FROM hub_invites")
            elif database.is_file():
                # A revoked token or a used invite stays gone after a restore.
                con.execute("ATTACH DATABASE ? AS now", (str(database),))
                con.execute(
                    "UPDATE hub_tokens SET revoked_at = ? WHERE revoked_at IS NULL AND id NOT IN "
                    "(SELECT id FROM now.hub_tokens WHERE revoked_at IS NULL)",
                    (datetime.now(UTC).isoformat(sep=" "),),
                )
                con.execute(
                    "DELETE FROM hub_invites WHERE id NOT IN (SELECT id FROM now.hub_invites)"
                )
                if {r[1] for r in con.execute("PRAGMA now.table_info(hub_users)")}:
                    try:
                        # Whoever the running database no longer has comes back with this backup.
                        back = [
                            f"{email or name} ({role or 'no hub role'})"
                            for name, email, role in con.execute(
                                "SELECT u.name, u.email, (SELECT group_concat(g.role) FROM hub_grants g "
                                "WHERE g.subject_kind = 'user' AND g.subject = u.id AND g.app = 'hub') "
                                "FROM hub_users u WHERE u.id NOT IN (SELECT id FROM now.hub_users) "
                                "ORDER BY u.created_at"
                            )
                        ]
                    except sqlite3.Error:  # only the message is lost: the restore goes on
                        back = []
                    try:
                        # Same person, other password: the backup's old one works again.
                        changed = [
                            email or name
                            for name, email in con.execute(
                                "SELECT u.name, u.email FROM hub_users u JOIN now.hub_users n ON n.id = u.id "
                                "WHERE u.password_hash IS NOT n.password_hash ORDER BY u.created_at"
                            )
                        ]
                    except sqlite3.Error:
                        changed = []
                columns = {r[1] for r in con.execute("PRAGMA now.table_info(hub_tokens)")}
                if {"applies_since", "asks_delete"} <= columns:
                    con.execute(
                        "UPDATE hub_tokens SET (applies_since, asks_delete) = "
                        "(SELECT applies_since, asks_delete FROM now.hub_tokens n "
                        "WHERE n.id = hub_tokens.id) "
                        "WHERE id IN (SELECT id FROM now.hub_tokens)"
                    )
                con.commit()
                con.execute("DETACH DATABASE now")
            con.commit()
        async with _audit(settings, "hub", staged) as (audit, _):
            record = await audit.begin_app(entry)
        _flush(staged)
        message = replace(staged, key)
        if lost:
            message += (
                " The old database could not be read, so all access tokens and open invites"
                " were cancelled. Make new ones."
            )
    except Exception as exc:
        if database.is_file():
            try:
                async with _audit(settings, "hub", database) as (audit, _):
                    failed = await audit.begin_app(entry)
                    await audit.finish(failed, "failed", str(exc) or type(exc).__name__)
            except Exception:  # noqa: BLE001 (the refusal itself is what the user must see)
                log.warning("Could not write the audit record of the refused restore")
        raise
    async with _audit(settings, "hub", database) as (audit, _):
        await audit.finish(record, "succeeded", message)
    note = ""
    if back:
        note = (
            " People who are back, with their old password and grants: "
            + ", ".join(back[:20])
            + (f" and {len(back) - 20} more." if len(back) > 20 else ".")
        )
    if changed:
        note += (
            " People who got a new password since the backup: "
            + ", ".join(changed[:20])
            + (f" and {len(changed) - 20} more" if len(changed) > 20 else "")
            + ". Their old password works again."
        )
    return (
        f"{message}{note} Review users, grants and service tokens: "
        "changes made after the backup are undone."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m omnikrux.backup", description="Back up and restore OmniKrux's own data."
    )
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--by", help="who is doing this, for the audit record")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("backup", parents=[shared], help="make a backup")
    add.add_argument("folder", type=Path)
    commands.add_parser("export-key", parents=[shared], help="print the secret key")
    for name, text in (("test", "restore test a backup"), ("restore", "restore a backup")):
        add = commands.add_parser(name, parents=[shared], help=text)
        add.add_argument("backup", type=Path)
        add.add_argument("--key", type=Path, help="the exported secret key")
    add.add_argument("--overwrite", action="store_true", help="replace the current database")
    args = parser.parse_args(argv)

    actor = f"command line ({args.by[:100]})" if args.by else "command line"
    settings = get_settings()
    try:
        if args.command == "backup":
            answer = asyncio.run(backup_command(settings, args.folder, actor))
        elif args.command == "export-key":
            asyncio.run(export_key_command(settings, actor, print))
            return 0  # only the key on standard output
        elif args.command == "test":
            answer = asyncio.run(restore_test(settings, args.backup, actor, args.key))
        else:
            answer = asyncio.run(
                restore(settings, args.backup, actor, overwrite=args.overwrite, key_file=args.key)
            )
    except AuditUnavailable as exc:
        print(f"Nothing was done: the audit log can't be written ({exc.reason}).", file=sys.stderr)
        return 1
    except (Refused, OSError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(answer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
