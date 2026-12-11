"""Write the code for Oracle Cloud end to end through the API, with OpenTofu scripted from the
hand-made recording in `tests/infra/codify_oci/` (oracle/oci 9.14.0). It proves the shaping of
the code, the references, the provider block and that a seeded secret becomes a question; no real
Oracle Cloud account or emulator answered it. The run's login is stubbed: real runs still say
Oracle Cloud changes come in a later step, because the API key never leaves the hub."""

import asyncio
import json
import re
from pathlib import Path

import pytest

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra import rules
from omnikrux.infra.codegen import oci
from omnikrux.infra.providers.base import Found
from tests.infra.oci_estate import (
    ADB,
    ASSETS,
    DATA,
    DEV_C,
    DEV_NET,
    MYSQL,
    NET_C,
    OKE,
    PROD_C,
    PROD_NET,
    REGION,
    SECRET,
    TENANCY,
    VCN,
    WEB,
    WEB_SL,
    ZONE,
)  # fmt: skip
from tests.infra.test_codify import RECORDED, FakeTofu, call, code_of, codify, stored, written

HERE = Path(__file__).parent / "codify_oci"
TEXT = (HERE / "generated.tf").read_text()
ORACLE = {
    f"{tf}.{name}": body
    for tf, name, body in re.findall(r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}\n', TEXT)
}
SCHEMA = json.loads((HERE / "schema.json").read_text())
PROD, DEV = {"service": "shop", "env": "prod"}, {"service": "shop", "env": "dev"}
NAMES = {NET_C: "network", PROD_C: "shop-prod", DEV_C: "shop-dev"}


def res(ocid, name, type_, comp, tags=None, uses=(), cells=None) -> Found:
    return Found(ocid, name, type_, "other", comp, REGION, None, tags or {},
                 props={"uses": list(uses)}, cells={"compartment": NAMES[comp], **(cells or {})})  # fmt: skip


ESTATE = [
    res(VCN, "shared-vcn", "Vcn", NET_C),
    res(PROD_NET, "prod-subnet", "Subnet", NET_C, uses=[VCN, WEB_SL]),
    res(DEV_NET, "dev-subnet", "Subnet", NET_C, uses=[VCN, WEB_SL]),
    res(WEB_SL, "web-sl", "SecurityList", NET_C, uses=[VCN]),
    res(WEB, "web", "Instance", PROD_C, PROD, uses=[PROD_NET]),
    res(DATA, "web-data", "Volume", PROD_C, PROD),
    res(ADB, "orders-db", "AutonomousDatabase", PROD_C, PROD, uses=[PROD_NET]),
    res(ASSETS, "shop-assets", "Bucket", PROD_C, PROD, cells={"path": "n/shopns/b/shop-assets"}),
    res(OKE, "shop-oke", "ClustersCluster", PROD_C, PROD, uses=[VCN, PROD_NET]),
    res(ZONE, "shop.example.com", "CustomerDnsZone", PROD_C, PROD),
    res(MYSQL, "dev-db", "MysqlDbSystem", DEV_C, DEV, uses=[DEV_NET]),
]
CLOUD = {  # import id to what the provider reads for it
    VCN: "oci_core_vcn.shared_vcn",
    PROD_NET: "oci_core_subnet.prod_subnet",
    DEV_NET: "oci_core_subnet.dev_subnet",
    WEB_SL: "oci_core_security_list.web_sl",
    WEB: "oci_core_instance.web",
    DATA: "oci_core_volume.web_data",
    ADB: "oci_database_autonomous_database.orders_db",
    "n/shopns/b/shop-assets": "oci_objectstorage_bucket.shop_assets",
    OKE: "oci_containerengine_cluster.shop_oke",
    ZONE: "oci_dns_zone.shop_zone",
    MYSQL: "oci_mysql_mysql_db_system.dev_db",
}


@pytest.fixture
def fake(infra) -> FakeTofu:
    assert not set(ORACLE) & set(RECORDED)
    tofu = FakeTofu(CLOUD, ORACLE, SCHEMA)
    infra.app.state.codify.make_run = tofu
    infra.hub.accounts = [{"id": "oci1", "provider": "oci", "name": "Shop", "scope": TENANCY}]
    return tofu


@pytest.fixture
def signed(monkeypatch):
    """shortcut: the run's OCI login is stubbed, until the hub signs for OpenTofu (later part)."""

    async def no_env(hub, accounts, folder):
        return {}

    monkeypatch.setattr("omnikrux.infra.codify.cloud_env", no_env)


async def accepted(infra) -> dict[str, dict]:
    infra.readers["oci"].resources = ESTATE
    await infra.synced()
    await call(infra, "POST", "/split", status=202)
    await asyncio.wait_for(infra.app.state.splitter.task, 20)
    split = await call(infra, "POST", "/split/accept", {"all": True})
    return {s["name"]: s for s in split["states"]}


async def test_oracle_code_imports_plans_nothing_and_asks_about_the_secrets(
    infra, fake, signed, tmp_path
):
    fake.until["oci_core_security_list"] = {"ingress_security_rules"}  # least code leaves it out
    states = await accepted(infra)
    run = await codify(infra, states.values())
    assert run["status"] == "done", run
    steps = [s["step"] for s in run["states"]]
    assert "needs_you" in steps and "done" in steps and set(steps) <= {"done", "needs_you"}, run

    code = await code_of(infra)
    assert 'provider "oci"' in code and '"oracle/oci"' in code
    waiting = {"oci_core_instance", "oci_database_autonomous_database", "oci_mysql_mysql_db_system"}
    for tf in {t.split(".")[0] for t in CLOUD.values()} - waiting:
        assert f'resource "{tf}"' in code, tf
    # the shared VCN lives in a foundation: the other states look it up by OCID
    assert 'data "oci_core_vcn"' in code and f'vcn_id = "{VCN}"' in code
    assert re.search(r"vcn_id\s*=\s*data\.oci_core_vcn\.\w+\.id", code)
    assert re.search(r"security_list_ids\s*=\s*\[oci_core_security_list\.\w+\.id\]", code)
    assert "ingress_security_rules {" in code  # put back after the first plan
    assert fake.applied and all("import {" in text for text in fake.applied)
    imports = dict(re.findall(r'to = (\S+)\n  id = "([^"]+)"', "\n".join(fake.applied)))
    assert "n/shopns/b/shop-assets" in imports.values()  # a bucket imports by its path
    assert not any("@" in i for i in imports.values())  # an OCID names its place

    questions = await call(infra, "GET", "/questions")
    assert sorted((q["kind"], q["label"]) for q in questions) == [
        ("never_returned", "admin_password"),  # the autonomous database and the MySQL system
        ("never_returned", "admin_password"),
        ("returned_secret", "metadata.app_init"),  # every metadata value but the SSH keys
        ("returned_secret", "metadata.user_data"),
    ], questions
    never = [q for q in questions if q["kind"] == "never_returned"]
    secrets = [q for q in questions if q["kind"] == "returned_secret"]
    assert all(q["choices"][0]["id"] == "keep" for q in secrets)  # values it can move out

    overview = await call(infra, "GET", "/overview")
    found = [(await call(infra, "GET", f"/resources/{rules.resource_id('oci1', f.native_id)}"))
             for f in ESTATE]  # fmt: skip
    answers = json.dumps([run, questions, overview, found])
    assert SECRET not in code and SECRET not in answers
    assert SECRET.encode() not in stored(tmp_path)
    assert overview["code"]["needs_you"] == 3
    assert overview["code"]["in_code"] == len(ESTATE) - 3

    for q in secrets:
        await call(infra, "POST", f"/questions/{q['id']}",
                   {"choice": "ignore", "reason": "Set by the image pipeline"})  # fmt: skip
    for q in never:
        await call(infra, "POST", f"/questions/{q['id']}", {"choice": "generate"})
    await written(infra)
    code = await code_of(infra)
    assert 'resource "oci_core_instance"' in code and not re.search(
        r"(?m)^\s*(user_data|app_init)\s*=", code
    )
    assert re.search(r"ignore_changes\s*=\s*\[[^]]*metadata", code)
    assert len(re.findall(r"admin_password\s*=\s*var\.\w+", code)) == 2
    # the subnets live in the network compartment's state: the databases look them up
    assert 'data "oci_core_subnet"' in code
    assert len(re.findall(r"subnet_id\s*=\s*data\.oci_core_subnet\.\w+\.id", code)) >= 2
    assert SECRET not in code and SECRET.encode() not in stored(tmp_path)
    overview = await call(infra, "GET", "/overview")
    assert overview["code"]["needs_you"] == 0
    assert overview["code"]["in_code"] + overview["code"]["exceptions"] == len(ESTATE)


async def test_a_real_oracle_run_still_waits_for_the_signed_login(infra, fake):
    states = await accepted(infra)
    run = await codify(infra, states.values())
    assert "later step" in json.dumps(run), run
    assert not fake.applied


def test_oracle_code_never_points_at_a_fake_endpoint():
    assert oci.local_env(CloudEndpoints()) == {}
    with pytest.raises(ValueError, match="fake endpoint"):
        oci.local_env(CloudEndpoints(oci_iaas="http://127.0.0.1:1"))
