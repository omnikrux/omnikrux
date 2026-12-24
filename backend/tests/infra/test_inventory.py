"""Discovery: inventory, typed rows, ownership, redacted properties, coverage, scan and map."""

import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import insert

from omnikrux.infra import rules
from omnikrux.infra.models import Environment, Resource
from omnikrux.infra.providers.base import Found
from tests.infra.conftest import NOW

SECRET = "hunter2-very-secret"
ACCT = "az1"


def aws(native_id, type_, name=None, tags=None, **extra) -> Found:
    return Found(native_id, name or native_id.rsplit("/", 1)[-1], type_, extra.pop("kind", None),
                 "123", "eu-west-1", extra.pop("state", "running"), tags or {}, **extra)  # fmt: skip


ESTATE = [
    aws("i-web", "ec2:instance", "web", kind="vm", created_at=NOW - timedelta(days=12),
        tags={"service": "shop", "env": "prod", "owner": "ana"},
        cells={"instance_type": "t3.micro", "zone": "eu-west-1a"}),
    aws("vol-root", "ec2:volume", kind="disk", parent="i-web", ownership="cloud_made",
        reason="Root disk of instance i-web."),
    aws("fn-pay", "lambda:function", "pay", tags={"aws:cloudformation:stack-name": "pay"},
        ownership="elsewhere", reason="Managed by CloudFormation stack pay.",
        props={"FunctionName": "pay", "Environment": {"Variables": {"DB_URL": SECRET,
               "LOG": f"postgres://app:{SECRET}@db/x"}}, "UserData": SECRET, "Origins": {"Items": [{"CustomHeaders": {"Items": [
               {"HeaderName": "X-Origin-Key", "HeaderValue": SECRET}]}}]}}),
    aws("sg-wiz", "ec2:security-group", "launch-wizard-3", kind="firewall",
        facts={"open_ports": [22, 3389]}, cells={"open_to_internet": "22, 3389"}),
    aws("arn:glue:job/etl", "glue:job", "etl"),
]  # fmt: skip


async def test_inventory_groups_types_by_category_with_ownership(infra):
    quiet = aws("sg-quiet", "ec2:security-group", "quiet", kind="firewall")  # only no owner tag
    infra.readers["azure"].resources = [*ESTATE, quiet]
    await infra.synced()
    body = (await infra.client.get("/api/infra/inventory")).json()
    assert body["totals"] == {"resources": 6, "types": 5, "ownership": {
        "codable": 4, "cloud_made": 1, "elsewhere": 1, "omnikrux": 0}}  # fmt: skip
    cats = {c["name"]: c["types"] for c in body["categories"]}
    assert [t["type"] for t in cats["Other"]] == ["glue:job"]  # unknown, never dropped
    assert cats["Other"][0]["label"] == "glue:job"
    assert cats["Compute"][0] | {} == {"type": "ec2:instance", "label": "EC2 instances",
                                       "count": 1, "problems": 0, "bad": 0, "warn": 0,
                                       "typed": True}  # fmt: skip
    tones = {t["type"]: (t["bad"], t["warn"]) for c in cats.values() for t in c}
    assert tones["ec2:security-group"] == (1, 1)  # admin ports are bad, no owner a warning
    assert "Containers" not in cats and body["scanning"] is False and body["read_at"]
    region = (await infra.client.get("/api/infra/inventory?region=us-east-1")).json()
    assert region["totals"]["resources"] == 0 and region["categories"] == []
    missing = await infra.client.get("/api/infra/inventory?account=nope")
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "unknown_account"


async def test_typed_rows_children_inherit_and_page(infra):
    infra.readers["azure"].resources = ESTATE
    await infra.synced()
    body = (await infra.client.get("/api/infra/inventory/ec2:instance")).json()
    assert [c["key"] for c in body["columns"]][:3] == ["name", "state", "instance_type"]
    row = body["rows"][0]
    assert row["cells"]["instance_type"] == "t3.micro" and row["cells"]["age"] == 12
    assert row["cells"]["owner"] == "ana" and row["ownership"]["status"] == "codable"
    disk = (await infra.client.get("/api/infra/inventory/ec2:volume")).json()["rows"][0]
    assert disk["ownership"] == {"status": "cloud_made", "reason": "Root disk of instance i-web.",
                                 "parent_id": row["id"], "environment_id": None}  # fmt: skip
    detail = (await infra.client.get(f"/api/infra/resources/{disk['id']}")).json()["resource"]
    assert (detail["service"], detail["environment"]) == ("shop", "prod")  # from its parent
    assert detail["related"] == [{"id": row["id"], "name": "web", "type": "ec2:instance",
                                  "relation": "parent"}]  # fmt: skip
    web = (await infra.client.get(f"/api/infra/resources/{row['id']}")).json()["resource"]
    assert [(r["name"], r["relation"]) for r in web["related"]] == [("vol-root", "child")]
    assert web["looks"] == row["looks"] == []
    generic = (await infra.client.get("/api/infra/inventory/glue:job")).json()
    assert [c["key"] for c in generic["columns"]] == ["name", "native_id", "region", "account",
                                                      "tags", "created", "state"]  # fmt: skip
    infra.readers["azure"].resources = [aws("/sub/x/Microsoft.Web/sites/shop", "microsoft.web/sites",
                                            tags={"team": "a"})]  # fmt: skip
    await infra.synced()
    site = (await infra.client.get("/api/infra/inventory/microsoft.web%2Fsites")).json()
    assert site["total"] == 1 and site["rows"][0]["cells"]["tags"] == ["team=a"]
    infra.readers["azure"].resources = [aws(f"q-{n}", "sqs:queue") for n in range(5)]
    await infra.synced()
    page = (await infra.client.get("/api/infra/inventory/sqs:queue?limit=2")).json()
    assert page["total"] == 5 and page["next"] == "2" and len(page["rows"]) == 2
    last = (await infra.client.get("/api/infra/inventory/sqs:queue?limit=2&cursor=4")).json()
    assert last["next"] is None and [r["name"] for r in last["rows"]] == ["q-4"]
    bad = await infra.client.get("/api/infra/inventory/sqs:queue?cursor=x")
    assert bad.status_code == 422
    desc = "/api/infra/inventory/sqs:queue?sort=name&dir=desc&limit=2"
    first = (await infra.client.get(desc)).json()
    rest = (await infra.client.get(desc + "&cursor=2")).json()
    names = [r["name"] for r in first["rows"] + rest["rows"]]
    assert names[:2] == ["q-4", "q-3"] and names == sorted(names, reverse=True)
    # known keys sort, and paging stays whole
    for sort in ("created", "state", "ownership", "owner"):
        got = (await infra.client.get(f"/api/infra/inventory/sqs:queue?sort={sort}&limit=5")).json()
        assert got["total"] == 5
    assert (await infra.client.get("/api/infra/inventory/sqs:queue?sort=tags")).status_code == 422


async def test_a_secret_never_reaches_the_db_or_the_api(infra, tmp_path):
    infra.readers["azure"].resources = ESTATE
    await infra.synced()
    fn = rules.resource_id(ACCT, "fn-pay")
    body = (await infra.client.get(f"/api/infra/resources/{fn}")).json()
    props = body["properties"]
    assert props["Environment"]["Variables"] == {"DB_URL": "(hidden)", "LOG": "(hidden)"}
    assert props["UserData"] == "(hidden)" and body["properties_read_at"]
    header = props["Origins"]["Items"][0]["CustomHeaders"]["Items"][0]
    assert header == {"HeaderName": "X-Origin-Key", "HeaderValue": "(hidden)"}
    assert body["resource"]["ownership"]["status"] == "elsewhere"
    for path in ("inventory", "inventory/lambda:function", "map", f"resources/{fn}"):
        assert SECRET not in (await infra.client.get(f"/api/infra/{path}")).text
    for db in (tmp_path / "infra").rglob("*.db*"):
        assert SECRET.encode() not in db.read_bytes(), db.name
    vm = rules.resource_id(ACCT, "i-web")
    assert (await infra.client.get(f"/api/infra/resources/{vm}")).json()["properties"] is None


async def test_admin_ports_rank_first_on_the_overview(infra):
    infra.readers["azure"].resources = ESTATE
    await infra.synced()
    needs = (await infra.client.get("/api/infra/overview")).json()["needs_look"]
    assert needs[0] == {"code": "open_admin_ports", "count": 1, "tone": "bad",
                        "text": "1 resource is open to the internet on admin ports",
                        "worst": "launch-wizard-3",
                        "resource_id": rules.resource_id(ACCT, "sg-wiz")}  # fmt: skip
    found = (await infra.client.get("/api/infra/search?look=open_admin_ports")).json()
    assert [r["name"] for g in found["groups"] for r in g["resources"]] == ["launch-wizard-3"]


async def test_an_omnikrux_environment_owns_what_it_adopted(infra):
    web = rules.resource_id(ACCT, "i-web")
    async with infra.app.state.sessionmaker() as session:
        await session.execute(insert(Environment), [{
            "id": "env-1", "service": "shop", "name": "prod", "protected": True,
            "account_ids": [ACCT], "definitions": [{"key": "web", "adopted_from": web}],
            "created_at": NOW}])  # fmt: skip
        await session.commit()
    infra.readers["azure"].resources = ESTATE
    await infra.synced()
    row = (await infra.client.get("/api/infra/inventory/ec2:instance")).json()["rows"][0]
    assert row["ownership"]["status"] == "omnikrux"
    assert row["ownership"]["environment_id"] == "env-1"


async def test_coverage_scan_progress_and_map(infra):
    reader = infra.readers["azure"]
    reader.resources = ESTATE
    reader.coverage = [
        {"service": "ec2", "region": "eu-west-1", "status": "read", "count": 3,
         "action": None, "message": None},
        {"service": "lambda", "region": "eu-west-1", "status": "denied", "count": 0,
         "action": "lambda:ListFunctions", "message": None},
    ]  # fmt: skip
    reader.gate = asyncio.Event()
    started = await infra.client.post("/api/infra/refresh", json={})
    assert started.status_code == 202
    for _ in range(200):
        live = (await infra.client.get("/api/infra/scan")).json()
        if live["steps"]:
            break
        await asyncio.sleep(0.01)
    assert live["running"] is True and {s["status"] for s in live["steps"]} == {"reading"}
    reader.gate.set()
    await infra.settle()
    done = (await infra.client.get(f"/api/infra/scan?account={ACCT}")).json()
    assert done["running"] is False and done["finished_at"]
    assert {(s["service"], s["status"], s["count"]) for s in done["steps"]} == {
        ("ec2", "done", 3), ("lambda", "done", 0)}  # fmt: skip
    cov = (await infra.client.get("/api/infra/coverage")).json()["accounts"][0]
    assert cov["next_scan_at"] == (NOW + timedelta(minutes=15)).isoformat()
    assert cov["services"][1] == reader.coverage[1]
    infra.app.state.syncer.scans.clear()  # as after a restart: the last scan from coverage
    kept = (await infra.client.get("/api/infra/scan")).json()
    assert [s["status"] for s in kept["steps"]] == ["done", "denied"]
    world = (await infra.client.get("/api/infra/map")).json()
    assert {k: [t["name"] for t in v] for k, v in world["fog"].items()} == {
        "cloud_made": ["vol-root"], "elsewhere": ["pay"], "no_service": ["etl", "launch-wizard-3"]}  # fmt: skip
    assert set(world["fog"]["cloud_made"][0]) == set(
        shop_tile := world["territories"][0]["tiles"][0]
    )
    assert shop_tile["name"] == "web"
    assert world["regions"] == ["eu-west-1"]
    shop = world["territories"][0]
    assert (shop["service"], shop["env"], shop["protected"]) == ("shop", "prod", True)
    assert [t["name"] for t in shop["tiles"]] == ["web"]


async def test_a_failed_read_keeps_what_it_saw_before(infra):
    reader = infra.readers["azure"]
    table = aws("arn:dynamodb:table/orders", "dynamodb:table", "orders")
    reader.resources = [*ESTATE, table]
    await infra.synced()
    reader.resources, reader.unread = ESTATE, {("dynamodb", "eu-west-1")}
    infra.app.state.clock = lambda: NOW + timedelta(hours=1)
    await infra.synced()
    kept = (await infra.client.get("/api/infra/inventory/dynamodb:table")).json()
    assert [r["name"] for r in kept["rows"]] == ["orders"]
    # kept rows carry the time they were last read, so the screens warn
    assert kept["read_at"] == NOW.isoformat()
    fresh = (await infra.client.get("/api/infra/inventory/ec2:instance")).json()
    assert fresh["read_at"] == (NOW + timedelta(hours=1)).isoformat()
    for path in ("inventory", "map"):
        assert (await infra.client.get(f"/api/infra/{path}")).json()["read_at"] == NOW.isoformat()
    changes = (await infra.client.get("/api/infra/overview")).json()["changes"]
    assert "orders" not in str(changes)
    reader.unread = set()
    await infra.synced()
    assert (await infra.client.get("/api/infra/inventory/dynamodb:table")).json()["total"] == 0
    assert "orders" in str((await infra.client.get("/api/infra/overview")).json()["changes"])


async def test_a_region_filter_counts_what_it_leaves_out_for_having_no_region(infra):
    bucket = Found("assets", "assets", "s3:bucket", None, "123", None, None, {})
    peer = aws("pcx-1", "ec2:vpc-peering-connection", "to-shared", kind="network")
    zone = Found("z1", "shop.example", "cf:zone", None, "123", "global", None, {})
    infra.readers["azure"].resources = [bucket, peer, zone]
    await infra.synced()
    body = (await infra.client.get("/api/infra/inventory?region=eu-west-1")).json()
    assert body["left_out"] == {"s3:bucket": 1, "cf:zone": 1}
    at_global = (await infra.client.get("/api/infra/inventory?region=global")).json()
    assert at_global["left_out"] == {"s3:bucket": 1}
    networking = next(c for c in body["categories"] if c["name"] == "Networking")
    assert [t["label"] for t in networking["types"]] == ["Peering"]
    assert (await infra.client.get("/api/infra/inventory")).json()["left_out"] == {}


@pytest.mark.parametrize("lost,region", [
    ({"unread_regions": {"eu-west-1"}}, "eu-west-1"),
    ({"unread_regions": {"eu-west-1"}}, None),
    ({"only_read": frozenset({"ec2:instance"}), "regions": [{"region": "eu-west-1"}]}, "eu-west-1"),
    ({"only_read": frozenset({"glue:job"}), "regions": [{"region": "eu-west-1"}]}, "ap-south-1"),
])  # fmt: skip
async def test_a_lost_region_or_search_keeps_its_rows(infra, lost, region):
    reader = infra.readers["azure"]
    job = aws("arn:glue:job/nightly", "glue:job", "nightly")
    job.region = region
    reader.resources = [*ESTATE, job]
    await infra.synced()
    reader.resources = ESTATE
    for key, value in lost.items():
        setattr(reader, key, value)
    await infra.synced()
    kept = (await infra.client.get("/api/infra/inventory/glue:job")).json()
    assert "nightly" in [r["name"] for r in kept["rows"]]
    changes = (await infra.client.get("/api/infra/overview")).json()["changes"]
    assert "nightly" not in str(changes)


@pytest.mark.parametrize("hours,public", [(1, True), (25, None)])
async def test_a_buckets_public_answer_is_dropped_after_a_day(infra, hours, public):
    bucket = Found("arn:aws:s3:::assets", "assets", "s3:bucket", "bucket", "123", None, None, {})
    infra.readers["azure"].resources = [bucket]
    await infra.synced()
    rid = rules.resource_id("az1", bucket.native_id)
    opened = await infra.client.get(f"/api/infra/resources/{rid}/detail")
    assert opened.status_code == 200, opened.text
    infra.app.state.clock = lambda: NOW + timedelta(hours=hours)
    await infra.synced()
    async with infra.app.state.sessionmaker() as session:
        assert (await session.get(Resource, rid)).facts.get("public") is public
