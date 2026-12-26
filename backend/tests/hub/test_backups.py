"""The backup schedule: one plan, each app reads only its own times, one notice per failure."""

import asyncio
import json

from sqlalchemy import delete

from omnikrux.audit.store import AppAuditEntry
from omnikrux.hub.backups import _settled, record
from omnikrux.hub.models import HubSetting
from omnikrux.security.identity import Grant
from tests.hub.test_account_owners import _as, _person

PLAN = {"every": "day", "hour": 4, "keep": 5}


def _titles(hub):
    return [n["title"] for n in hub.get("/api/hub/notices").json()["notices"]]


def _run_by_app(hub, action, outcome, message="x", actor="schedule", app="email"):
    entry = {"by": app, "scope": "app", "actor": actor, "action": action, "app": app}
    entry |= {"kind": "Backup"}
    rid = hub.internal("POST", "/internal/audit", app=app, json=entry).json()["id"]
    body = {"outcome": outcome, "message": message}
    hub.internal("POST", f"/internal/audit/{rid}/finish", app=app, json=body)


def test_the_plan_defaults_off_and_is_saved_audited_and_limited(hub):
    first = hub.get("/api/hub/backups").json()
    assert first["plan"] == {"every": "off", "hour": 3, "keep": 3}
    assert first["apps"][0]["app"] == "hub"
    for bad in ({"every": "hour"}, {"hour": 24}, {"keep": 0}, {"keep": 15}):
        assert hub.put("/api/hub/backups", json=PLAN | bad).status_code == 422
    saved = hub.put("/api/hub/backups", json=PLAN | {"version": first["version"]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["plan"] == PLAN
    records = hub.get("/api/audit").json()["records"]
    assert [r for r in records if r["action"] == "backup_plan_change"]


def test_a_second_person_with_an_old_screen_is_refused(hub):
    old = hub.get("/api/hub/backups").json()["version"]
    assert hub.put("/api/hub/backups", json=PLAN | {"version": old}).status_code == 200
    again = hub.put("/api/hub/backups", json=PLAN | {"keep": 2, "version": old})
    assert again.status_code == 409


def test_each_app_reads_only_its_own_times(hub):
    hub.register("email")
    hub.register("calendar")
    _run_by_app(hub, "backup", "succeeded", app="email")
    mine = hub.internal("GET", "/internal/backup-plan", app="email").json()
    other = hub.internal("GET", "/internal/backup-plan", app="calendar").json()
    assert mine["last_backup"] and mine["every"] == "off" and mine["keep"] == 3
    assert other["last_backup"] is None
    assert "apps" not in mine


def test_the_first_failure_gives_one_notice_and_a_good_run_clears_it(hub):
    hub.register("email")
    _run_by_app(hub, "backup", "failed", "Not enough free space for a backup")
    _run_by_app(hub, "backup", "failed", "Not enough free space for a backup")
    assert _titles(hub).count("A scheduled backup failed: email") == 1
    row = next(a for a in hub.get("/api/hub/backups").json()["apps"] if a["app"] == "email")
    assert row["failed_at"] and "free space" in row["message"]
    _run_by_app(hub, "backup", "succeeded")
    row = next(a for a in hub.get("/api/hub/backups").json()["apps"] if a["app"] == "email")
    assert row["failed_at"] is None and row["last_backup"]
    _run_by_app(hub, "backup", "failed")  # a new failure after a good run speaks again
    assert _titles(hub).count("A scheduled backup failed: email") == 2


def test_a_restore_test_failure_has_its_own_words(hub):
    hub.register("email")
    _run_by_app(hub, "restore_test", "failed", "Restore test failed: damaged")
    assert "A restore test failed: email" in _titles(hub)


def test_a_backup_failure_is_told_even_when_a_restore_test_failed_first(hub):
    hub.register("email")
    _run_by_app(hub, "restore_test", "failed", "damaged")
    _run_by_app(hub, "backup", "failed", "no space")
    assert "A restore test failed: email" in _titles(hub)
    assert "A scheduled backup failed: email" in _titles(hub)
    _run_by_app(hub, "backup", "succeeded")  # the restore test failure stays open
    row = next(a for a in hub.get("/api/hub/backups").json()["apps"] if a["app"] == "email")
    assert row["message"] == "damaged"


def test_a_backup_the_process_was_killed_in_counts_as_a_failure(hub):
    hub.register("email")
    entry = {"by": "email", "scope": "app", "actor": "schedule", "action": "backup", "app": "email"}
    hub.internal("POST", "/internal/audit", app="email", json=entry | {"kind": "Backup"})
    hub.run(hub.app.state.audit.mark_interrupted())
    mine = hub.internal("GET", "/internal/backup-plan", app="email").json()
    assert mine["failed_at"] and "cut off" in mine["message"]
    assert _titles(hub).count("A scheduled backup failed: email") == 1


def test_a_killed_backup_is_told_even_when_a_restore_test_failed_before(hub):
    hub.register("email")
    _run_by_app(hub, "restore_test", "failed", "damaged")
    entry = {"by": "email", "scope": "app", "actor": "schedule", "action": "backup", "app": "email"}
    hub.internal("POST", "/internal/audit", app="email", json=entry | {"kind": "Backup"})
    hub.run(hub.app.state.audit.mark_interrupted())
    assert "cut off" in hub.internal("GET", "/internal/backup-plan", app="email").json()["message"]
    assert "A scheduled backup failed: email" in _titles(hub)


def test_a_failed_run_by_hand_gives_no_notice(hub):
    hub.register("email")
    _run_by_app(hub, "backup", "failed", actor="command line")
    assert not [t for t in _titles(hub) if "failed" in t]
    row = next(a for a in hub.get("/api/hub/backups").json()["apps"] if a["app"] == "email")
    assert row["failed_at"] is None


def test_the_hubs_own_failure_is_recorded_the_same_way(hub):
    hub.run(record(hub.app.state, "hub", "backup", False, "disk full"))
    hub.run(record(hub.app.state, "hub", "backup", False, "disk full"))
    assert _titles(hub).count("A scheduled backup failed: hub") == 1
    hub.run(record(hub.app.state, "hub", "backup", True, "ok"))
    row = hub.get("/api/hub/backups").json()["apps"][0]
    assert row["failed_at"] is None
    json.dumps(row)


def test_viewers_read_the_plan_and_only_administrators_change_it(hub):
    viewer = _person(hub, "vic", grant=Grant("viewer", "omnikrux"))
    nobody = _person(hub, "nan", grant=Grant("viewer", "email"))
    admin = _person(hub, "ada", grant=Grant("admin", "omnikrux"))
    version = hub.get("/api/hub/backups").json()["version"]
    _as(hub, nobody)
    assert hub.get("/api/hub/backups").status_code == 403
    _as(hub, viewer)
    assert hub.get("/api/hub/backups").status_code == 200
    assert hub.put("/api/hub/backups", json=PLAN | {"version": version}).status_code == 403
    _as(hub, admin)
    assert hub.put("/api/hub/backups", json=PLAN | {"version": version}).status_code == 200


def test_a_copy_made_while_a_record_was_open_and_then_restored_is_not_a_failure(hub):
    audit = hub.app.state.audit

    async def start(action, actor):
        entry = AppAuditEntry(actor=actor, app="hub", action=action, kind="Backup", name="hub")
        return await audit.begin_app(entry)

    hub.run(start("backup", "schedule"))
    hub.run(audit.mark_interrupted())  # the restored copy had the record still open
    record_id = hub.run(start("restore", "command line"))
    hub.run(audit.finish(record_id, "succeeded", "restored"))
    row = next(a for a in hub.get("/api/hub/backups").json()["apps"] if a["app"] == "hub")
    assert row["failed_at"] is None
    assert not [t for t in _titles(hub) if "failed" in t]
    hub.run(start("backup", "schedule"))  # a later cut-off run is still a failure
    hub.run(audit.mark_interrupted())
    row = next(a for a in hub.get("/api/hub/backups").json()["apps"] if a["app"] == "hub")
    assert row["failed_at"]


def test_two_settles_at_once_tell_once(hub):
    hub.register("email")
    entry = {"by": "email", "scope": "app", "actor": "schedule", "action": "backup", "app": "email"}
    hub.internal("POST", "/internal/audit", app="email", json=entry | {"kind": "Backup"})
    state = hub.app.state
    hub.run(state.audit.mark_interrupted())
    hub.run(_clear_failure(state))  # mark_interrupted may have told already: start from nothing
    before = _titles(hub).count("A scheduled backup failed: email")

    async def both():
        await asyncio.gather(_settled(state, "email"), _settled(state, "email"))

    hub.run(both())
    assert _titles(hub).count("A scheduled backup failed: email") - before <= 1


async def _clear_failure(state):
    async with state.sessionmaker() as session:
        await session.execute(delete(HubSetting).where(HubSetting.key == "backup_failed:email"))
        await session.commit()


def test_an_old_cut_off_run_before_a_good_backup_is_not_told(hub):
    hub.register("email")
    entry = {"by": "email", "scope": "app", "actor": "schedule", "action": "backup", "app": "email"}
    hub.internal("POST", "/internal/audit", app="email", json=entry | {"kind": "Backup"})
    hub.run(hub.app.state.audit.mark_interrupted())
    hub.run(_clear_failure(hub.app.state))
    _run_by_app(hub, "backup", "succeeded")
    mine = hub.internal("GET", "/internal/backup-plan", app="email").json()
    assert mine["failed_at"] is None


def test_a_backup_by_hand_clears_a_scheduled_failure(hub):
    hub.register("email")
    _run_by_app(hub, "backup", "failed", "no space")
    _run_by_app(hub, "backup", "succeeded", actor="ann")
    row = next(a for a in hub.get("/api/hub/backups").json()["apps"] if a["app"] == "email")
    assert row["failed_at"] is None
