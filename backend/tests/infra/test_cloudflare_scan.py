"""The Cloudflare scan end to end: the real reader, the served app, the lent token and the fake
API."""

import json
from contextlib import asynccontextmanager

from omnikrux.infra import rules
from tests.fakecloud import CF_TOKEN
from tests.infra.cloudflare_estate import CERT, UNIVERSAL, ZONE, estate, lend


@asynccontextmanager
async def cloudflare_app(tmp_path, cloud):
    from tests.infra.conftest import served

    endpoints = json.dumps({"cloudflare_api": f"{cloud.url}/cloudflare/client/v4"})
    async with served(tmp_path, None, cloud_endpoints=endpoints) as it:
        lend(it.hub)
        await it.synced(seconds=20)
        yield it


async def get(it, path):
    answer = await it.client.get(f"/api/infra/{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def resource(it, native_id):
    return await get(it, f"resources/{rules.resource_id('c1', native_id)}")


async def test_the_account_is_read_typed_owned_and_judged(tmp_path, fake_cloud):
    estate(fake_cloud)
    fake_cloud.cloudflare.page_size = 1  # every list is paged
    async with cloudflare_app(tmp_path, fake_cloud) as it:
        inventory = await get(it, "inventory")
        zones = {r["name"]: r for r in (await get(it, "inventory/cf:zone"))["rows"]}
        assert set(zones) == {"shop.example", "blog.example"}
        assert zones["shop.example"]["cells"]["dnssec"] == "disabled"
        # the zone's own name servers are Cloudflare's, so only the three others are listed
        records = [r["name"] for r in (await get(it, "inventory/cf:record"))["rows"]]
        assert sorted(records) == [
            "A www.shop.example", "CNAME www.blog.example", "MX shop.example",
            "TXT shop.example",
        ]  # fmt: skip
        buckets = {r["name"]: r for r in (await get(it, "inventory/r2:bucket"))["rows"]}
        assert buckets["assets"]["cells"]["public"] == "Yes"
        assert buckets["private-logs"]["cells"]["public"] == "No"
        assert (
            buckets["assets"]["cells"]["region"] == "weur"
        )  # the Location column reads the region
        universal = await resource(it, f"zones/{ZONE}/certificate_packs/{UNIVERSAL}")
        assert universal["resource"]["ownership"]["status"] == "cloud_made"
        advanced = await resource(it, f"zones/{ZONE}/certificate_packs/{CERT}")
        assert advanced["resource"]["ownership"]["status"] == "codable"
        # "Edit as a plan" is offered for what Write the code can write
        record = await resource(it, f"zones/{ZONE}/records/r1")
        assert record["resource"]["writable"] and record["resource"]["state_id"] is None
        assert not universal["resource"]["writable"]
        shown = json.dumps([inventory, zones, buckets, universal, advanced])
    assert CF_TOKEN not in shown


async def test_buckets_of_every_jurisdiction_are_read_and_a_refused_one_keeps_its_rows(
    tmp_path, fake_cloud
):
    estate(fake_cloud)
    async with cloudflare_app(tmp_path, fake_cloud) as it:
        rows = {r["name"]: r for r in (await get(it, "inventory/r2:bucket"))["rows"]}
        assert {n: r["cells"]["jurisdiction"] for n, r in rows.items()} == {
            "assets": "default",
            "private-logs": "default",
            "eu-data": "eu",
            "gov-data": "fedramp",
        }
        fake_cloud.cloudflare.refused = {"eu"}
        fake_cloud.cloudflare.buckets.pop()  # private-logs is gone, so its row goes
        await it.synced(seconds=20)
        names = {r["name"] for r in (await get(it, "inventory/r2:bucket"))["rows"]}
        coverage = json.dumps(await get(it, "coverage"))
    assert names == {"assets", "eu-data", "gov-data"}
    assert "Workers R2 Storage: Read for the eu jurisdiction" in coverage


async def test_a_jurisdiction_the_account_lacks_is_not_a_missing_permission(tmp_path, fake_cloud):
    estate(fake_cloud)
    fake_cloud.cloudflare.absent = {"fedramp"}
    async with cloudflare_app(tmp_path, fake_cloud) as it:
        names = {r["name"] for r in (await get(it, "inventory/r2:bucket"))["rows"]}
        coverage = json.dumps(await get(it, "coverage"))
    assert names == {"assets", "private-logs", "eu-data"}
    assert "Workers R2 Storage" not in coverage


async def test_a_missing_permission_is_named_and_dnssec_stays_unknown(tmp_path, fake_cloud):
    estate(fake_cloud)
    fake_cloud.cloudflare.forbidden = {"/dnssec", "/r2/"}
    async with cloudflare_app(tmp_path, fake_cloud) as it:
        coverage = json.dumps(await get(it, "coverage"))
        zones = {r["name"]: r for r in (await get(it, "inventory/cf:zone"))["rows"]}
        findings = (await get(it, "grade/findings"))["items"]
    assert "Workers R2 Storage: Read" in coverage and CF_TOKEN not in coverage
    assert zones["shop.example"]["cells"]["dnssec"] == "not read"
    assert not [f for f in findings if f["rule"] == "dnssec-off"]


async def test_the_account_is_graded(tmp_path, fake_cloud):
    estate(fake_cloud)
    async with cloudflare_app(tmp_path, fake_cloud) as it:
        findings = (await get(it, "grade/findings"))["items"]
    got = {(f["rule"], f["resource_name"]) for f in findings}
    assert ("dnssec-off", "shop.example") in got
    assert ("dnssec-off", "blog.example") not in got
    assert ("public-storage", "assets") in got
    assert ("public-storage", "private-logs") not in got
    assert ("cert-expiring", "pay.shop.example") in got
    assert not [g for g in got if g[0].startswith("no-")]  # Cloudflare has no tags to ask for


async def test_the_audit_log_gives_the_successful_writes_the_drift_watcher_reads(
    tmp_path, fake_cloud
):
    from datetime import UTC, datetime, timedelta

    from omnikrux.infra.providers import cloudflare_debug

    estate(fake_cloud)
    now = datetime(2026, 12, 1, tzinfo=UTC)
    when = (now - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def event(kind, result, rid="R1"):
        return {"when": when, "action": {"type": kind, "result": result},
                "resource": {"id": rid}, "zone": {"id": ZONE}}  # fmt: skip

    fake_cloud.cloudflare.audit = [event("update", True), event("view", True, "R2"),
                                   event("delete", False, "R3"), event("create", "success", "R4")]  # fmt: skip
    fake_cloud.cloudflare.page_size = 3
    async with cloudflare_app(tmp_path, fake_cloud) as it:
        account = (await it.app.state.hub_cloud.accounts())[0]
        ctx = it.app.state.syncer.ctx(account)
        got, cut = await cloudflare_debug.writes(ctx, ["c1"], now - timedelta(hours=1), now)
    assert not cut and [n[0] for _, n in got] == ["R1", "R4"]
    assert f"zones/{ZONE}/records/R1" in got[0][1] and ZONE in got[0][1]


def test_days_left_counts_whole_utc_days_like_the_screens():
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from omnikrux.infra.inventory import _cell

    row = SimpleNamespace(facts={"expires": "2026-12-22T09:00:00+00:00"})
    # 9 days and 22 hours away is 10 on the calendar, the number the web app shows
    assert _cell("days_left", row, None, datetime(2026, 12, 12, 11, 0, tzinfo=UTC)) == 10
    assert _cell("days_left", row, None, datetime(2026, 12, 22, 23, 0, tzinfo=UTC)) == 0
