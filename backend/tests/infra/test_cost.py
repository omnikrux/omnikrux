"""Monthly estimates against recorded price lists. Every total here is worked out by hand."""

from datetime import timedelta

import pytest

from omnikrux.infra.cost import estimate
from omnikrux.infra.cost.needs import needs
from omnikrux.infra.models import (
    Account,
    Environment,
    Plan,
    Resource,
    SplitMember,
    SplitState,
)
from omnikrux.infra.providers.base import Detail
from tests.infra.conftest import NOW
from tests.infra.pricefakes import Lists

AWS = {"kind": "aws_keys", "access_key_id": "AK", "secret_access_key": "s"}
ACCOUNTS = [("az1", "azure"), ("aws1", "aws"), ("gcp1", "gcp"), ("oci1", "oci")]
REGIONS = {"aws": "eu-west-1", "azure": "westeurope", "gcp": "europe-west4-a", "oci": "eu-frankfurt-1"}  # fmt: skip


def define(provider: str, key: str, type_: str, **core) -> dict:
    account = next(a for a, p in ACCOUNTS if p == provider)
    return {"key": key, "type": type_, "provider": provider, "account_id": account,
            "region": REGIONS[provider], "core": core, "extras": {}, "links": []}  # fmt: skip


# one VM, one database and one disk on each cloud, and what a month of them costs
ESTATE = [
    define("aws", "aws-vm", "vm", size="t3.medium"),  # 0.0416 * 730 = 30.368
    define("aws", "aws-db", "database", engine="postgres", size="db.t3.micro", storage_gb=20),
    define("aws", "aws-disk", "disk", size_gb=100, disk_type="gp3"),  # 100 * 0.08 = 8
    define("azure", "az-vm", "vm", size="Standard_B2s"),  # 0.048 * 730 = 35.04
    define("azure", "az-db", "database", engine="postgres", size="B_Standard_B1ms", storage_gb=20),
    define("azure", "az-disk", "disk", size_gb=100, disk_type="StandardSSD_LRS"),  # E10 = 9.6
    define("gcp", "g-vm", "vm", size="e2-medium"),  # (1 * 0.021811 + 4 * 0.002923) * 730
    define("gcp", "g-db", "database", engine="postgres", size="db-f1-micro", storage_gb=10),
    define("gcp", "g-disk", "disk", size_gb=100, disk_type="pd-balanced"),  # 100 * 0.1 = 10
    define("oci", "o-vm", "vm", size="VM.Standard.E4.Flex"),  # (0.025 + 8 * 0.0015) * 730
    define("oci", "o-db", "database", engine="mysql", size="MySQL.2", storage_gb=50),
    define("oci", "o-disk", "disk", size_gb=100),  # 100 * 0.0255 + 100 * 10 * 0.0017 = 4.25
]
MONTHLY = {
    "aws-vm": 30.368,
    "aws-db": 15.44,  # 0.018 * 730 + 20 * 0.115
    "aws-disk": 8.0,
    "az-vm": 35.04,
    "az-db": 18.9078,  # 0.0199 * 730 + the 32 GB step * 0.1369
    "az-disk": 9.6,
    "g-vm": 24.45719,
    "g-db": 9.365,  # 0.0105 * 730 + 10 * 0.17
    "g-disk": 10.0,
    "o-vm": 27.01,
    "o-db": 55.436,  # 0.0366 * 2 * 730 + 50 * 0.04
    "o-disk": 4.25,
}
TOTAL = 247.87399


@pytest.fixture
async def priced(infra):
    infra.hub.accounts = [{"id": a, "provider": p, "name": a, "scope": "t"} for a, p in ACCOUNTS]
    infra.hub.lend["aws1"] = AWS
    lists = Lists()
    infra.app.state.http.json = lists.json
    infra.app.state.aws_call = lists.aws_call
    infra.lists = lists
    return infra


async def stored(infra, *rows) -> None:
    async with infra.app.state.sessionmaker() as session:
        for row in rows:
            session.add(row)
            await session.flush()
        await session.commit()


def environment(id_="e1", name="dev", **fields) -> Environment:
    given = {"definitions": [], "applied": None, "account_ids": ["az1"]} | fields
    return Environment(id=id_, service="shop", name=name, region="westeurope",
                       created_at=NOW, **given)  # fmt: skip


def a_plan(changes: list[tuple[str, str]], definitions: list[dict], status="ready") -> Plan:
    listed = [{"key": k, "type": "vm", "action": a, "fields": [], "note": None}
              for k, a in changes]  # fmt: skip
    return Plan(id="p1", environment_id="e1", status=status, changes=listed,
                definitions=definitions, created_at=NOW, destructive=False)  # fmt: skip


def amounts(lines: list[dict]) -> dict:
    return {x["address"]: x["monthly_usd"] and round(x["monthly_usd"], 6) for x in lines}


async def test_a_plan_adding_to_four_clouds_shows_each_change_and_the_total(priced):
    await stored(priced, environment(),
                 a_plan([(d["key"], "create") for d in ESTATE], ESTATE))  # fmt: skip
    cost = (await priced.client.get("/api/infra/plans/p1/cost")).json()["cost"]
    assert amounts(cost["lines"]) == pytest.approx(MONTHLY)
    assert cost["monthly_usd"] == pytest.approx(TOTAL)
    assert cost["unpriced"] == 0 and cost["listed_at"].startswith("2026-12-07")


async def test_a_plan_shows_what_a_resize_adds_and_a_delete_saves(priced):
    old = [define("azure", "web", "vm", size="Standard_B2s"),
           define("azure", "data", "disk", size_gb=100, disk_type="StandardSSD_LRS"),
           define("aws", "same", "vm", size="t3.medium")]  # fmt: skip
    new = [define("aws", "web", "vm", size="t3.medium"), old[2]]
    changes = [("web", "replace"), ("data", "delete"), ("same", "none")]
    await stored(priced, environment(applied=old), a_plan(changes, new))
    cost = (await priced.client.get("/api/infra/plans/p1/cost")).json()["cost"]
    assert amounts(cost["lines"]) == {"web": -4.672, "data": -9.6, "same": 0}
    assert cost["monthly_usd"] == pytest.approx(-14.272)


async def test_an_applied_plan_has_no_change_to_show(priced):
    web = define("azure", "web", "vm", size="Standard_B2s")
    await stored(priced, environment(applied=[web]),
                 a_plan([("web", "create")], [web], "applied"))  # fmt: skip
    assert (await priced.client.get("/api/infra/plans/p1/cost")).json() == {"cost": None}


async def test_environments_total_what_was_applied_and_say_what_they_left_out(priced):
    applied = [define("azure", "web", "vm", size="Standard_B2s"),
               define("azure", "odd", "vm", size="Standard_Nope"),
               define("azure", "win", "vm", size="Standard_B2s", image="a:windows-server:s:l"),
               define("azure", "net", "network")]  # fmt: skip
    await stored(priced, environment(applied=applied), environment("e2", "new"))
    listed = (await priced.client.get("/api/infra/costs")).json()["environments"]
    assert [(e["name"], e["monthly_usd"], e["unpriced"]) for e in listed] == [("dev", 35.04, 2)]
    cost = (await priced.client.get("/api/infra/environments/e1/cost")).json()["cost"]
    assert (cost["of"], cost["note"]) == (4, None)
    reasons = {x["address"]: x["reason"] for x in cost["lines"]}
    assert reasons == {"web": None, "odd": "not in the price list",
                       "win": "Windows machines are not priced yet", "net": None}  # fmt: skip
    assert (await priced.client.get("/api/infra/environments/e2/cost")).json() == {"cost": None}


async def test_written_code_is_priced_by_what_it_stands_for(priced):
    # a VM nobody opened: its size is read from the cloud once
    priced.readers["aws"].detail_answer = Detail([("Instance type", "t3.medium")])

    def resource(id_, type_, facts):
        return Resource(id=id_, account_id="aws1", provider="aws", native_id=id_, name=id_,
                        type=type_, kind="vm", scope="123", region="eu-west-1", tags={},
                        facts=facts, first_seen=NOW, last_seen=NOW)  # fmt: skip

    members = [SplitMember(state_id="s1", resource_id=r, account_id="aws1", type="x", why="", sure=True,
                           status="in_code", address=r)
               for r in ("i-1", "q-1")]  # fmt: skip
    await stored(
        priced,
        Account(id="aws1", provider="aws", name="aws1"),
        environment(code={"main.tf": ""}, account_ids=["aws1"]),
        SplitState(
            id="s1",
            environment_id="e1",
            service="shop",
            name="dev",
            account_id="aws1",
            kind="service",
            environment="dev",
            reasons=[],
            created_at=NOW,
        ),
        resource("i-1", "ec2:instance", {}),
        resource("q-1", "sqs:queue", {}),
        *members,
    )
    cost = (await priced.client.get("/api/infra/environments/e1/cost")).json()["cost"]
    assert amounts(cost["lines"])["i-1"] == 30.368, cost["lines"]
    assert cost["unpriced"] == 1, cost["lines"]
    assert [x["reason"] for x in cost["lines"] if x["address"] == "q-1"] == ["type not priced yet"]


async def test_an_aws_login_without_pricing_says_so_and_never_guesses(priced):
    priced.lists.refused = {"aws"}
    lines, _ = await estimate(priced.app.state, accounts(), [ESTATE[0], ESTATE[3]])
    assert lines[0]["monthly_usd"] is None
    assert lines[0]["reason"] == "the AWS login needs pricing:GetProducts"
    assert lines[1]["monthly_usd"] == pytest.approx(35.04)


async def test_prices_are_read_once_a_day_and_kept_with_their_date_when_offline(priced):
    state, vm = priced.app.state, ESTATE[3]
    await estimate(state, accounts(), [vm])
    state.clock = lambda: NOW + timedelta(hours=23)
    await estimate(state, accounts(), [vm])
    assert priced.lists.calls == ["azure"]
    priced.lists.down = True
    state.clock = lambda: NOW + timedelta(days=2)
    lines, dates = await estimate(state, accounts(), [vm, ESTATE[9]])
    assert lines[0]["monthly_usd"] == pytest.approx(35.04) and dates == [NOW]
    assert lines[1]["reason"] == "the price list could not be reached"


async def test_vcore_databases_cost_their_cores_and_a_second_page_is_read(priced):
    wanted = [
        define("azure", "gp", "database", engine="postgres", size="GP_Standard_D4ds_v5", storage_gb=32),
        define("azure", "mo", "database", engine="mysql", size="MO_Standard_E4ds_v5", storage_gb=32),
        define("aws", "k8s", "kubernetes", node_count=0),
    ]  # fmt: skip
    lines, _ = await estimate(priced.app.state, accounts(), wanted)
    assert lines[0]["monthly_usd"] == pytest.approx(0.106 * 4 * 730 + 32 * 0.1369)
    assert lines[1]["monthly_usd"] == pytest.approx(0.572 * 730 + 32 * 0.1369)
    assert lines[2]["monthly_usd"] == pytest.approx(0.10 * 730)


async def test_what_is_billed_by_use_is_said_not_guessed(priced):
    bucket = define("oci", "files", "bucket")
    zone = define("azure", "zone", "dns_zone")
    lines, _ = await estimate(priced.app.state, accounts(), [bucket, zone])
    assert [(x["monthly_usd"], x["usage_based"]) for x in lines] == [(None, True), (None, True)]
    assert lines[0]["unit"] == "$0.0255 per GB-month"
    assert lines[1]["note"] == "DNS zone fee not included"


def test_kubernetes_counts_the_control_plane_and_the_fewest_nodes():
    pools = [{"name": "a", "size": "e2-medium", "min": 2, "max": 5}]
    regional = define("gcp", "k", "kubernetes", node_pools=pools) | {"region": "europe-west4"}
    assert dict(needs(regional).items)["core:e2"] == 2 * 3 * 730  # a count in each of three zones
    assert dict(needs(define("gcp", "k", "kubernetes", node_pools=pools)).items)["core:e2"] == 1460
    aws = needs(define("aws", "k", "kubernetes", node_pools=[{"size": "t3.medium", "min": 1}]))
    assert aws.items == [("eks", 730), ("ec2:t3.medium", 730)]


async def test_digitalocean_sizes_price_droplets_and_nodes_and_the_rest_says_why(priced):
    priced.hub.accounts.append(
        {"id": "do1", "provider": "digitalocean", "name": "do", "scope": "t"}
    )
    priced.hub.lend["do1"] = {"kind": "api_token", "token": "dop"}

    def one(key, type_, **core):
        return {"key": key, "type": type_, "provider": "digitalocean", "account_id": "do1",
                "region": "fra1", "core": core, "extras": {}, "links": []}  # fmt: skip

    pools = [{"size": "s-2vcpu-4gb", "min": 2}]
    estate = [one("vm", "vm", size="s-2vcpu-4gb"), one("odd", "vm", size="s-nothing"),
              one("k", "kubernetes", node_pools=pools), one("db", "database", engine="pg"),
              one("v", "disk", size_gb=10), one("z", "dns_zone"), one("n", "network")]  # fmt: skip
    lines, _ = await estimate(priced.app.state, {"do1": {"id": "do1", "provider": "digitalocean"}},
                              estate)  # fmt: skip
    by = {x["address"]: x for x in lines}
    assert (by["vm"]["monthly_usd"], by["k"]["monthly_usd"]) == (24.0, 48.0)
    assert by["odd"]["monthly_usd"] is None and by["odd"]["reason"] == "not in the price list"
    assert "no database prices" in by["db"]["reason"] and "no volume prices" in by["v"]["reason"]
    assert (by["z"]["usage_based"], by["n"]["monthly_usd"]) == (False, 0)
    priced.lists.refused = {"digitalocean"}
    priced.app.state.clock = lambda: NOW + timedelta(days=3)
    refused, _ = await estimate(priced.app.state, {"do1": {"id": "do1", "provider": "digitalocean"}},
                                estate[1:2])  # fmt: skip
    assert refused[0]["reason"] == "the DigitalOcean token needs droplet:read"


def accounts() -> dict:
    return {a: {"id": a, "provider": p} for a, p in ACCOUNTS}


@pytest.mark.parametrize("kind", ["vm", "disk", "load_balancer", "network"])
def test_hetzner_says_it_has_no_price_yet(kind):
    wanted = needs({"provider": "hetzner", "type": kind, "core": {}})
    assert (wanted.items, wanted.reason) == ([], "Hetzner prices are not read yet")


@pytest.mark.parametrize("kind", ["dns_zone", "certificate"])
def test_cloudflare_says_it_has_no_price(kind):
    wanted = needs({"provider": "cloudflare", "type": kind, "core": {}})
    assert (wanted.items, wanted.reason) == ([], "Cloudflare lists no prices through its API")
