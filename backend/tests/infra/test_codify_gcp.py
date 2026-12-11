"""Write the code for Google Cloud end to end through the API, with OpenTofu scripted from the
hand-made recording in `tests/infra/codify_gcp/` (hashicorp/google 8.12.0). It proves the shaping
of the code, the references, the provider block and that a seeded secret becomes a question; no
real Google Cloud account or emulator answered it."""

import asyncio
import json
import re
from pathlib import Path

import pytest

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra import rules
from omnikrux.infra.codegen import gcp, imported
from omnikrux.infra.providers.base import Found
from tests.infra.gcp_estate import SECRET
from tests.infra.test_codify import RECORDED, FakeTofu, call, code_of, codify, stored, written

HERE = Path(__file__).parent / "codify_gcp"
TEXT = (HERE / "generated.tf").read_text()
GOOGLE = {
    f"{tf}.{name}": body
    for tf, name, body in re.findall(r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}\n', TEXT)
}
SCHEMA = json.loads((HERE / "schema.json").read_text())
P = "shop-prod-1"
SHOP = {"service": "shop"}
NET = f"projects/{P}/global/networks/shop-vpc"
SUB = f"projects/{P}/regions/us-central1/subnetworks/shop-sub"


def asset(api: str, path: str, name: str, type_: str, region: str, tags=None, uses=()) -> Found:
    return Found(f"//{api}.googleapis.com/{path}", name, f"{api}.googleapis.com/{type_}", "other",
                 P, region, None, tags or {}, props={"uses": [gcp.API + "/" + u for u in uses]},
                 cells={"project": P})  # fmt: skip


ESTATE = [
    asset("compute", NET, "shop-vpc", "Network", "global"),
    asset("compute", SUB, "shop-sub", "Subnetwork", "us-central1", uses=[NET]),
    asset(
        "compute",
        f"projects/{P}/global/firewalls/allow-web",
        "allow-web",
        "Firewall",
        "global",
        uses=[NET],
    ),
    asset(
        "compute",
        f"projects/{P}/zones/us-central1-a/instances/web",
        "web",
        "Instance",
        "us-central1",
        SHOP,
        uses=[NET, SUB],
    ),
    asset(
        "compute",
        f"projects/{P}/zones/us-central1-a/disks/data",
        "data",
        "Disk",
        "us-central1",
        SHOP,
    ),
    asset(
        "sqladmin",
        f"projects/{P}/instances/orders-db",
        "orders-db",
        "Instance",
        "us-central1",
        SHOP,
    ),
    asset("storage", "shop-assets", "shop-assets", "Bucket", "us-central1", SHOP),
    asset(
        "container",
        f"projects/{P}/locations/us-central1/clusters/shop-gke",
        "shop-gke",
        "Cluster",
        "us-central1",
        SHOP,
    ),
    asset(
        "dns", f"projects/{P}/managedZones/shop-zone", "shop-zone", "ManagedZone", "global", SHOP
    ),
]
CLOUD = {  # import id to what the provider reads for it
    NET: "google_compute_network.shop_vpc",
    SUB: "google_compute_subnetwork.shop_sub",
    f"projects/{P}/global/firewalls/allow-web": "google_compute_firewall.allow_web",
    f"projects/{P}/zones/us-central1-a/instances/web": "google_compute_instance.web",
    f"projects/{P}/zones/us-central1-a/disks/data": "google_compute_disk.data",
    f"projects/{P}/instances/orders-db": "google_sql_database_instance.orders_db",
    "shop-assets": "google_storage_bucket.shop_assets",
    f"projects/{P}/locations/us-central1/clusters/shop-gke": "google_container_cluster.shop_gke",
    f"projects/{P}/managedZones/shop-zone": "google_dns_managed_zone.shop_zone",
}


@pytest.fixture
def fake(infra) -> FakeTofu:
    assert not set(GOOGLE) & set(RECORDED)
    tofu = FakeTofu(CLOUD, GOOGLE, SCHEMA)
    infra.app.state.codify.make_run = tofu
    infra.hub.accounts = [{"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": P}]
    infra.hub.lend["gcp1"] = {"token": "ya29.read-only"}
    return tofu


async def accepted(infra) -> dict[str, dict]:
    infra.readers["gcp"].resources = ESTATE
    await infra.synced()
    await call(infra, "POST", "/split", status=202)
    await asyncio.wait_for(infra.app.state.splitter.task, 20)
    split = await call(infra, "POST", "/split/accept", {"all": True})
    return {s["name"]: s for s in split["states"]}


async def test_google_code_imports_plans_nothing_and_asks_about_the_secret(infra, fake, tmp_path):
    fake.until["google_compute_firewall"] = {"allow"}  # least code leaves the block out: put back
    fake.until["google_sql_database_instance"] = {"settings"}
    states = await accepted(infra)
    run = await codify(infra, states.values())
    assert run["status"] == "done", run
    steps = [s["step"] for s in run["states"]]
    assert "needs_you" in steps and "done" in steps and set(steps) <= {"done", "needs_you"}, run

    code = await code_of(infra)
    assert 'provider "google"' in code and '"hashicorp/google"' in code
    for tf in {t.split(".")[0] for t in CLOUD.values()} - {"google_compute_instance"}:
        assert f'resource "{tf}"' in code, tf  # the instance waits on its secret
    # the network lives in a foundation: the other states look it up
    assert 'data "google_compute_network"' in code
    assert re.search(r'(?s)resource "google_compute_subnetwork" "\w+" \{[^}]*network\s*=\s*'
                     r"data\.google_compute_network\.\w+\.self_link", code)  # fmt: skip
    assert re.search(r"private_network\s*=\s*data\.google_compute_network\.\w+\.id", code)
    assert "https://www.googleapis.com" not in code and f'"{NET}"' not in code
    assert "allow {" in code and "settings {" in code  # put back after the first plan
    assert fake.applied and all("import {" in text for text in fake.applied)
    assert not re.search(r'id = "[^"]*@', "\n".join(fake.applied))  # a Google path names its place
    assert all(e["GOOGLE_OAUTH_ACCESS_TOKEN"] == "ya29.read-only" for e in fake.envs)

    questions = await call(infra, "GET", "/questions")
    secret = [q for q in questions if q["kind"] == "returned_secret"]
    by = {q["label"]: q for q in secret}
    assert set(by) == {"metadata.db-password", "metadata.startup-script", "metadata"}, questions
    assert by["metadata.db-password"]["choices"][0]["id"] == "keep"  # a value it can move out
    assert [c["id"] for c in by["metadata.startup-script"]["choices"]] == ["ignore", "leave_out"]

    overview = await call(infra, "GET", "/overview")
    found = [(await call(infra, "GET", f"/resources/{rules.resource_id('gcp1', f.native_id)}"))
             for f in ESTATE]  # fmt: skip
    answers = json.dumps([run, questions, overview, found])
    assert SECRET not in code and SECRET not in answers
    assert SECRET.encode() not in stored(tmp_path)
    assert overview["code"]["in_code"] == len(ESTATE) - 1
    assert overview["code"]["needs_you"] == 1

    await call(infra, "POST", f"/questions/{by['metadata.db-password']['id']}", {"choice": "keep"})
    for label in ("metadata", "metadata.startup-script"):  # a script holding it stays out whole
        await call(infra, "POST", f"/questions/{by[label]['id']}",
                   {"choice": "ignore", "reason": "Set by the image pipeline"})  # fmt: skip
    await written(infra)
    code = await code_of(infra)
    assert re.search(r'resource "google_compute_instance"', code)
    assert "startup-script" not in code and re.search(r"ignore_changes\s*=\s*\[[^]]*metadata", code)
    assert re.search(r"subnetwork\s*=\s*data\.google_compute_subnetwork\.\w+\.self_link", code)
    assert SECRET not in code and SECRET.encode() not in stored(tmp_path)
    overview = await call(infra, "GET", "/overview")
    assert overview["code"]["needs_you"] == 0
    assert overview["code"]["in_code"] + overview["code"]["exceptions"] == len(ESTATE)


def test_google_lookups_name_each_subnet_apart():
    one, two = (f"projects/{P}/regions/us-central1/subnetworks/{n}" for n in ("default", "db-sub"))
    other = "projects/other-project-with-a-long-id/regions/us-central1/subnetworks/default"
    names = {imported.lookup_name("google_compute_subnetwork", x) for x in (one, two, other)}
    assert len(names) == 3 and all(len(n) <= 50 for n in names)
    assert imported.lookup_name("aws_vpc", "vpc-0a1b2c3d4e5f") == "vpc_0a1b2c3d4e5f"  # unchanged


def test_google_code_never_points_the_token_at_a_fake_endpoint():
    assert gcp.local_env(CloudEndpoints()) == {}
    with pytest.raises(ValueError, match="fake endpoint"):
        gcp.local_env(CloudEndpoints(gcp_compute="http://127.0.0.1:1"))
