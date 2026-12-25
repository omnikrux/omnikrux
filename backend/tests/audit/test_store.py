"""The audit log on a real SQLite file: begin, finish, list, and rows a stopped console left."""

import logging
from typing import get_args

import pytest
from sqlalchemy import text

from omnikrux.audit.store import (
    INTERRUPTED,
    Action,
    AppAuditEntry,
    AuditEntry,
    AuditLog,
    AuditUnavailable,
    no_audit_message,
)
from omnikrux.clusters.registry import SOURCE_UPLOAD, ClusterRegistry
from omnikrux.config import Settings
from omnikrux.db import init_db, make_engine, make_sessionmaker
from omnikrux.hub.main import create_app
from omnikrux.security.secrets import SecretBox
from tests.clusters.test_kubeconfig import kc
from tests.hub.split import HUB_KEYS


@pytest.fixture
async def setup(tmp_path):
    """(audit log, the prod-east cluster's info, engine)"""
    settings = Settings(data_dir=tmp_path, kubeconfig="", in_container=False)
    engine = make_engine(settings.db_url)
    await init_db(engine)
    sessionmaker = make_sessionmaker(engine)
    registry = ClusterRegistry(sessionmaker, SecretBox.from_settings(settings))
    [info] = await registry.upsert_from_kubeconfig(
        kc([("prod-east", "https://prod.example:6443", None)]),
        rewrite_loopback=False,
        source=SOURCE_UPLOAD,
    )
    yield AuditLog(sessionmaker, registry), info, engine
    await engine.dispose()


def written_at(monkeypatch, moment):
    """Records written from now on start (and end) at `moment`, as if written back then."""
    monkeypatch.setattr("omnikrux.audit.store._now", lambda: moment)


async def mine(audit: AuditLog, **kwargs) -> list:
    """The records a test wrote: all but the "chain started" one."""
    return [r for r in (await audit.list(**kwargs)).records if r.action != "audit_chain_start"]


@pytest.fixture
def audit_log(setup):
    return setup[0]


def entry(cluster_id: str, **overrides) -> AuditEntry:
    values = {
        "actor": "local",
        "action": "scale",
        "cluster_id": cluster_id,
        "namespace": "demo",
        "kind": "deployments.apps",
        "name": "web",
    }
    return AuditEntry(**(values | overrides))


async def test_list_filters_outcome_before_the_limit(setup):
    audit, info, _ = setup
    oldest = await audit.begin(entry(info.id))
    await audit.finish(oldest, "failed")
    await audit.begin(entry(info.id))
    newest = await audit.begin(entry(info.id))
    await audit.finish(newest, "failed")
    await audit.begin(entry(info.id))

    page = await audit.list(outcome="failed", limit=1)
    assert [record.id for record in page.records] == [newest]
    assert page.next_before == newest
    older = await audit.list(outcome="failed", limit=1, before=page.next_before)
    assert [record.id for record in older.records] == [oldest]
    assert older.next_before is None


async def test_audit_entry_overrides_snapshot(setup):
    audit, info, _ = setup
    await audit.begin(entry(info.id, cluster_name="Override", provider="aks"))
    await audit.begin(entry("", action="cloud_account_add", kind="cloud-account", provider="eks"))
    account, overridden = await mine(audit)
    assert (account.cluster_id, account.cluster_name, account.provider) == ("", "", "eks")
    assert (overridden.cluster_id, overridden.cluster_name, overridden.provider) == (
        info.id,
        "Override",
        "aks",
    )


async def test_audit_begin_finish_and_list_newest_first(setup, caplog):
    audit, info, _ = setup
    first = await audit.begin(
        entry(info.id, details={"summary": ["Scale from 2 to 3 replicas."]}, diff="-a\n+b\n")
    )
    second = await audit.begin(entry("gone-cluster", action="delete", name="api"))
    await audit.finish(first, "succeeded", "Scaled.")

    records = await mine(audit)

    assert [r.id for r in records] == [second, first]
    newer, older = records
    assert (older.cluster_name, older.provider) == ("prod-east", "onprem")  # snapshotted
    assert (older.actor, older.action, older.namespace, older.kind, older.name) == (
        "local",
        "scale",
        "demo",
        "deployments.apps",
        "web",
    )
    assert (older.outcome, older.message) == ("succeeded", "Scaled.")
    assert older.details == {"summary": ["Scale from 2 to 3 replicas."]}
    assert older.diff == "-a\n+b\n"
    assert older.started_at.tzinfo is not None and older.finished_at >= older.started_at
    # A cluster the registry doesn't know is named by its id.
    assert (newer.cluster_id, newer.cluster_name, newer.provider) == (
        "gone-cluster",
        "gone-cluster",
        "unknown",
    )
    assert (newer.outcome, newer.finished_at, newer.details, newer.diff) == (
        "started",
        None,
        None,
        None,
    )

    # A finished record stays as it finished; an unknown id is only a warning.
    with caplog.at_level(logging.WARNING, logger="omnikrux.audit.store"):
        await audit.finish(first, "failed", "again")
        await audit.finish(99_999, "succeeded")
    assert (await mine(audit))[1].outcome == "succeeded"
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 2


async def test_audit_list_filters_and_paging(setup):
    audit, info, _ = setup
    ids = [
        await audit.begin(entry(info.id, name="web")),
        await audit.begin(entry(info.id, action="shell", kind="pods", name="web-1")),
        await audit.begin(entry("other", action="shell", kind="pods", name="api-1")),
        await audit.begin(entry("other", action="cordon", namespace=None, kind="nodes", name="n1")),
        await audit.begin(
            entry(info.id, action="node_shell", kind="pods", name="p", details={"node": "w-9"})
        ),
    ]
    await audit.finish(ids[0], "failed", "Deployment web changed since you reviewed it.")

    async def listed(**kwargs) -> list[int]:
        return [r.id for r in (await audit.list(**kwargs)).records]

    assert await listed(cluster_id="other") == [ids[3], ids[2]]
    assert await listed(action="shell") == [ids[2], ids[1]]
    assert await listed(text="WEB") == [ids[1], ids[0]]  # name, any case
    assert await listed(text="changed since") == [ids[0]]  # message
    assert await listed(text="prod-east", action="shell") == [ids[1]]  # cluster name
    assert await listed(text="w-9") == [ids[4]]  # details
    assert await listed(text="%") == []  # a literal, not a wildcard
    assert (await audit.list(cluster_id="other")).records[0].namespace is None

    page = await audit.list(limit=2)
    assert [r.id for r in page.records] == [ids[4], ids[3]] and page.next_before == ids[3]
    page = await audit.list(limit=2, before=page.next_before)
    assert [r.id for r in page.records] == [ids[2], ids[1]] and page.next_before == ids[1]
    page = await audit.list(limit=2, before=page.next_before)
    assert [r.id for r in page.records] == [ids[0], 1] and page.next_before is None

    accented = await audit.begin(entry(info.id, action="node_shell", details={"node": "wörker"}))
    assert await listed(text="wörker") == [accented]  # non-ASCII details are searchable

    last = await audit.begin(entry(info.id, actor="Zed"))
    at = (await audit.list(limit=1)).records[0].started_at
    assert await listed(actor="Zed", action="scale") == [last]
    assert await listed(since=at) == [last]  # the lower end is inside, the upper is not
    assert last not in await listed(until=at)
    assert await listed(since=at, until=at) == []
    assert await audit.actors() == sorted(
        {r.actor for r in (await audit.list()).records if r.actor}, key=str.lower
    )
    assert "Zed" in await audit.actors()
    stranger = await audit.begin(entry(info.id, actor="typed-name", action="sign_in"))
    await audit.finish(stranger, "failed", "Wrong password.")
    assert "typed-name" not in await audit.actors()


async def test_started_records_marked_unknown_on_startup(tmp_path):
    settings = Settings(data_dir=tmp_path, kubeconfig="", in_container=False, **HUB_KEYS)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        audit = app.state.audit
        running = await audit.begin(entry("c1", action="shell", kind="pods"))
        done = await audit.begin(entry("c1"))
        await audit.finish(done, "succeeded", "Scaled.")
        assert await audit.mark_interrupted() == 1
        await audit.begin(entry("c1", action="drain", namespace=None, kind="nodes"))

    app = create_app(settings)  # the console starts again
    async with app.router.lifespan_context(app):
        records = {r.id: r for r in (await app.state.audit.list()).records}

    assert (records[running].outcome, records[running].message) == ("unknown", INTERRUPTED)
    assert INTERRUPTED == "The console stopped before this finished."
    assert records[done].outcome == "succeeded"
    assert [r.outcome for r in records.values()].count("unknown") == 2


async def test_begin_raises_audit_unavailable_with_reason(setup, caplog):
    audit, info, engine = setup
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE audit"))

    with pytest.raises(AuditUnavailable) as raised:
        await audit.begin(entry(info.id))
    assert raised.value.reason == "no such table: audit"
    assert no_audit_message(raised.value) == (
        "Nothing was changed: the audit log can't be written (no such table: audit)."
    )

    with caplog.at_level(logging.WARNING, logger="omnikrux.audit.store"):
        await audit.finish(1, "succeeded")  # never raises
    assert "Could not finish audit record 1" in caplog.text


async def test_finish_reports_whether_it_finished(setup):
    audit, info, engine = setup
    record = await audit.begin(entry(info.id))
    assert await audit.finish(record, "succeeded", "Scaled.") is True
    assert await audit.finish(record, "failed", "again") is False  # not open any more

    other = await audit.begin(entry(info.id))
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE audit"))
    assert await audit.finish(other, "succeeded", "Scaled.") is False


async def test_monitoring_entry_has_no_cluster(audit_log):
    rid = await audit_log.begin_app(
        AppAuditEntry(
            "local",
            "monitoring",
            "source_add",
            "source",
            "Prometheus · prod-east",
            {"type": "prometheus"},
        )
    )
    await audit_log.finish(rid, "succeeded")
    [rec] = await mine(audit_log)
    assert (rec.app, rec.cluster_id, rec.cluster_name, rec.provider) == ("monitoring", "", "", "")
    assert rec.namespace is None
    assert (rec.action, rec.kind, rec.name, rec.outcome) == (
        "source_add",
        "source",
        "Prometheus · prod-east",
        "succeeded",
    )
    assert rec.details == {"type": "prometheus"}


async def test_dashboard_actions_are_recorded(audit_log):
    actions = ("dashboard_add", "dashboard_save", "dashboard_remove", "dashboard_restore")
    assert set(actions) <= set(get_args(Action))
    rid = await audit_log.begin_app(
        AppAuditEntry(
            "local", "monitoring", "dashboard_save", "dashboard", "API latency", {"version": 3}
        )
    )
    await audit_log.finish(rid, "succeeded")
    [rec] = (await audit_log.list(action="dashboard_save")).records
    assert (rec.app, rec.action, rec.kind, rec.name, rec.outcome) == (
        "monitoring",
        "dashboard_save",
        "dashboard",
        "API latency",
        "succeeded",
    )
    assert rec.details == {"version": 3}


async def test_alert_actions_are_recorded(audit_log):
    actions = {
        "create",
        "alert_rule_add",
        "alert_rule_change",
        "alert_rule_remove",
        "contact_point_add",
        "contact_point_change",
        "contact_point_remove",
        "contact_point_test",
        "silence_add",
        "silence_remove",
        "loki_rule_write",
        "loki_rule_remove",
    }
    assert actions <= set(get_args(Action))
    rid = await audit_log.begin_app(
        AppAuditEntry(
            "local",
            "monitoring",
            "alert_rule_add",
            "alert_rule",
            "API latency high",
            {"severity": "warning"},
        )
    )
    await audit_log.finish(rid, "succeeded")
    [rec] = (await audit_log.list(action="alert_rule_add")).records
    assert (rec.app, rec.action, rec.kind, rec.name, rec.outcome) == (
        "monitoring",
        "alert_rule_add",
        "alert_rule",
        "API latency high",
        "succeeded",
    )
    assert rec.details == {"severity": "warning"}


async def test_transfer_actions_are_recorded(audit_log):
    actions = {
        "dashboard_import",
        "dashboard_update",
        "monitoring_export",
        "grafana_add",
        "grafana_change",
        "grafana_remove",
    }
    assert actions <= set(get_args(Action))
    entries = [
        ("dashboard_import", "dashboard", "Node overview", {"from": "Grafana · kind"}),
        ("grafana_add", "grafana", "Grafana · kind", {"reach": "url", "auth": "bearer"}),
    ]
    for action, kind, name, details in entries:
        rid = await audit_log.begin_app(
            AppAuditEntry("local", "monitoring", action, kind, name, details)
        )
        await audit_log.finish(rid, "succeeded")
    for action, kind, name, details in entries:
        [rec] = (await audit_log.list(action=action)).records
        assert (rec.app, rec.action, rec.kind, rec.name, rec.outcome) == (
            "monitoring",
            action,
            kind,
            name,
            "succeeded",
        )
        assert rec.details == details


async def test_kubernetes_records_are_unchanged(setup):
    audit, info, _ = setup
    rid = await audit.begin(
        entry(info.id, details={"summary": ["Scale from 1 to 2 replicas."]}, diff="-1\n+2")
    )
    await audit.finish(rid, "succeeded", "Scaled.")
    [rec] = await mine(audit)
    assert rec.app == "kubernetes"
    assert rec.actor == "local"
    assert rec.action == "scale"
    assert rec.cluster_id == info.id
    assert (rec.cluster_name, rec.provider) == ("prod-east", "onprem")
    assert (rec.namespace, rec.kind, rec.name) == ("demo", "deployments.apps", "web")
    assert (rec.outcome, rec.message) == ("succeeded", "Scaled.")
    assert rec.diff == "-1\n+2"
    assert rec.details == {"summary": ["Scale from 1 to 2 replicas."]}
    assert rec.finished_at is not None


async def test_cluster_filter_leaves_out_monitoring_entries(setup):
    audit, info, _ = setup
    kube = await audit.begin(entry(info.id))
    mon = await audit.begin_app(
        AppAuditEntry("local", "monitoring", "group_add", "group", "Production")
    )
    assert [r.id for r in (await audit.list(cluster_id=info.id)).records] == [kube]
    assert [r.id for r in await mine(audit)] == [mon, kube]


async def test_begin_app_without_audit_raises(setup):
    audit, _, engine = setup
    async with engine.begin() as conn:
        await conn.execute(text("DROP TABLE audit"))
    with pytest.raises(AuditUnavailable):
        await audit.begin_app(AppAuditEntry("local", "monitoring", "source_add", "source", "x"))


async def test_migration_marks_existing_rows_as_kubernetes(tmp_path):
    from alembic import command
    from alembic.config import Config

    from omnikrux.db import MIGRATIONS_DIR

    def migrate(conn, rev):
        config = Config()
        config.set_main_option("script_location", str(MIGRATIONS_DIR))
        config.attributes["connection"] = conn
        command.upgrade(config, rev)

    engine = make_engine(Settings(data_dir=tmp_path, kubeconfig="", in_container=False).db_url)
    async with engine.begin() as conn:
        await conn.run_sync(migrate, "0005")
        await conn.execute(
            text(
                "INSERT INTO audit (started_at, actor, action, cluster_id, cluster_name,"
                " provider, namespace, kind, name, outcome) VALUES ('2026-11-07 10:00:00',"
                " 'local', 'cordon', 'f', 'kind-dev', 'kind', NULL, 'nodes', 'worker', 'started')"
            )
        )
        await conn.run_sync(migrate, "head")
        app = (await conn.execute(text("SELECT app FROM audit"))).scalar_one()
    await engine.dispose()
    assert app == "kubernetes"


async def test_prune_deletes_only_finished_records_older_than_the_limit(setup, monkeypatch):
    """CA-43: a limit deletes old finished records; `started` ones and newer ones stay."""
    from datetime import UTC, datetime, timedelta

    audit, info, _ = setup
    written_at(monkeypatch, datetime.now(UTC) - timedelta(days=400))
    old_done = await audit.begin(entry(info.id))  # after record 1, chain started
    await audit.finish(old_done, "succeeded", "Scaled.")
    old_open = await audit.begin(entry(info.id))
    monkeypatch.undo()
    new_done = await audit.begin(entry(info.id))
    await audit.finish(new_done, "failed", "No.")
    size = await audit.size()
    assert size["records"] == 4 and size["bytes"] > 0
    assert await audit.prune(datetime.now(UTC) - timedelta(days=365)) == 2
    records = (await audit.list()).records
    assert [r.id for r in records][1:] == [new_done, old_open]
    assert records[0].action == "audit_prune"  # the checkpoint
    assert (await audit.size())["records"] == 3
    assert (await audit.check()).intact


async def test_prune_deletes_in_small_batches(setup, monkeypatch):
    """Review of CA-43: a first prune of a big log never holds the write lock in one go."""
    from datetime import UTC, datetime, timedelta

    audit, info, _ = setup
    written_at(monkeypatch, datetime.now(UTC) - timedelta(days=400))
    for _ in range(3):
        await audit.finish(await audit.begin(entry(info.id)), "succeeded", "Scaled.")
    monkeypatch.undo()
    assert await audit.prune(datetime.now(UTC) - timedelta(days=365), batch=2) == 4
    assert (await audit.size())["records"] == 1  # the checkpoint
    assert (await audit.check()).intact


async def test_keep_audit_prunes_at_start_and_never_without_a_limit(setup, monkeypatch):
    import asyncio
    from datetime import UTC, datetime, timedelta

    from omnikrux.audit.store import keep_audit

    audit, info, _ = setup
    written_at(monkeypatch, datetime.now(UTC) - timedelta(days=40))
    await audit.finish(await audit.begin(entry(info.id)), "succeeded", "Scaled.")
    monkeypatch.undo()
    days = 0  # for ever: nothing goes

    async def keep() -> int:
        return days

    task = keep_audit(audit, keep)
    await asyncio.sleep(0.1)
    assert (await audit.size())["records"] == 2
    days = 30
    audit.prune_soon()  # a new retention prunes right away
    for _ in range(50):
        if (await audit.size())["records"] == 1:
            break
        await asyncio.sleep(0.05)
    task.cancel()
    assert [r.action for r in (await audit.list()).records] == ["audit_prune"]
