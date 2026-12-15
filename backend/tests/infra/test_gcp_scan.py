"""The Google Cloud scan end to end: the real reader, the served app and the fake cloud's Cloud
Asset search. Then the split proposes states by project and the home bar counts them."""

import asyncio
import json
from contextlib import asynccontextmanager

from omnikrux.infra import rules
from tests.infra.gcp_estate import (
    BOOT,
    DATA,
    DEV,
    GKE,
    HOST,
    LOCKED,
    NODE,
    OLD,
    POOL,
    PROD,
    SECRET,
    VPC,
    WEB,
    estate,
)  # fmt: skip


@asynccontextmanager
async def gcp_app(tmp_path, cloud):
    endpoints = json.dumps({"gcp_crm": cloud.url, "gcp_asset": cloud.url, "gcp_iam": cloud.url})
    async with served_gcp(tmp_path, endpoints) as it:
        await it.synced(seconds=20)
        yield it


@asynccontextmanager
async def served_gcp(tmp_path, endpoints):
    from tests.infra.conftest import served

    async with served(tmp_path, None, cloud_endpoints=endpoints) as it:
        it.hub.accounts = [{"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": PROD}]
        yield it


async def get(it, path):
    answer = await it.client.get(f"/api/infra/{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def one(it, native_id):
    return await get(it, f"resources/{rules.resource_id('gcp1', native_id)}")


async def owned(it, native_id):
    return (await one(it, native_id))["resource"]["ownership"]


async def test_every_project_is_read_typed_owned_and_kept_free_of_secrets(tmp_path, fake_cloud):
    estate(fake_cloud)
    async with gcp_app(tmp_path, fake_cloud) as it:
        inventory = await get(it, "inventory")
        types = {t["type"]: t for c in inventory["categories"] for t in c["types"]}
        assert len(types) >= 25
        total = sum(len(v) for v in fake_cloud.gcp.assets.values())
        assert inventory["totals"]["resources"] == total
        named = {c["name"]: [t["type"] for t in c["types"]] for c in inventory["categories"]}
        assert named["Other"] == ["example.googleapis.com/Thing"]

        boot, data = await owned(it, BOOT), await owned(it, DATA)
        assert boot["status"] == "cloud_made" and boot["parent_id"] == rules.resource_id(
            "gcp1", WEB
        )
        assert data["status"] == "codable" and data["parent_id"] == rules.resource_id("gcp1", WEB)
        node = await owned(it, NODE)
        assert node["status"] == "cloud_made" and node["parent_id"] == rules.resource_id(
            "gcp1", GKE
        )
        assert (await owned(it, POOL))["parent_id"] == rules.resource_id("gcp1", GKE)
        topic = await owned(it, f"//pubsub.googleapis.com/projects/{PROD}/topics/orders")
        assert topic["status"] == "elsewhere" and "Config Connector" in topic["reason"]
        dm = await owned(it, "//storage.googleapis.com/shop-dm")
        assert dm["status"] == "elsewhere" and "landing" in dm["reason"]
        robot = f"//iam.googleapis.com/projects/{PROD}/serviceAccounts/1234567890-compute@developer.gserviceaccount.com"
        assert (await owned(it, robot))["status"] == "cloud_made"

        disks = await get(it, "inventory/compute.googleapis.com/Disk")
        assert disks["columns"][-1] == {"key": "project", "label": "Project"}
        old = next(r for r in disks["rows"] if r["native_id"] == OLD)
        assert "unattached_disks" in [look["code"] for look in old["looks"]]
        vms = await get(it, "inventory/compute.googleapis.com/Instance")
        web = next(r for r in vms["rows"] if r["native_id"] == WEB)
        assert (
            web["cells"]["public_ip"] == "34.1.2.3" and web["cells"]["instance_type"] == "e2-medium"
        )
        assert web["cells"]["zone"] == "us-central1-a" and web["region"] == "us-central1"
        generic = await get(it, "inventory/example.googleapis.com/Thing")
        assert generic["rows"][0]["cells"]["project"] == PROD
        looks = {n["code"]: n for n in (await get(it, "overview"))["needs_look"]}
        assert looks["open_admin_ports"]["worst"] == "allow-ssh"
        assert {"public_buckets", "waste", "certs_expiring"} <= set(looks)
        assert (
            looks["public_buckets"]["count"] == 1
            and looks["public_buckets"]["worst"] == "shop-assets"
        )

        coverage = (await get(it, "coverage"))["accounts"][0]
        rows = {s["region"]: s for s in coverage["services"] if s["service"] == "cloud-asset"}
        assert set(rows) == {PROD, DEV, HOST, LOCKED}
        assert (rows[LOCKED]["status"], rows[LOCKED]["action"]) == ("denied", "Viewer")
        assert rows[PROD]["count"] == len(fake_cloud.gcp.assets[PROD])
        steps = {s["region"]: s["status"] for s in (await get(it, "scan"))["steps"]}
        assert steps == {PROD: "done", DEV: "done", HOST: "done", LOCKED: "denied"}
        assert fake_cloud.read_only_violations() == []

        # nothing seeded as a secret is kept or answered
        asked = ["inventory", "map", "overview", "coverage", f"search?q={SECRET}"]
        for t in types:
            asked.append(f"inventory/{t}")
            asked += [f"resources/{r['id']}" for r in (await get(it, f"inventory/{t}"))["rows"]]
        for path in asked:
            text = (await it.client.get(f"/api/infra/{path}")).text
            assert SECRET not in text.replace(f'"q":"{SECRET}"', ""), path
        for db in (tmp_path / "infra").rglob("*.db*"):
            assert SECRET.encode() not in db.read_bytes(), db.name


async def test_the_split_goes_by_project_first_and_the_home_bar_counts_google(tmp_path, fake_cloud):
    estate(fake_cloud)
    async with gcp_app(tmp_path, fake_cloud) as it:
        assert (await it.client.post("/api/infra/split")).status_code == 202
        await asyncio.wait_for(it.app.state.splitter.task, 20)
        split = await get(it, "split")
        states = {s["name"]: s for s in split["states"]}
        whys = {}
        for s in split["states"]:
            for m in await get(it, f"split/states/{s['id']}/members"):
                whys[m["resource_id"]] = (s["name"], m["why"])
        # the project names a state; a label refines it and the chip says both
        name, why = whys[rules.resource_id("gcp1", WEB)]
        assert why == f"Project {PROD}, label service=shop"
        name, why = whys[rules.resource_id("gcp1", OLD)]
        assert why == f"Project {PROD}" and PROD in name
        # the VPC both projects use is a foundation, with the states that share it
        name, why = whys[rules.resource_id("gcp1", VPC)]
        assert name.startswith("foundation-network") and why.startswith("Shared by"), why
        assert any(n.startswith("foundation-network") for n in states)

        accepted = await it.client.post("/api/infra/split/accept", json={"all": True})
        assert accepted.status_code == 200, accepted.text
        code = (await get(it, "overview"))["code"]  # the home bar: Google counts with the rest
        parts = ("in_code", "exceptions", "needs_you", "cloud_made", "elsewhere", "left_out",
                 "not_yet")  # fmt: skip
        total = sum(len(v) for v in fake_cloud.gcp.assets.values())
        assert sum(code[k] for k in parts) == total, code
        assert code["cloud_made"] and code["elsewhere"] and code["not_yet"], code
        assert code["states_to_write"] > 0, code
