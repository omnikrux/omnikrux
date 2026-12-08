"""Discovery: inventory, typed rows, ownership, redacted properties, coverage, scan and map."""

import asyncio
from datetime import timedelta

from sqlalchemy import insert

from omnikrux.infra import rules
from omnikrux.infra.models import Environment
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
               "LOG": f"postgres://app:{SECRET}@db/x"}}, "UserData": SECRET}),
    aws("sg-wiz", "ec2:security-group", "launch-wizard-3", kind="firewall",
        facts={"open_ports": [22, 3389]}, cells={"open_to_internet": "22, 3389"}),
    aws("arn:glue:job/etl", "glue:job", "etl"),
]  # fmt: skip


async def test_inventory_groups_types_by_category_with_ownership(infra):
    infra.readers["azure"].resources = ESTATE
    await infra.synced()
    body = (await infra.client.get("/api/infra/inventory")).json()
    assert body["totals"] == {"resources": 5, "types": 5, "ownership": {
        "codable": 3, "cloud_made": 1, "elsewhere": 1, "omnikrux": 0}}  # fmt: skip
    cats = {c["name"]: c["types"] for c in body["categories"]}
    assert [t["type"] for t in cats["Other"]] == ["glue:job"]  # unknown, never dropped
    assert cats["Other"][0]["label"] == "glue:job"
    assert cats["Compute"][0] | {} == {"type": "ec2:instance", "label": "EC2 instances",
                                       "count": 1, "problems": 0, "typed": True}  # fmt: skip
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
    generic = (await infra.client.get("/api/infra/inventory/glue:job")).json()
    assert [c["key"] for c in generic["columns"]] == ["name", "native_id", "region", "account",
                                                      "tags", "created", "state"]  # fmt: skip
    infra.readers["azure"].resources = [aws(f"q-{n}", "sqs:queue") for n in range(5)]
    await infra.synced()
    page = (await infra.client.get("/api/infra/inventory/sqs:queue?limit=2")).json()
    assert page["total"] == 5 and page["next"] == "2" and len(page["rows"]) == 2
    last = (await infra.client.get("/api/infra/inventory/sqs:queue?limit=2&cursor=4")).json()
    assert last["next"] is None and [r["name"] for r in last["rows"]] == ["q-4"]
    bad = await infra.client.get("/api/infra/inventory/sqs:queue?cursor=x")
    assert bad.status_code == 422


async def test_a_secret_never_reaches_the_db_or_the_api(infra, tmp_path):
    infra.readers["azure"].resources = ESTATE
    await infra.synced()
    fn = rules.resource_id(ACCT, "fn-pay")
    body = (await infra.client.get(f"/api/infra/resources/{fn}")).json()
    props = body["properties"]
    assert props["Environment"]["Variables"] == {"DB_URL": "(hidden)", "LOG": "(hidden)"}
    assert props["UserData"] == "(hidden)" and body["properties_read_at"]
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
                        "text": "1 resource is open to the internet on admin ports"}  # fmt: skip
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
    assert world["fog"] == {"cloud_made": 1, "elsewhere": 1, "no_service": 2}
    assert world["regions"] == ["eu-west-1"]
    shop = world["territories"][0]
    assert (shop["service"], shop["env"], shop["protected"]) == ("shop", "prod", True)
    assert [t["name"] for t in shop["tiles"]] == ["web"]
