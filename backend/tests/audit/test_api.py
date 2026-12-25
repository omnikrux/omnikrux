"""GET /api/audit: the newest records first, filtered and paged."""

import logging

import httpx
import pytest

from omnikrux.audit.store import AppAuditEntry, AuditEntry
from omnikrux.config import Settings
from omnikrux.main import create_app
from omnikrux.serve import HIDE_CALLBACK


@pytest.fixture
async def http(tmp_path):
    app = create_app(Settings(data_dir=tmp_path, kubeconfig="", in_container=False))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, app.state.audit


def entry(**overrides) -> AuditEntry:
    values = {
        "actor": "local",
        "action": "scale",
        "cluster_id": "c1",
        "namespace": "demo",
        "kind": "deployments.apps",
        "name": "web",
    }
    return AuditEntry(**(values | overrides))


async def test_audit_route_lists_filters_and_pages(http):
    client, audit = http
    first = await audit.begin(entry(details={"summary": ["Scale from 1 to 2 replicas."]}))
    await audit.finish(first, "succeeded", "Scaled.")
    second = await audit.begin(entry(action="shell", kind="pods", name="web-1", cluster_id="c2"))
    third = await audit.begin(entry(action="shell", kind="pods", name="api-1"))

    r = await client.get("/api/audit")
    assert r.status_code == 200
    body = r.json()
    assert [rec["id"] for rec in body["records"]] == [third, second, first, 1]  # 1: chain started
    assert body["next_before"] is None
    oldest = body["records"][-2]
    assert set(oldest) == {
        "id",
        "app",
        "started_at",
        "finished_at",
        "actor",
        "action",
        "cluster_id",
        "cluster_name",
        "provider",
        "namespace",
        "kind",
        "name",
        "outcome",
        "message",
        "diff",
        "details",
        "chained",
    }
    assert oldest["outcome"] == "succeeded" and oldest["cluster_name"] == "c1"
    assert oldest["details"] == {"summary": ["Scale from 1 to 2 replicas."]}
    assert oldest["started_at"].endswith(("Z", "+00:00"))  # ISO, in UTC
    assert oldest["chained"] is True

    r = await client.get("/api/audit", params={"cluster": "c1", "action": "shell"})
    assert [rec["id"] for rec in r.json()["records"]] == [third]
    r = await client.get("/api/audit", params={"q": "web"})
    assert [rec["id"] for rec in r.json()["records"]] == [second, first]
    r = await client.get("/api/audit", params={"limit": 2})
    assert [rec["id"] for rec in r.json()["records"]] == [third, second]
    assert r.json()["next_before"] == second
    r = await client.get("/api/audit", params={"limit": 2, "before": second})
    assert [rec["id"] for rec in r.json()["records"]] == [first, 1]


@pytest.mark.parametrize("limit", [0, 501])
async def test_audit_route_limit_bounds(http, limit):
    client, _ = http
    r = await client.get("/api/audit", params={"limit": limit})
    assert r.status_code == 422


async def test_failed_audit_outcome_filters_before_pagination(http):
    client, audit = http

    async def add(outcome, **fields):
        record_id = await audit.begin(entry(**fields))
        await audit.finish(record_id, outcome)
        return record_id

    oldest = await add("failed", name="needle-oldest")
    await audit.begin(entry(name="needle-started"))
    middle = await add("failed", cluster_id="c2", name="needle-other-cluster")
    await add("unknown", name="needle-unknown")
    newest = await add("failed", name="needle-newest")
    await add("failed", action="restart", name="needle-other-action")
    await add("failed", name="other-name")
    succeeded = await add("succeeded", name="needle")
    ended = await add("ended", name="needle")

    async def page(params, expected, cursor):
        response = await client.get("/api/audit", params=params)
        assert response.status_code == 200
        body = response.json()
        assert [record["id"] for record in body["records"]] == expected
        assert body["next_before"] == cursor

    await page({"limit": 2}, [ended, succeeded], succeeded)
    failed = {"outcome": "failed", "q": "needle", "action": "scale", "limit": 2}
    await page(failed, [newest, middle], middle)
    await page(failed | {"before": middle}, [oldest], None)
    await page(failed | {"cluster": "c1"}, [newest, oldest], None)
    for unsupported in ("succeeded", "Failed", ""):
        response = await client.get("/api/audit", params={"outcome": unsupported})
        assert response.status_code == 422


async def test_audit_api_reports_app(http):
    client, audit = http
    await audit.begin(entry())
    await audit.begin_app(AppAuditEntry("local", "monitoring", "source_add", "source", "Prom"))
    rows = (await client.get("/api/audit")).json()["records"]
    assert [(r["app"], r["cluster_id"]) for r in rows] == [
        ("monitoring", ""),
        ("kubernetes", "c1"),
        ("hub", ""),  # chain started
    ]


async def test_audit_size_says_how_much_is_kept_and_for_how_long(http):
    client, audit = http
    record = await audit.begin(entry())
    await audit.finish(record, "succeeded", "Scaled.")
    r = await client.get("/api/audit/size")
    assert r.status_code == 200
    body = r.json()
    assert body["records"] == 2 and body["bytes"] > 0
    assert (body["keep_days"], body["keep_source"]) == (400, "default")


async def test_audit_clusters_lists_clusters_known_only_by_records(http):
    client, audit = http
    await audit.begin(entry(cluster_id="gone"))
    await audit.begin(entry(cluster_id="gone"))
    await audit.begin_app(AppAuditEntry("local", "monitoring", "scale", "x", None))
    r = await client.get("/api/audit/clusters")
    assert r.status_code == 200
    assert [c["id"] for c in r.json()] == sorted(c["id"] for c in r.json())
    assert {c["id"] for c in r.json()} == {"gone"}  # app records without a cluster are left out


async def test_size_is_cached(http, monkeypatch):
    client, audit = http
    await audit.begin(entry())
    assert (await client.get("/api/audit/size")).json()["records"] == 2
    await audit.begin(entry())
    assert (await client.get("/api/audit/size")).json()["records"] == 2  # still the kept answer
    monkeypatch.setattr("omnikrux.audit.store.SIZE_CACHE_SECONDS", 0)
    assert (await client.get("/api/audit/size")).json()["records"] == 3


async def test_audit_route_takes_who_and_a_time_window(http):
    client, audit = http
    mine = await audit.begin(entry(actor="ann (password)"))
    await audit.begin(entry(actor="bo"))
    assert "ann (password)" in (await client.get("/api/audit/actors")).json()

    async def ids(**params) -> list[int]:
        r = await client.get("/api/audit", params=params)
        assert r.status_code == 200, r.text
        return [rec["id"] for rec in r.json()["records"]]

    assert await ids(who="ann (password)") == [mine]
    # An offset is read as the same moment, not as a wall clock time.
    assert await ids(who="ann (password)", since="2000-01-01T00:00:00+02:00") == [mine]
    assert await ids(until="2000-01-01T00:00:00Z") == []
    naive = await client.get("/api/audit", params={"since": "2000-01-01T00:00:00"})
    assert naive.status_code == 422


def test_the_access_log_does_not_keep_who_was_looked_up():
    path = "/api/audit?who=ann%40example.com"
    args = ("1.2.3.4:5", "GET", path, "1.1", 200)
    record = logging.LogRecord("uvicorn.access", 20, "x", 1, "%s %s %s %s %s", args, None)
    HIDE_CALLBACK.filter(record)
    assert record.args[2] == "/api/audit"


async def test_changes_filter_keeps_only_changes_made_through_omnikrux(http):
    client, audit = http
    changed = await audit.begin(entry(action="scale"))
    await audit.begin(entry(action="shell"))  # a shell is not a change
    await audit.begin(entry(action="sign_in"))
    r = await client.get("/api/audit", params={"changes": "true"})
    assert [rec["id"] for rec in r.json()["records"]] == [changed]
    assert len((await client.get("/api/audit")).json()["records"]) > 1
