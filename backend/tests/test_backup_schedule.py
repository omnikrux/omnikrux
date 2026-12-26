"""Backups on a schedule: when one is due, what is tidied, and a real run end to end."""

import asyncio
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from omnikrux import backup, db
from omnikrux import backup_schedule as sched
from omnikrux.backup_schedule import FOLDER
from omnikrux.config import Settings
from omnikrux.security.secrets import SecretBox

NOW = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)  # a Friday
DAY = {"every": "day", "hour": 3, "keep": 2}
WEEK = {"every": "week", "hour": 3, "keep": 2}
FRESH = {"last_backup": None, "last_restore_test": None, "failed_at": None}


def at(*args):
    return datetime(*args, tzinfo=UTC)


def test_due_for_a_day():
    assert sched.due(DAY, at(2026, 12, 24, 3, 5), None, NOW)  # today's is missing
    assert not sched.due(DAY, at(2026, 12, 25, 3, 5), None, NOW)
    assert not sched.due(DAY, at(2026, 12, 24, 3, 5), None, at(2026, 12, 25, 2, 0))  # before it
    assert sched.due(DAY, None, None, NOW)  # never backed up
    assert not sched.due(DAY | {"every": "off"}, None, None, NOW)


def test_a_week_runs_on_sunday():
    assert not sched.due(WEEK, at(2026, 12, 20, 3, 1), None, NOW)  # Sunday the 20th is the newest
    assert sched.due(WEEK, at(2026, 12, 19, 9, 0), None, NOW)
    assert sched.due(WEEK, at(2026, 12, 20, 3, 1), None, at(2026, 12, 27, 3, 1))


def test_a_long_stop_runs_once_and_a_new_year_is_no_trouble():
    assert sched.due(DAY, at(2026, 12, 1, 3, 0), None, NOW)
    assert sched.newest_planned(DAY, NOW) == at(2026, 12, 25, 3, 0)  # one run, not one per day
    assert not sched.due(DAY, at(2027, 1, 1, 3, 0), None, at(2027, 1, 1, 12, 0))
    assert sched.due(DAY, at(2026, 12, 31, 3, 0), None, at(2027, 1, 1, 3, 0))
    assert sched.newest_planned(WEEK, at(2027, 1, 2, 12, 0)) == at(2026, 12, 27, 3, 0)


def test_after_a_failure_it_waits_an_hour():
    last = at(2026, 12, 20, 3, 0)
    assert not sched.due(DAY, last, NOW - timedelta(minutes=59), NOW)
    assert sched.due(DAY, last, NOW - timedelta(minutes=61), NOW)


def test_a_restore_test_is_due_after_thirty_days():
    assert sched.test_due(None, NOW)
    assert not sched.test_due(NOW - timedelta(days=29), NOW)
    assert sched.test_due(NOW - timedelta(days=30), NOW)


S = ["20261201T030000000001", "20261202T030000000001", "20261203T030000000001"]


def _backup(folder, app, stamp, manifest_app=None):
    path = folder / f"{app}-{stamp}Z"
    path.mkdir(parents=True)
    (path / "manifest.json").write_text(json.dumps({"app": manifest_app or app}))
    return path


def test_tidy_keeps_the_newest_and_touches_nothing_else(tmp_path):
    mine = [_backup(tmp_path, "email", s) for s in S]
    other = _backup(tmp_path, "calendar", S[0])
    lying = _backup(tmp_path, "email", "20261130T030000000001", manifest_app="calendar")
    foreign = tmp_path / "my-own-folder"
    foreign.mkdir()
    note = tmp_path / "email-notes.txt"
    note.write_text("x")
    unreadable = tmp_path / "email-20261129T030000000001Z"
    unreadable.mkdir()
    (unreadable / "manifest.json").write_text("{not json")
    assert sched.tidy(tmp_path, "email", 2) == [mine[0].name]
    assert not mine[0].exists() and mine[1].exists() and mine[2].exists()
    for kept in (other, lying, foreign, unreadable, note):
        assert kept.exists()


def test_tidy_leaves_a_link_alone(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "keep.txt").write_text("x")
    folder = tmp_path / "backups"
    folder.mkdir()
    link = folder / f"email-{S[0]}Z"
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        pytest.skip("links need a privilege here")
    _backup(folder, "email", S[1])
    _backup(folder, "email", S[2])
    sched.tidy(folder, "email", 1)
    assert link.is_symlink() and (target / "keep.txt").exists()


def test_leftovers_removes_only_its_own_old_half_made_folders(tmp_path):
    old = tmp_path / f".email-{S[0]}Z.partial"
    young = tmp_path / f".email-{S[1]}Z.partial"
    other = tmp_path / f".calendar-{S[0]}Z.partial"
    scratch = tmp_path / "data"
    cut = scratch / ".restore-test-abc"
    for path in (old, young, other, cut):
        path.mkdir(parents=True)
        (path / "omnikrux.db").write_text("half")
    long_ago = time.time() - 7200
    for path in (old, other, cut):
        os.utime(path, (long_ago, long_ago))
    sched.leftovers(tmp_path, scratch, "email", datetime.now(UTC))
    assert not old.exists() and not cut.exists()
    assert young.exists()  # may be a run still writing
    assert other.exists()  # another app's


def _database(folder, app="hub"):
    folder.mkdir(parents=True, exist_ok=True)
    database = folder / "omnikrux.db"
    db.upgrade_file(database, getattr(db, f"{app.upper()}_CHAIN"))
    with closing(sqlite3.connect(database)) as con:
        con.execute("PRAGMA journal_mode=WAL")
    return Settings(data_dir=folder)


async def test_a_real_hub_backup_and_restore_test_end_in_the_facts(tmp_path):
    settings = _database(tmp_path / "hub")
    SecretBox.from_settings(settings)
    told = []

    async def report(kind, ok, message):
        told.append((kind, ok))

    await sched.run_once(settings, DAY | FRESH, report)
    assert told == [("backup", True), ("restore_test", True)]
    [made] = (settings.data_dir / FOLDER).glob("hub-*")
    assert made.is_dir()
    with closing(sqlite3.connect(settings.data_dir / "omnikrux.db")) as con:
        actions = list(con.execute("SELECT action, actor, outcome FROM audit"))
        noted = {k for (k,) in con.execute("SELECT key FROM hub_settings")}
    assert ("backup", "schedule", "succeeded") in actions
    assert ("restore_test", "schedule", "succeeded") in actions
    assert {"last_backup:hub", "last_restore_test:hub"} <= noted


async def test_a_failed_restore_test_waits_for_the_next_backup(tmp_path, monkeypatch):
    settings = _database(tmp_path / "hub")
    SecretBox.from_settings(settings)
    told = []

    async def report(kind, ok, message):
        told.append((kind, ok))

    async def broken(*args):
        raise RuntimeError("damaged")

    monkeypatch.setattr(sched, "restore_test", broken)
    await sched.run_once(settings, DAY | FRESH, report)
    assert told == [("backup", True), ("restore_test", False)]
    told.clear()
    now = datetime.now(UTC)
    later = DAY | {
        "last_backup": now.isoformat(),
        "last_restore_test": None,
        "failed_at": (now - timedelta(hours=2)).isoformat(),
    }
    await sched.run_once(settings, later, report)  # two hours on, no backup due
    assert told == []


async def test_not_enough_space_writes_nothing_and_says_how_much(tmp_path, monkeypatch):
    settings = _database(tmp_path / "hub")
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: type("U", (), {"free": 5 * 2**20})())
    told = []

    async def report(kind, ok, message):
        told.append((kind, ok, message))

    await sched.run_once(settings, DAY | FRESH, report)
    [(kind, ok, message)] = told  # no restore test on a backup that failed
    assert (kind, ok) == ("backup", False)
    assert "5 MB are free" in message and "needs about" in message
    assert list((settings.data_dir / FOLDER).glob("*")) == []


async def test_an_old_backup_stays_when_the_new_one_fails(tmp_path, monkeypatch):
    settings = _database(tmp_path / "hub")
    folder = settings.data_dir / FOLDER
    old = [_backup(folder, "hub", s) for s in S[:2]]
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda p: type("U", (), {"free": 0})())
    await sched.run_once(settings, DAY | FRESH | {"keep": 1}, None)
    assert all(p.exists() for p in old)


async def test_the_app_answers_while_a_slow_backup_runs(tmp_path, monkeypatch):
    settings = _database(tmp_path / "hub")
    real = backup.make_backup

    def slow(*args):
        time.sleep(0.6)
        return real(*args)

    monkeypatch.setattr(backup, "make_backup", slow)
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1

    task = asyncio.create_task(ticker())
    await sched.run_once(settings, DAY | FRESH | {"last_restore_test": NOW.isoformat()}, None)
    task.cancel()
    assert ticks >= 5


async def test_an_app_backs_up_through_the_hub_and_tests_it(tmp_path, monkeypatch):
    settings = _database(tmp_path / "email", "email")
    settings = settings.model_copy(update={"join_key": "k" * 32, "hub_url": "http://hub.test"})
    written = []

    class Audit:
        def __init__(self, client, app_id):
            pass

        async def begin_app(self, entry):
            written.append([entry.action, entry.actor])
            return len(written) - 1

        async def finish(self, record_id, outcome, message=None):
            written[record_id].append(outcome)
            return True

    monkeypatch.setattr("omnikrux.appkit.RemoteAudit", Audit)
    await sched.run_once(settings, DAY | FRESH, None)
    assert written == [
        ["backup", "schedule", "succeeded"],
        ["restore_test", "schedule", "succeeded"],
    ]


async def test_the_hub_away_means_no_run_and_no_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(sched, "FIRST_LOOK_SECONDS", 0)
    monkeypatch.setattr(sched, "LOOK_SECONDS", 0.01)
    looks = 0

    async def away():
        nonlocal looks
        looks += 1
        raise ConnectionError("hub away")

    task = asyncio.create_task(sched.scheduled_backups(Settings(data_dir=tmp_path), away))
    await asyncio.sleep(0.15)
    assert not task.done() and looks >= 3
    task.cancel()
    assert not (tmp_path / "backups").exists()


def test_the_folder_is_outside_the_one_the_old_cron_recipe_deleted():
    assert not (Path("/data") / FOLDER).is_relative_to(Path("/data/backups"))
