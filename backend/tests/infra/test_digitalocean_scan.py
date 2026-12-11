"""The DigitalOcean scan end to end: the real reader, the served app, the lent token and the
fake API."""

import json
from contextlib import asynccontextmanager

from omnikrux.infra import rules
from omnikrux.infra.providers.digitalocean import tags_of
from tests.fakecloud import DO_TOKEN
from tests.infra.digitalocean_estate import DB, FW, LB, SECRET, estate, lend


@asynccontextmanager
async def digitalocean_app(tmp_path, cloud):
    from tests.infra.conftest import served

    endpoints = json.dumps({"digitalocean_api": f"{cloud.url}/digitalocean/v2"})
    async with served(tmp_path, None, cloud_endpoints=endpoints) as it:
        lend(it.hub)
        await it.synced(seconds=20)
        yield it


async def get(it, path):
    answer = await it.client.get(f"/api/infra/{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def resource(it, native_id):
    return await get(it, f"resources/{rules.resource_id('d1', native_id)}")


async def test_the_team_is_read_typed_owned_and_judged(tmp_path, fake_cloud):
    estate(fake_cloud)
    fake_cloud.digitalocean.page_size = 1  # every list is paged
    async with digitalocean_app(tmp_path, fake_cloud) as it:
        inventory = await get(it, "inventory")
        volumes = {r["name"]: r for r in (await get(it, "inventory/do:volume"))["rows"]}
        assert volumes["leftover"]["state"] == "unattached"
        assert volumes["web-data"]["cells"]["attached_to"] == "web-1"
        droplets = {r["name"]: r for r in (await get(it, "inventory/do:droplet"))["rows"]}
        assert droplets["web-1"]["cells"]["security_groups"] == "web-fw"
        records = (await get(it, "inventory/do:record"))["rows"]
        assert [r["name"] for r in records] == ["A www"]

        ownership = {
            "snapshots/91": "cloud_made",
            "droplets/12": "elsewhere",
            "droplets/13": "cloud_made",
            "droplets/11": "codable",
        }
        for native_id, status in ownership.items():
            got = (await resource(it, native_id))["resource"]["ownership"]
            assert got["status"] == status, native_id

        looks = {n["code"]: n for n in (await get(it, "overview"))["needs_look"]}
        assert looks["open_admin_ports"]["worst"] == "web-fw"
        firewall = await resource(it, f"firewalls/{FW}")
        assert "Allow TCP 22 from 0.0.0.0/0" in json.dumps(firewall)
        database = await resource(it, f"databases/{DB}")
        balancer = await resource(it, f"load_balancers/{LB}")
        shown = json.dumps([inventory, droplets, firewall, database, balancer])
    assert DO_TOKEN not in shown and SECRET not in shown


async def test_without_a_spaces_key_the_buckets_are_not_read(tmp_path, fake_cloud):
    estate(fake_cloud)
    async with digitalocean_app(tmp_path, fake_cloud) as it:
        coverage = json.dumps(await get(it, "coverage"))
    assert "Spaces access key" in coverage


async def test_a_missing_scope_is_named(tmp_path, fake_cloud):
    estate(fake_cloud)
    fake_cloud.digitalocean.forbidden = {"databases"}
    async with digitalocean_app(tmp_path, fake_cloud) as it:
        shown = json.dumps(await get(it, "overview"))
    assert "database:read" in shown and DO_TOKEN not in shown


async def test_the_team_is_graded(tmp_path, fake_cloud):
    estate(fake_cloud)
    async with digitalocean_app(tmp_path, fake_cloud) as it:
        findings = (await get(it, "grade/findings"))["items"]
    got = {(f["rule"], f["resource_name"]) for f in findings}
    assert ("open-admin-ports", "web-fw") in got
    assert ("unattached-disk", "leftover") in got
    assert ("cert-expiring", "shop-cert") in got
    assert ("no-env-tag", "leftover") in got


def test_tags_that_share_a_word_are_all_kept():
    tags = tags_of({"tags": ["role:web", "role:api", "blue"]})
    assert tags == {"role": "web", "role:api": "", "blue": ""}
