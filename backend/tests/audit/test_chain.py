"""The audit trail as proof: the hash chain, its check, pruning with a checkpoint, the export
and the retention setting."""

import asyncio
import csv
import io
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import delete, text, update

from omnikrux.audit.models import AuditRecord
from omnikrux.audit.store import (
    GENESIS,
    INTERRUPTED,
    AppAuditEntry,
    AuditLog,
    begin_hash,
    end_hash,
)
from omnikrux.config import Settings
from omnikrux.db import init_db, make_engine, make_sessionmaker
from omnikrux.main import create_app


def change(name: str = "web") -> AppAuditEntry:
    return AppAuditEntry("local", "monitoring", "source_change", "source", name, {"n": name})


@pytest.fixture
async def chain(tmp_path):
    """(audit log, engine) on a fresh database."""
    engine = make_engine(Settings(data_dir=tmp_path, kubeconfig="", in_container=False).db_url)
    await init_db(engine)
    yield AuditLog(make_sessionmaker(engine), registry=None), engine  # type: ignore[arg-type]
    await engine.dispose()


async def write(audit: AuditLog, count: int, name: str = "web") -> list[int]:
    ids = []
    for _ in range(count):
        ids.append(await audit.begin_app(change(name)))
        await audit.finish(ids[-1], "succeeded", "Saved.")
    return ids


async def sql(engine, statement) -> None:
    async with engine.begin() as conn:
        await conn.execute(statement)


async def test_a_fresh_database_starts_the_chain_and_checks_intact(chain):
    audit, _ = chain
    await audit.start_chain()
    await audit.start_chain()  # only once
    [started] = (await audit.list()).records
    assert (started.app, started.action, started.outcome, started.chained) == (
        "hub",
        "audit_chain_start",
        "succeeded",
        True,
    )
    await write(audit, 3)
    status = await audit.check()
    assert status.intact and status.broken_id is None


async def test_older_records_stay_before_the_chain(chain):
    audit, engine = chain
    await sql(
        engine,
        text(
            "INSERT INTO audit (started_at, actor, action, app, cluster_id, cluster_name,"
            " provider, kind, outcome) VALUES ('2026-11-07 10:00:00', 'local', 'scale',"
            " 'kubernetes', 'c', 'c', 'kind', 'pods', 'succeeded'),"
            " ('2026-11-08 10:00:00', 'local', 'shell', 'kubernetes', 'c', 'c', 'kind', 'pods',"
            " 'started')"
        ),
    )
    await audit.start_chain()
    assert await audit.mark_interrupted() == 1  # an old open record still ends in the chain
    new = await write(audit, 1)
    records = {r.id: r for r in (await audit.list()).records}
    assert [records[i].chained for i in (1, 2, 3, new[0])] == [False, False, True, True]
    assert (records[2].outcome, records[2].message, records[2].finished_at) == (
        "unknown",
        INTERRUPTED,
        None,
    )
    assert (await audit.check()).intact


async def test_changing_a_finished_record_breaks_the_check_there(chain):
    audit, engine = chain
    ids = await write(audit, 4)
    await sql(engine, update(AuditRecord).where(AuditRecord.id == ids[2]).values(message="Hm."))
    status = await audit.check()
    assert (status.intact, status.broken_id) == (False, ids[2])
    assert status.broken_at is not None and status.broken_at.tzinfo is not None


@pytest.mark.parametrize("where", ["middle", "newest"])
async def test_removing_a_record_breaks_the_check(chain, where):
    audit, engine = chain
    ids = await write(audit, 4)
    gone = ids[1] if where == "middle" else ids[-1]
    await sql(engine, delete(AuditRecord).where(AuditRecord.id == gone))
    status = await audit.check()
    assert not status.intact
    assert status.broken_id == (ids[2] if where == "middle" else ids[-2])


async def test_a_record_added_by_hand_or_finished_by_hand_breaks_the_check(chain):
    audit, engine = chain
    await write(audit, 1)
    open_id = await audit.begin_app(change())
    await sql(
        engine,
        update(AuditRecord).where(AuditRecord.id == open_id).values(outcome="succeeded"),
    )
    assert (await audit.check()).broken_id == open_id


async def test_a_prune_writes_a_checkpoint_and_the_chain_stays_intact(chain, monkeypatch):
    audit, engine = chain
    monkeypatch.setattr(
        "omnikrux.audit.store._now", lambda: datetime.now(UTC) - timedelta(days=200)
    )
    await write(audit, 3)
    straddling = await audit.begin_app(change("long"))  # begun back then, ends after a new one
    monkeypatch.undo()
    new = await audit.begin_app(change("new"))
    await audit.finish(straddling, "succeeded")
    await audit.finish(new, "succeeded")

    removed = await audit.prune(datetime.now(UTC) - timedelta(days=90))

    assert removed == 4  # chain started and the three old ones
    left = {r.id: r for r in (await audit.list()).records}
    assert straddling in left and new in left  # never cut through the middle of a record
    [checkpoint] = [r for r in left.values() if r.action == "audit_prune"]
    assert checkpoint.details["removed_through"] == 8 and checkpoint.details["records"] == 4
    assert (await audit.check()).intact
    # The next prune takes the record that held it back, still intact.
    assert await audit.prune(datetime.now(UTC) + timedelta(days=1)) >= 2
    assert (await audit.check()).intact
    # Removing a checkpointed stretch without its checkpoint does show.
    await sql(engine, delete(AuditRecord).where(AuditRecord.action == "audit_prune"))
    assert not (await audit.check()).intact


async def test_writers_in_two_processes_never_fork_the_chain(tmp_path):
    """The hub and an app (or two hubs by mistake) on one database file take turns."""
    url = Settings(data_dir=tmp_path, kubeconfig="", in_container=False).db_url
    engines = [make_engine(url), make_engine(url)]
    await init_db(engines[0])
    logs = [AuditLog(make_sessionmaker(e), registry=None) for e in engines]  # type: ignore[arg-type]

    async def one(audit: AuditLog, n: int) -> None:
        await audit.finish(await audit.begin_app(change(f"w{n}")), "succeeded")

    await asyncio.gather(*(one(logs[n % 2], n) for n in range(40)))
    async with engines[0].connect() as conn:
        seqs = (
            (await conn.execute(text("SELECT seq FROM audit UNION ALL SELECT end_seq FROM audit")))
            .scalars()
            .all()
        )
    assert sorted(seqs) == list(range(1, 83))  # chain started + 40 records, two events each
    assert (await logs[1].check()).intact
    for engine in engines:
        await engine.dispose()


def check_offline(records: list[dict]) -> None:
    """What an auditor does with a JSON export: every hash recomputed, every link followed."""
    events = {}
    for record in records:
        assert begin_hash(record) == record["hash"]
        events[record["seq"]] = (record["prev"], record["hash"])
        if record["end_seq"] is not None:
            assert end_hash(record) == record["end_hash"]
            events[record["end_seq"]] = (record["end_prev"], record["end_hash"])
    for seq, (prev, _) in events.items():
        if seq - 1 in events:
            assert prev == events[seq - 1][1]
    assert events[1][0] == GENESIS


@pytest.fixture
async def http(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, kubeconfig="", in_container=False))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, app


async def test_export_holds_every_record_of_the_range_with_the_chain(http):
    client, app = http
    audit: AuditLog = app.state.audit
    await write(audit, 520)
    today = datetime.now(UTC).date()
    r = await client.get(
        "/api/audit/export", params={"start": str(today), "end": str(today), "format": "json"}
    )
    assert r.status_code == 200 and r.headers["content-type"] == "application/json"
    assert "attachment" in r.headers["content-disposition"]
    body = r.json()
    assert body["chain"]["intact"] and body["chain"]["range_intact"]
    assert "SHA-256" in body["how_to_check"]
    assert len(body["records"]) == 1 + 520 + 1  # chain started, the records, this export (begun)
    check_offline(body["records"][:-1])

    r = await client.get("/api/audit/export", params={"start": str(today), "end": str(today)})
    assert r.headers["content-type"].startswith("text/csv")
    lines = r.text.splitlines()
    assert lines[0].startswith("# OmniKrux audit trail") and "Chain intact" in lines[0]
    rows = list(
        csv.DictReader(io.StringIO("\n".join(line for line in lines if not line.startswith("#"))))
    )
    assert len(rows) == 1 + 520 + 2  # and the first export, finished
    assert rows[0]["hash"] and rows[0]["seq"] == "1"

    exports = [rec for rec in (await audit.list(action="audit_export")).records]
    assert [e.outcome for e in exports] == ["succeeded", "succeeded"]  # a sensitive read
    assert exports[1].message == "522 records exported."
    assert exports[0].details == {"start": str(today), "end": str(today), "format": "csv"}


async def test_export_says_where_the_chain_breaks(http):
    client, app = http
    ids = await write(app.state.audit, 3, name="=HYPERLINK(1)")
    async with app.state.engine.begin() as conn:
        await conn.execute(update(AuditRecord).where(AuditRecord.id == ids[1]).values(message="x"))
    today = datetime.now(UTC).date()
    r = await client.get("/api/audit/export", params={"start": str(today), "end": str(today)})
    assert f"Chain broken at record {ids[1]}" in r.text.splitlines()[0]
    assert ",'=HYPERLINK(1)," in r.text  # a spreadsheet shows it, never runs it
    old = today - timedelta(days=40)
    r = await client.get(
        "/api/audit/export", params={"start": str(old), "end": str(old), "format": "json"}
    )
    body = r.json()
    assert body["records"] == [] and not body["chain"]["intact"] and body["chain"]["range_intact"]
    r = await client.get("/api/audit/export", params={"start": str(today), "end": str(old)})
    assert r.status_code == 422


async def test_chain_route_reports_and_caches(http, monkeypatch):
    client, app = http
    ids = await write(app.state.audit, 2)
    body = (await client.get("/api/audit/chain")).json()
    assert body["intact"] is True and body["checked_at"]
    async with app.state.engine.begin() as conn:
        await conn.execute(delete(AuditRecord).where(AuditRecord.id == ids[0]))
    assert (await client.get("/api/audit/chain")).json()["intact"] is True  # the kept answer
    monkeypatch.setattr("omnikrux.audit.store.CHAIN_CACHE_SECONDS", 0)
    assert (await client.get("/api/audit/chain")).json()["intact"] is False


async def test_retention_is_a_hub_setting_and_is_audited(http):
    client, app = http
    r = await client.put("/api/audit/keep", json={"days": 90})
    assert r.status_code == 200
    assert (r.json()["keep_days"], r.json()["keep_source"]) == (90, "settings")
    assert (await client.put("/api/audit/keep", json={"days": 0})).json()["keep_days"] == 0
    for bad in (30, 89, -1, 40000):
        assert (await client.put("/api/audit/keep", json={"days": bad})).status_code == 422
    [first, second] = (await app.state.audit.list(action="audit_keep_change")).records[::-1]
    assert first.details == {"days": 90, "was": 400} and second.details == {"days": 0, "was": 90}


async def test_retention_from_the_environment_wins_but_not_under_the_floor(tmp_path):
    app = create_app(
        Settings(data_dir=tmp_path, kubeconfig="", in_container=False, audit_keep_days=30)
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            body = (await client.get("/api/audit/size")).json()
            # 30 days asked, the 90 day floor kept: records are not deleted sooner.
            assert (body["keep_days"], body["keep_source"]) == (90, "environment")
            assert (await client.put("/api/audit/keep", json={"days": 90})).status_code == 409


async def test_the_migration_keeps_every_record(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import inspect

    from omnikrux.db import HUB_CHAIN

    def migrate(conn, direction, rev):
        config = Config()
        config.set_main_option("script_location", str(HUB_CHAIN))
        config.attributes["connection"] = conn
        getattr(command, direction)(config, rev)

    def columns(conn):
        return {col["name"] for col in inspect(conn).get_columns("audit")}

    engine = make_engine(Settings(data_dir=tmp_path, kubeconfig="", in_container=False).db_url)
    async with engine.begin() as conn:
        await conn.run_sync(migrate, "upgrade", "h0005")
        await conn.execute(
            text(
                "INSERT INTO audit (started_at, actor, action, app, cluster_id, cluster_name,"
                " provider, kind, outcome) VALUES ('2026-11-07 10:00:00', 'local', 'scale',"
                " 'kubernetes', 'c', 'c', 'kind', 'pods', 'succeeded')"
            )
        )
        before = await conn.run_sync(columns)
    async with engine.begin() as conn:
        await conn.run_sync(migrate, "upgrade", "h0006")
        assert await conn.run_sync(columns) - before == {
            "seq",
            "prev",
            "hash",
            "end_seq",
            "end_prev",
            "end_hash",
        }
        assert (await conn.execute(text("SELECT seq FROM audit"))).one() == (None,)
    async with engine.begin() as conn:
        await conn.run_sync(migrate, "downgrade", "h0005")
        assert await conn.run_sync(columns) == before
        assert (await conn.execute(text("SELECT action FROM audit"))).scalar_one() == "scale"
    await engine.dispose()


async def test_records_written_during_a_check_never_read_as_a_break(tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession

    url = Settings(data_dir=tmp_path, kubeconfig="", in_container=False).db_url
    engines = [make_engine(url), make_engine(url)]
    await init_db(engines[0])
    checker, writer = (AuditLog(make_sessionmaker(e), registry=None) for e in engines)  # type: ignore[arg-type]
    await write(checker, 2)
    get, fired = AsyncSession.get, []

    async def get_then_write(self, *args, **kwargs):
        found = await get(self, *args, **kwargs)
        if not fired:  # right after the check reads the head, another process writes
            fired.append(True)
            await write(writer, 1)
        return found

    monkeypatch.setattr(AsyncSession, "get", get_then_write)
    assert (await checker.check()).intact
    monkeypatch.undo()
    assert (await checker.check()).intact
    for engine in engines:
        await engine.dispose()


async def test_a_prune_cut_short_never_reads_as_a_break(chain, monkeypatch):
    audit, _ = chain
    monkeypatch.setattr(
        "omnikrux.audit.store._now", lambda: datetime.now(UTC) - timedelta(days=200)
    )
    await write(audit, 4)
    monkeypatch.undo()
    await write(audit, 1)
    from sqlalchemy.ext.asyncio import AsyncSession

    commit, commits = AsyncSession.commit, []

    async def commit_once(self):
        commits.append(True)
        if len(commits) > 2:  # the checkpoint, then one batch of deletes: then the hub stops
            raise RuntimeError("stopped")
        await commit(self)

    monkeypatch.setattr(AsyncSession, "commit", commit_once)
    with pytest.raises(RuntimeError):
        await audit.prune(datetime.now(UTC) - timedelta(days=90), batch=1)
    monkeypatch.undo()
    assert (await audit.check()).intact
    assert await audit.prune(datetime.now(UTC) - timedelta(days=90)) > 0
    assert (await audit.check()).intact


async def test_a_prune_run_again_after_losing_the_cut_event_stays_intact(chain, monkeypatch):
    audit, _ = chain
    monkeypatch.setattr(
        "omnikrux.audit.store._now", lambda: datetime.now(UTC) - timedelta(days=200)
    )
    outer = await audit.begin_app(change("outer"))  # its end is the last old event
    inner = await audit.begin_app(change("inner"))
    await audit.finish(inner, "succeeded")
    await audit.finish(outer, "succeeded")
    monkeypatch.undo()
    await write(audit, 1)
    from sqlalchemy.ext.asyncio import AsyncSession

    commit, commits = AsyncSession.commit, []

    async def stop_after_outer(self):
        commits.append(True)
        if len(commits) > 3:  # chain start, checkpoint, then the outer record (lowest id)
            raise RuntimeError("stopped")
        await commit(self)

    monkeypatch.setattr(AsyncSession, "commit", stop_after_outer)
    with pytest.raises(RuntimeError):
        await audit.prune(datetime.now(UTC) - timedelta(days=90), batch=1)
    monkeypatch.undo()
    await audit.prune(datetime.now(UTC) - timedelta(days=90))
    assert (await audit.check()).intact


async def test_a_record_open_in_the_chain_cannot_be_finished_by_hand(chain):
    audit, engine = chain
    open_id = await audit.begin_app(change())
    await sql(engine, update(AuditRecord).where(AuditRecord.id == open_id).values(message="Done."))
    assert (await audit.check()).broken_id == open_id


async def test_removing_the_head_row_breaks_the_check(chain):
    audit, engine = chain
    await write(audit, 2)
    await sql(engine, text("DELETE FROM audit_chain_head"))
    assert not (await audit.check()).intact


async def test_a_range_ending_with_a_removed_record_is_not_intact(chain, monkeypatch):
    audit, engine = chain
    day = datetime(2026, 12, 1, 12, tzinfo=UTC)
    for offset in (0, 0, 1):  # two records on 1 Dec, one on 2 Dec
        monkeypatch.setattr("omnikrux.audit.store._now", lambda o=offset: day + timedelta(days=o))
        ids = await write(audit, 1)
    monkeypatch.undo()
    first_day = (day.replace(hour=0), day.replace(hour=0) + timedelta(days=1))
    status = await audit.check()
    assert await audit.range_intact(status, *first_day)
    last_of_first_day = ids[0] - 1
    await sql(engine, delete(AuditRecord).where(AuditRecord.id == last_of_first_day))
    status = await audit.check()
    assert status.broken_id == ids[0]  # the break shows on 2 Dec, at the record after the gap
    assert not await audit.range_intact(status, *first_day)
    before = (
        day - timedelta(days=5),
        day - timedelta(days=4),
    )  # empty, and every later event checks
    assert await audit.range_intact(status, *before)
