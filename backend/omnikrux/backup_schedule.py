"""Backups and restore tests on a schedule. Every process (the hub and each app that keeps data)
runs this on its own data; the hub only keeps the plan. Copies go to <data_dir>/backups/scheduled,
so a copy made by hand in <data_dir>/backups is never touched."""

import asyncio
import json
import logging
import re
import shutil
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from omnikrux.backup import MANIFEST, _database, _own_app, backup_command, restore_test
from omnikrux.config import Settings

log = logging.getLogger(__name__)

FOLDER = "backups/scheduled"
ACTOR = "schedule"
LOOK_SECONDS = 600
FIRST_LOOK_SECONDS = 120
RETRY_AFTER = timedelta(hours=1)
TEST_EVERY = timedelta(days=30)
PARTIAL_AFTER = timedelta(hours=1)  # a younger half-made folder may be a run still writing
# What make_backup writes: <app>-<time>, built under a leading dot and a .partial ending.
_NAME = re.compile(r"^(?P<app>[a-z]+)-\d{8}T\d{12}Z$")
_PARTIAL = ".partial"


def newest_planned(plan: dict, now: datetime) -> datetime:
    at = now.replace(hour=plan["hour"], minute=0, second=0, microsecond=0)
    if plan["every"] == "week":  # Sunday
        at -= timedelta(days=(at.weekday() + 1) % 7)
        return at - timedelta(days=7) if at > now else at
    return at - timedelta(days=1) if at > now else at


def due(plan: dict, last: datetime | None, failed: datetime | None, now: datetime) -> bool:
    if plan["every"] not in ("day", "week"):
        return False
    if failed is not None and now - failed < RETRY_AFTER:
        return False
    return last is None or last < newest_planned(plan, now)


def test_due(last_test: datetime | None, now: datetime) -> bool:
    return last_test is None or now - last_test >= TEST_EVERY


def _own_backup(path: Path, app: str) -> bool:
    """A finished backup of this app: a real folder (no link), named as make_backup names it,
    whose manifest names this app."""
    match = _NAME.match(path.name)
    if path.is_symlink() or not path.is_dir() or not match or match["app"] != app:
        return False
    try:
        return json.loads((path / MANIFEST).read_text(encoding="utf-8"))["app"] == app
    except (OSError, ValueError, KeyError, TypeError):
        return False


def backups(folder: Path, app: str) -> list[Path]:
    """This app's finished backups, oldest first."""
    if not folder.is_dir():
        return []
    return sorted((p for p in folder.iterdir() if _own_backup(p, app)), key=lambda p: p.name)


def _remove(path: Path) -> str | None:
    """Rename first (a delete cut short must not leave a folder that no longer looks ours),
    then delete. One that cannot be removed is logged and the rest go on."""
    try:
        gone = path
        if not path.name.endswith(_PARTIAL):
            gone = path.with_name(f".{path.name}{_PARTIAL}")
            path.rename(gone)
        shutil.rmtree(gone)
    except OSError as exc:
        log.warning("Could not remove %s (%s)", path.name, type(exc).__name__)
        return None
    return path.name


def leftovers(folder: Path, scratch: Path, app: str, now: datetime) -> list[str]:
    """Remove what a run that was cut off left: this app's old half-made folders and old
    restore-test copies. A younger one may be a run still writing."""

    def old(path: Path) -> bool:
        stale = now - datetime.fromtimestamp(path.stat().st_mtime, UTC) > PARTIAL_AFTER
        return stale and path.is_dir() and not path.is_symlink()

    found: list[Path] = []
    if folder.is_dir():
        for path in folder.iterdir():
            name = path.name
            match = (
                _NAME.match(name[1:-8])
                if name.startswith(".") and name.endswith(_PARTIAL)
                else None
            )
            if match and match["app"] == app and old(path):
                found.append(path)
    if scratch.is_dir():
        found += [p for p in scratch.glob(".restore-test-*") if old(p)]
    return [n for p in found if (n := _remove(p))]


def tidy(folder: Path, app: str, keep: int) -> list[str]:
    """Remove this app's old backups beyond `keep`. Everything else stays. Call it only after a
    new backup is complete."""
    return [n for p in backups(folder, app)[:-keep] if (n := _remove(p))]


def _when(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


async def _in_thread(work: Awaitable[str]) -> str:
    """The copy blocks, so it runs apart from the app's loop, in a loop of its own."""
    return await asyncio.to_thread(asyncio.run, work)


async def run_once(
    settings: Settings, plan: dict, report: Callable[[str, bool, str], Awaitable[None]] | None
) -> None:
    """One look: a backup when one is due, then, when a month has passed, a restore test of it.
    `plan` is what the hub answers: the schedule and this app's own times. A failure is
    reported and ends the look; a failed backup is tried again an hour later, a failed test with
    the next backup."""
    now = datetime.now(UTC)
    failed = _when(plan.get("failed_at"))
    folder = settings.data_dir / FOLDER
    app = _own_app(_database(settings))

    async def step(kind: str, work: Awaitable[str]) -> bool:
        try:
            message = await _in_thread(work)
        except Exception as exc:  # noqa: BLE001 (a failed run is reported, never raised)
            text = str(exc) or type(exc).__name__
            log.warning("Scheduled %s failed: %s", kind, text)
            if report:
                await report(kind, False, text)
            return False
        if report:
            await report(kind, True, message)
        return True

    if not due(plan, _when(plan.get("last_backup")), failed, now):
        return
    leftovers(folder, _database(settings).parent, app, now)
    if not await step("backup", backup_command(settings, folder, ACTOR)):
        return
    tidy(folder, app, plan["keep"])
    # Only right after a new backup: a failing test then runs once per backup, not every hour.
    if test_due(_when(plan.get("last_restore_test")), now):
        await step("restore_test", restore_test(settings, backups(folder, app)[-1], ACTOR))


async def scheduled_backups(
    settings: Settings,
    read_plan: Callable[[], Awaitable[dict[str, Any] | None]],
    report: Callable[[str, bool, str], Awaitable[None]] | None = None,
) -> None:
    await asyncio.sleep(FIRST_LOOK_SECONDS)
    while True:
        try:
            if (plan := await read_plan()) is not None:
                await run_once(settings, plan, report)
        except Exception as exc:  # noqa: BLE001 (the hub away, or any slip: look again later)
            log.warning("The scheduled backup could not look (%s)", type(exc).__name__)
        await asyncio.sleep(LOOK_SECONDS)
