"""The Oracle Cloud scan end to end: the real reader, the served app, the hub's signing and the
fake cloud's Resource Search and per-service lists. Then the split proposes states by compartment
and the home bar counts them."""

import asyncio
import json
from contextlib import asynccontextmanager

from omnikrux.infra import rules
from tests.infra.oci_estate import (
    BACKUP,
    BOOT,
    DATA,
    DEV_VM,
    LOCKED,
    NODE,
    OKE,
    OLD,
    REGION,
    SECRET,
    STATE,
    TENANCY,
    VCN,
    WEB,
    estate,
)  # fmt: skip

SERVICES = (
    "identity",
    "query",
    "iaas",
    "database",
    "mysql",
    "objectstorage",
    "dns",
    "containerengine",
)


@asynccontextmanager
async def oci_app(tmp_path, cloud):
    from tests.infra.conftest import served

    endpoints = json.dumps({f"oci_{s}": f"{cloud.url}/oci/x/{s}/{{region}}" for s in SERVICES})
    async with served(tmp_path, None, cloud_endpoints=endpoints) as it:
        it.hub.accounts = [{"id": "oci1", "provider": "oci", "name": "Shop", "scope": TENANCY}]
        it.hub.lend["oci1"] = {"kind": "oci", "tenancy": TENANCY, "regions": [REGION, LOCKED]}
        await it.synced(seconds=20)
        yield it


async def get(it, path):
    answer = await it.client.get(f"/api/infra/{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def owned(it, native_id):
    return (await get(it, f"resources/{rules.resource_id('oci1', native_id)}"))["resource"][
        "ownership"
    ]


async def test_every_compartment_is_read_typed_owned_and_kept_free_of_secrets(tmp_path, fake_cloud):
    estate(fake_cloud)
    async with oci_app(tmp_path, fake_cloud) as it:
        inventory = await get(it, "inventory")
        types = {t["type"]: t for c in inventory["categories"] for t in c["types"]}
        total = len(fake_cloud.oci.search[REGION])
        assert inventory["totals"]["resources"] == total
        named = {c["name"]: [t["type"] for t in c["types"]] for c in inventory["categories"]}
        assert named["Other"] == ["Widget"]

        web = rules.resource_id("oci1", WEB)
        boot, data = await owned(it, BOOT), await owned(it, DATA)
        assert boot["status"] == "cloud_made" and boot["parent_id"] == web
        assert data["status"] == "codable" and data["parent_id"] == web
        node = await owned(it, NODE)
        assert node["status"] == "cloud_made" and node["parent_id"] == rules.resource_id(
            "oci1", OKE
        )
        assert (await owned(it, BACKUP))["status"] == "cloud_made"
        state = await owned(it, STATE)
        assert state["status"] == "elsewhere" and "Terraform" in state["reason"]

        volumes = await get(it, "inventory/Volume")
        assert volumes["columns"][-1] == {"key": "compartment", "label": "Compartment"}
        old = next(r for r in volumes["rows"] if r["native_id"] == OLD)
        assert "unattached_disks" in [look["code"] for look in old["looks"]]
        vms = {r["native_id"]: r for r in (await get(it, "inventory/Instance"))["rows"]}
        assert vms[WEB]["cells"]["compartment"] == "shop-prod"
        assert vms[WEB]["cells"]["instance_type"] == "VM.Standard.E4.Flex"
        assert vms[DEV_VM]["cells"]["compartment"] == "shop-dev"
        generic = await get(it, "inventory/Widget")
        assert generic["rows"][0]["cells"]["compartment"] == "shop-prod"
        looks = {n["code"]: n for n in (await get(it, "overview"))["needs_look"]}
        assert looks["open_admin_ports"]["worst"] == "web-sl"
        assert {"public_buckets", "waste"} <= set(looks)

        coverage = (await get(it, "coverage"))["accounts"][0]
        search = {s["region"]: s for s in coverage["services"] if s["service"] == "resource-search"}
        assert search[LOCKED]["status"] == "denied" and search[REGION]["count"] == total
        zones = [s for s in coverage["services"] if s["service"] == "CustomerDnsZone"]
        assert zones and zones[0]["status"] != "read", zones
        steps = {s["region"]: s["status"] for s in (await get(it, "scan"))["steps"]}
        assert steps == {REGION: "done", LOCKED: "denied"}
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


async def test_the_split_goes_by_compartment_first_and_the_home_bar_counts_oracle(
    tmp_path, fake_cloud
):
    estate(fake_cloud)
    async with oci_app(tmp_path, fake_cloud) as it:
        assert (await it.client.post("/api/infra/split")).status_code == 202
        await asyncio.wait_for(it.app.state.splitter.task, 20)
        split = await get(it, "split")
        states = {s["name"]: s for s in split["states"]}
        whys = {}
        for s in split["states"]:
            for m in await get(it, f"split/states/{s['id']}/members"):
                whys[m["resource_id"]] = (s["name"], m["why"])
        # the compartment names a state; a tag refines it and the chip says both
        name, why = whys[rules.resource_id("oci1", WEB)]
        assert why == "Compartment shop-prod, tag service=shop", why
        name, why = whys[rules.resource_id("oci1", OLD)]
        assert why == "Compartment shop-prod" and "shop-prod" in name
        # the VCN both compartments use is a foundation, with the states that share it
        name, why = whys[rules.resource_id("oci1", VCN)]
        assert name.startswith("foundation-network") and why.startswith("Shared by"), why
        assert any(n.startswith("foundation-network") for n in states)

        accepted = await it.client.post("/api/infra/split/accept", json={"all": True})
        assert accepted.status_code == 200, accepted.text
        code = (await get(it, "overview"))["code"]  # the home bar: Oracle counts with the rest
        parts = ("in_code", "exceptions", "needs_you", "cloud_made", "elsewhere", "left_out",
                 "not_yet")  # fmt: skip
        assert sum(code[k] for k in parts) == len(fake_cloud.oci.search[REGION]), code
        assert code["cloud_made"] and code["elsewhere"] and code["not_yet"], code
        assert code["states_to_write"] > 0, code


async def test_users_and_groups_are_listed_with_what_policies_grant_them(tmp_path, fake_cloud):
    estate(fake_cloud)
    lists = fake_cloud.oci.lists

    def add(path, **doc):
        doc = {"compartmentId": TENANCY, "lifecycleState": "ACTIVE", **doc}
        lists.setdefault((REGION, f"identity/20160918/{path}"), []).append(doc)

    add("users", id="u1", name="ana", email="ana@example.test", emailVerified=True)
    add("users", id="u3", name="bo", email="ana@example.test")
    add("users", id="u2", name="gone", lifecycleState="DELETED")
    add("groups", id="g1", name="Admins")
    add("dynamicGroups", id="d1", name="nodes")
    admins = "Allow group 'Default'/'Admins' to manage all-resources in tenancy"
    nodes = "allow dynamic-group id d1 to use keys in tenancy"
    add("policies", id="p1", name="p", statements=[admins, nodes, "Allow group Else to read x"])

    async def read(it):
        return (await it.client.get("/internal/access")).json()["accounts"][0]

    async def grants(it, ocid):
        found = await get(it, f"resources/{rules.resource_id('oci1', ocid)}")
        return json.dumps(found)

    async with oci_app(tmp_path, fake_cloud) as it:
        shared = await read(it)
        assert shared["iam"] and not shared["error"]
        got = {(p["type"], p["name"], p["email"], p["person"]) for p in shared["principals"]}
        assert got == {
            ("User", "ana", "ana@example.test", True),
            ("User", "bo", None, True),
            ("Group", "Admins", None, False),
            ("DynamicGroup", "nodes", None, False),
        }
        assert admins in await grants(it, "g1") and nodes in await grants(it, "d1")

        # Every other identity domain is read through its own API; one that refuses says so
        def domain(service, name):
            add("domains", id=service, displayName=name, type="SECONDARY",
                url=f"{fake_cloud.url}/oci/x/{service}/{REGION}/")  # fmt: skip

        def scim(service, path, *rows):
            lists[(REGION, f"{service}/admin/v1/{path}")] = list(rows)

        domain("idcsa", "Partners")
        domain("idcsb", "Broken")
        scim("idcsa", "Users", {"ocid": "pu1", "userName": "cy", "active": True,
                                "emails": [{"value": "cy@example.test", "primary": True, "verified": True}]},
             {"ocid": "pu2", "userName": "di", "active": False,
              "emails": [{"value": "di@example.test", "primary": True}]},
             {"ocid": "pu3", "userName": "ed"})  # fmt: skip
        scim("idcsa", "Groups", {"ocid": "pg1", "displayName": "Admins"})
        partners = "Allow group 'Partners'/'Admins' to read all-resources in tenancy"
        lists[(REGION, "identity/20160918/policies")][0]["statements"].append(partners)
        fake_cloud.oci.refused.add((REGION, "idcsb/admin/v1/Users"))
        await it.synced(seconds=20)
        shared = await read(it)
        assert "identity domain Broken" in shared["error"] and "Partners" not in shared["error"]
        got = {(p["native_id"], p["name"], p["email"]) for p in shared["principals"]}
        assert {("pu1", "cy", "cy@example.test"), ("pu2", "di", None), ("pu3", "ed", None),
                ("pg1", "Admins", None)} <= got  # fmt: skip
        # Same group name in two domains: each gets only its own domain's statement
        assert partners in await grants(it, "pg1") and admins not in await grants(it, "pg1")
        assert partners not in await grants(it, "g1")
        fake_cloud.oci.refused.discard((REGION, "idcsb/admin/v1/Users"))
        await it.synced(seconds=20)
        assert not (await read(it))["error"]

        fake_cloud.oci.refused.add((REGION, "identity/20160918/users"))
        await it.synced(seconds=20)
        shared = await read(it)
        assert "read all-resources" in shared["error"]
        assert {p["name"] for p in shared["principals"]} == {
            "ana",
            "bo",
            "Admins",
            "nodes",
            "cy",
            "di",
            "ed",
        }
