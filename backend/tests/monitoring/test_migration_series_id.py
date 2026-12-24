"""m0005: stored alert instances get the id the engine now computes, and keep every row."""

import importlib.util
import json
import sqlite3
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations

from omnikrux.monitoring.alerts.evaluate import fingerprint, series_id

VERSIONS = Path(__file__).parents[2] / "omnikrux" / "monitoring" / "migrations" / "versions"


def _migration():
    spec = importlib.util.spec_from_file_location("m0005", VERSIONS / "m0005_series_id.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _upgrade(db: sqlite3.Connection) -> None:
    from sqlalchemy import create_engine

    engine = create_engine("sqlite://", creator=lambda: db)
    with engine.connect() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            _migration().upgrade()
        conn.commit()


def test_old_ids_become_series_ids_and_running_twice_changes_nothing(tmp_path):
    db = sqlite3.connect(tmp_path / "old.db")
    db.execute(
        "CREATE TABLE monitoring_alert_instances (target_id VARCHAR NOT NULL, "
        "fingerprint VARCHAR NOT NULL, labels TEXT NOT NULL, state VARCHAR NOT NULL, "
        "PRIMARY KEY (target_id, fingerprint))"
    )
    db.execute("CREATE TABLE monitoring_alert_targets (id VARCHAR PRIMARY KEY, engine VARCHAR)")
    db.executemany(
        "INSERT INTO monitoring_alert_targets VALUES (?, ?)",
        [("t1", "omnikrux"), ("t2", "omnikrux"), ("t3", "omnikrux"), ("t4", "tool")],
    )
    tool_labels = {"alertname": "Tool", "project": "own"}
    db.execute(
        "INSERT INTO monitoring_alert_instances VALUES ('t4', ?, ?, 'firing')",
        (fingerprint(tool_labels), json.dumps(tool_labels)),
    )
    rows = [
        ("t1", {"route": "/a", "alertname": "Old", "severity": "warning", "project": "p"}),
        ("t1", {"route": "/b", "alertname": "Old", "severity": "warning", "project": "p"}),
        ("t2", {"alertname": "Other", "omnikrux_rule": "r1"}),
    ]
    for target, labels in rows:
        db.execute(
            "INSERT INTO monitoring_alert_instances VALUES (?, ?, ?, 'firing')",
            (target, fingerprint(labels), json.dumps(labels)),
        )
    db.execute("INSERT INTO monitoring_alert_instances VALUES ('t3', 'x', 'not json', 'firing')")
    db.commit()

    _upgrade(db)
    first = sorted(db.execute("SELECT * FROM monitoring_alert_instances").fetchall())
    _upgrade(db)
    assert sorted(db.execute("SELECT * FROM monitoring_alert_instances").fetchall()) == first

    assert len(first) == 5
    assert ("t4", fingerprint(tool_labels)) in {(t, f) for t, f, _, _ in first}
    got = {(t, f) for t, f, _, _ in first}
    for target, labels in rows:
        assert (target, series_id(labels)) in got
    assert ("t3", "x") in got
