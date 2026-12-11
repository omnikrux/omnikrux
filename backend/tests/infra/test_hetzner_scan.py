"""The Hetzner scan end to end: the real reader, the served app, the lent token and the fake
Cloud API."""

import json
from contextlib import asynccontextmanager

from omnikrux.infra import rules
from tests.fakecloud import HETZNER_TOKEN
from tests.infra.hetzner_estate import estate, lend


@asynccontextmanager
async def hetzner_app(tmp_path, cloud):
    from tests.infra.conftest import served

    endpoints = json.dumps({"hetzner_api": f"{cloud.url}/hetzner/v1"})
    async with served(tmp_path, None, cloud_endpoints=endpoints) as it:
        lend(it.hub)
        await it.synced(seconds=20)
        yield it


async def get(it, path):
    answer = await it.client.get(f"/api/infra/{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def resource(it, native_id):
    return await get(it, f"resources/{rules.resource_id('h1', native_id)}")


async def test_the_project_is_read_typed_owned_and_judged(tmp_path, fake_cloud):
    estate(fake_cloud)
    fake_cloud.hetzner.page_size = 1  # every list is paged
    async with hetzner_app(tmp_path, fake_cloud) as it:
        inventory = await get(it, "inventory")
        # 2 servers, 2 volumes, network + subnet, firewall, balancer + service + target,
        # certificate, ssh key, primary ip, snapshot
        assert inventory["totals"]["resources"] == 14
        volumes = {r["name"]: r for r in (await get(it, "inventory/hcloud:volume"))["rows"]}
        assert volumes["leftover"]["state"] == "unattached"
        assert volumes["web-data"]["cells"]["attached_to"] == "web-1"
        servers = {r["name"]: r for r in (await get(it, "inventory/hcloud:server"))["rows"]}
        assert servers["web-1"]["cells"]["security_groups"] == "web-fw"
        assert servers["old-ci"]["cells"]["zone"] == "nbg1"

        ownership = {
            "primary_ips/81": "cloud_made",
            "images/91": "cloud_made",
            "servers/12": "elsewhere",
            "networks/31/subnets/10.0.1.0/24": "codable",
            "load_balancers/51/targets/server/11": "codable",
        }
        for native_id, status in ownership.items():
            got = (await resource(it, native_id))["resource"]["ownership"]
            assert got["status"] == status, native_id

        looks = {n["code"]: n for n in (await get(it, "overview"))["needs_look"]}
        assert looks["open_admin_ports"]["worst"] == "web-fw"
        assert "waste" in looks
        detail = await resource(it, "firewalls/41")
        assert "Allow TCP 22 from 0.0.0.0/0" in json.dumps(detail)
    assert HETZNER_TOKEN not in json.dumps([inventory, volumes, servers, detail])


async def test_a_refused_token_says_what_it_needs(tmp_path, fake_cloud):
    estate(fake_cloud)
    fake_cloud.hetzner.tokens = set()
    async with hetzner_app(tmp_path, fake_cloud) as it:
        accounts = await get(it, "overview")
        shown = json.dumps(accounts)
        assert "expired_login" in shown and "Replace the API token" in shown
        assert HETZNER_TOKEN not in shown


async def test_the_project_is_graded(tmp_path, fake_cloud):
    estate(fake_cloud)
    wide = fake_cloud.hetzner.lists["firewalls"][0]["rules"]
    wide.append({"direction": "in", "protocol": "udp", "port": "any", "source_ips": ["::/0"]})
    async with hetzner_app(tmp_path, fake_cloud) as it:
        findings = (await get(it, "grade/findings"))["items"]
    got = {(f["rule"], f["resource_name"]) for f in findings}
    assert ("open-admin-ports", "web-fw") in got
    assert ("all-ports-open", "web-fw") in got
    assert ("unattached-disk", "leftover") in got
    assert ("cert-expiring", "shop-cert") in got
    assert ("no-env-tag", "leftover") in got
    assert not {r for r, name in got if name == "10.0.1.0/24"}
