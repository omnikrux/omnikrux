"""Kept "what changed" pages from before passwords were hidden are forgotten on upgrade."""

import sqlite3

from sqlalchemy import create_engine

from omnikrux.db import INFRA_CHAIN, upgrade_chain


def test_upgrade_forgets_only_the_kept_changes(tmp_path):
    db = tmp_path / "infra.db"
    engine = create_engine(f"sqlite:///{db}")
    with engine.begin() as connection:
        upgrade_chain(connection, INFRA_CHAIN, "i0017")
    with sqlite3.connect(db) as raw:
        for key in ("changes:r1", "health:r1"):
            raw.execute("INSERT INTO infra_reads VALUES (?, '{}', '2026-12-24 00:00:00')", (key,))
    raw.close()
    with engine.begin() as connection:
        upgrade_chain(connection, INFRA_CHAIN, "i0018")
    engine.dispose()
    with sqlite3.connect(db) as raw:
        assert raw.execute("SELECT key FROM infra_reads").fetchall() == [("health:r1",)]
    raw.close()
