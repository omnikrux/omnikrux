"""migrate-from-single: move a single-image OmniKrux volume to the hub and Monitoring volumes.

    python -m omnikrux.hub.migrate --from /old --hub /data --monitoring /monitoring-data

The old volume is only read (its database is opened read-only and copied). Clusters, cloud
accounts, discovery and the audit log go to the hub; every monitoring_* table to Monitoring;
the secret key to both. Everything is built aside first and moved in at the very end, so a
failure leaves the new volumes as they were. Volumes that already hold OmniKrux data refuse."""

import argparse
import os
import sqlite3
import sys
import tempfile
from collections.abc import Iterable
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import create_engine

from omnikrux.db import HUB_CHAIN, MIGRATIONS_DIR, upgrade_chain
from omnikrux.security.secrets import write_private

DB_NAME = "omnikrux.db"
KEY_NAME = "secret.key"
# The tables each side keeps; the baselines (h0001, m0001) are these tables exactly as the
# single-image chain left them at 0013, so the split databases need no copying of rows.
MONITORING_BASELINE = "m0001"
HUB_BASELINE = "h0001"


class MigrationRefused(Exception):
    """Said to the user as it is, in plain words."""


def _tables(db: sqlite3.Connection) -> list[str]:
    rows = db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
    return [name for (name,) in rows if not name.startswith("sqlite_")]


def _copy_db(source: str, target: Path, *, uri: bool = False) -> None:
    with sqlite3.connect(source, uri=uri) as src, sqlite3.connect(target) as dst:
        src.backup(dst)
    src.close()
    dst.close()


def _keep_only(path: Path, keep: Iterable[str], version_table: str, revision: str) -> None:
    keep = set(keep)
    db = sqlite3.connect(path)
    try:
        for name in _tables(db):
            if name not in keep:
                db.execute(f'DROP TABLE "{name}"')
        db.execute(f"CREATE TABLE {version_table} (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
        db.execute(f"INSERT INTO {version_table} VALUES (?)", (revision,))
        db.commit()
        db.execute("VACUUM")  # the dropped tables' pages, and their rows, are gone for good
    finally:
        db.close()


def _upgrade(path: Path, chain: Path) -> None:
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            upgrade_chain(connection, chain)
    finally:
        engine.dispose()


def _has_data(folder: Path) -> bool:
    return (folder / DB_NAME).exists() or (folder / KEY_NAME).exists()


def _check_key(path: Path, key: bytes) -> None:
    """The old key must open what the old database holds, or nothing would read after the move."""
    try:
        fernet = Fernet(key)
    except ValueError:
        raise MigrationRefused(f"The old volume's {KEY_NAME} isn't a valid key.") from None
    db = sqlite3.connect(path)
    try:
        row = db.execute("SELECT kubeconfig_encrypted FROM clusters LIMIT 1").fetchone()
    finally:
        db.close()
    if row is not None:
        try:
            fernet.decrypt(row[0])
        except InvalidToken:
            raise MigrationRefused(
                f"The old volume's {KEY_NAME} doesn't open its clusters. If the old container "
                "had OMNIKRUX_SECRET_KEY set, put that key in the old volume's secret.key first."
            ) from None


def migrate(old: Path, hub: Path, monitoring: Path) -> str:
    old_db, old_key = old / DB_NAME, old / KEY_NAME
    if not old_db.is_file():
        raise MigrationRefused(f"There is no {DB_NAME} in {old}: is that the old volume?")
    if not old_key.is_file():
        raise MigrationRefused(f"There is no {KEY_NAME} in {old}: is that the old volume?")
    for folder in (hub, monitoring):
        if not folder.is_dir():
            raise MigrationRefused(f"{folder} isn't there: mount the new volume first.")
        if _has_data(folder):
            raise MigrationRefused(
                f"{folder} already holds OmniKrux data. Nothing was changed; this runs only "
                "on empty volumes."
            )
    key = old_key.read_bytes().strip()

    with tempfile.TemporaryDirectory() as work:
        copy = Path(work) / DB_NAME
        _copy_db(f"{old_db.resolve().as_uri()}?mode=ro", copy, uri=True)
        _upgrade(copy, MIGRATIONS_DIR)
        _check_key(copy, key)
        with sqlite3.connect(copy) as db:
            tables = _tables(db)
        db.close()
        monitoring_tables = [t for t in tables if t.startswith("monitoring_")]
        hub_tables = [t for t in tables if t not in monitoring_tables and t != "alembic_version"]

        # Built in the target folders under a temporary name, then renamed: same volume.
        staged: list[tuple[Path, Path]] = []
        try:
            hub_db = hub / f".{DB_NAME}.migrating"
            _copy_db(str(copy), hub_db)
            staged.append((hub_db, hub / DB_NAME))
            _keep_only(hub_db, hub_tables, "alembic_version_hub", HUB_BASELINE)
            _upgrade(hub_db, HUB_CHAIN)
            monitoring_db = monitoring / f".{DB_NAME}.migrating"
            _copy_db(str(copy), monitoring_db)
            staged.append((monitoring_db, monitoring / DB_NAME))
            _keep_only(
                monitoring_db,
                monitoring_tables,
                "alembic_version_monitoring",
                MONITORING_BASELINE,
            )
            for folder in (hub, monitoring):
                key_file = folder / f".{KEY_NAME}.migrating"
                key_file.unlink(missing_ok=True)  # left by a run that stopped halfway
                write_private(key_file, key)
                staged.append((key_file, folder / KEY_NAME))
            moved: list[Path] = []
            try:
                # Keys first: a hub started on a half-moved volume must not make a new key.
                # A link never overwrites a file a starting hub may have just made.
                for tmp, final in sorted(staged, key=lambda s: s[1].name != KEY_NAME):
                    os.link(tmp, final)
                    moved.append(final)
            except OSError:
                for final in moved:
                    final.unlink(missing_ok=True)
                raise
        finally:
            for tmp, _ in staged:
                tmp.unlink(missing_ok=True)

    with sqlite3.connect(hub / DB_NAME) as db:
        counts = {
            name: db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            for name in ("clusters", "cloud_accounts", "audit")
        }
    db.close()
    return (
        f"Moved {counts['clusters']} clusters, {counts['cloud_accounts']} cloud accounts and "
        f"{counts['audit']} audit records to the hub, and {len(monitoring_tables)} Monitoring "
        "tables to Monitoring. The old volume wasn't changed."
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m omnikrux.hub.migrate",
        description="Move a single-image OmniKrux volume to the hub and Monitoring volumes.",
    )
    parser.add_argument("--from", dest="old", type=Path, required=True, help="the old volume")
    parser.add_argument("--hub", type=Path, required=True, help="the hub's new volume")
    parser.add_argument("--monitoring", type=Path, required=True, help="Monitoring's new volume")
    args = parser.parse_args(argv)
    try:
        print(migrate(args.old, args.hub, args.monitoring))
    except MigrationRefused as exc:
        print(f"Nothing was moved: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 (said in plain words; the new volumes stay empty)
        print(
            f"Nothing was moved: the migration stopped ({type(exc).__name__}: {exc}). "
            "The old volume and the new volumes are as they were.",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
