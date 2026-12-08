"""Cloud against moto, a fake AWS on this machine: the real reader, and with `tofu` around
(OMNIKRUX_TOFU or PATH) a real plan, apply, delete and the final snapshot cleanup. `tofu init`
fetches the AWS provider from the OpenTofu registry."""

import asyncio
import json
import os
import shutil
import threading
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import pytest_asyncio

from omnikrux.cloud.aws import AwsKeys, _call
from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra import snapshots
from tests.infra import estate
from tests.infra.conftest import served

moto_server = pytest.importorskip("moto.server")
pytestmark = pytest.mark.moto

REGION = "us-east-1"
KEYS = {"access_key_id": "testing", "secret_access_key": "testing"}


@pytest.fixture
def moto_urls(tmp_path, monkeypatch):
    # no public AMIs (and their 1,366 snapshots): the reader lists the account's own only
    (tmp_path / "amis.json").write_text("[]")
    monkeypatch.setenv("MOTO_AMIS_PATH", str(tmp_path / "amis.json"))
    server = moto_server.ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    url = f"http://{host}:{port}"
    urls = {n: url for n in vars(CloudEndpoints()) if n.startswith("aws_")}
    # moto has no Resource Explorer and answers 500; a path it answers 404 reads as "off"
    urls["aws_resource_explorer_2"] = f"{url}/moto-api/off"
    yield urls
    server.stop()


@pytest.fixture
def fake_aws(moto_urls):
    return json.dumps(moto_urls)


@asynccontextmanager
async def aws_app(tmp_path, endpoints: str):
    async with served(tmp_path, None, cloud_endpoints=endpoints) as it:
        it.hub.accounts = [
            {"id": "aws1", "provider": "aws", "name": "Fake AWS", "scope": "123456789012"}
        ]
        it.hub.lend["aws1"] = KEYS | {
            "kind": "aws",
            "regions": [REGION],
            "expires_at": "2099-01-01T00:00:00+00:00",
        }
        it.offset = timedelta()
        it.app.state.clock = lambda: datetime.now(UTC) + it.offset
        it.app.state.sleep = lambda s: asyncio.sleep(min(s, 0.1))  # no ten minute delete wait
        yield it


@pytest_asyncio.fixture
async def cloud(tmp_path, fake_aws):
    async with aws_app(tmp_path, fake_aws) as it:
        yield it


def aws(cloud, service, operation, **params):
    endpoints, keys = cloud.app.state.endpoints, AwsKeys(*KEYS.values(), None)
    return _call(service, operation, "check", REGION, endpoints, keys, **params)


async def read(cloud, path: str) -> dict:
    answer = await cloud.client.get(f"/api/infra{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def synced_types(cloud) -> set[str]:
    await cloud.synced(seconds=120)  # a real read, slow on a busy machine
    account = (await read(cloud, "/overview"))["accounts"][0]
    assert account["state"] == "ok", account
    found = await read(cloud, "/search?limit=1000")
    return {r["type"] for group in found["groups"] for r in group["resources"]}


async def test_the_aws_reader_reads_the_fake(cloud):
    assert {"ec2:vpc", "ec2:subnet", "ec2:security-group"} <= await synced_types(cloud)


async def ran(cloud, plan_id: str, *until: str) -> dict:
    for _ in range(3000):
        plan = await read(cloud, f"/plans/{plan_id}")
        if plan["status"] in (*until, "failed"):
            assert plan["status"] != "failed", (plan["error"], plan_id)
            return plan
        await asyncio.sleep(0.2)
    raise AssertionError(f"the plan stayed {plan['status']}")


async def plan_and_apply(cloud, environment_id: str, definitions: list[dict]) -> dict:
    url = f"/api/infra/environments/{environment_id}"
    saved = await cloud.client.put(f"{url}/definitions", json={"definitions": definitions})
    assert saved.status_code == 200 and not saved.json()["problems"], saved.text
    made = await cloud.client.post(f"{url}/plans")
    assert made.status_code == 201, made.text
    plan = await ran(cloud, made.json()["id"], "ready")
    started = await cloud.client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert started.status_code == 200, started.text
    return await ran(cloud, plan["id"], "applied")


def definition(key: str, type_: str, core: dict, links: list | None = None) -> dict:
    return {"key": key, "type": type_, "provider": "aws", "account_id": "aws1", "region": REGION,
            "core": core, "links": links or []}  # fmt: skip


async def test_plan_apply_delete_and_the_final_snapshot_cleanup(cloud):
    tofu = os.environ.get("OMNIKRUX_TOFU") or shutil.which("tofu")
    if not tofu:
        pytest.skip("OpenTofu isn't installed")
    cloud.app.state.runs.tofu = tofu
    await cloud.synced(seconds=120)  # a real read, slow on a busy machine
    made = await cloud.client.post(
        "/api/infra/environments",
        json={"service": "shop", "name": "try", "account_id": "aws1", "region": REGION},
    )
    assert made.status_code == 201, made.text
    environment = made.json()["id"]
    subnets = [{"name": n, "cidr": f"10.20.{i}.0/24"} for i, n in enumerate(("a", "b"))]
    network = definition("net", "network", {"cidr": "10.20.0.0/16", "subnets": subnets})
    database = definition(
        "orders-db",
        "database",
        {"engine": "postgres", "version": "16", "size": "db.t4g.micro", "storage_gb": 20},
        [{"to": "net", "kind": "network"}],
    )
    disk = definition("data", "disk", {"size_gb": 8, "disk_type": "gp3"})

    await plan_and_apply(cloud, environment, [network, database, disk])
    assert {"rds:db", "ec2:volume", "ec2:vpc"} <= await synced_types(cloud)
    ours = [{"Name": "tag:Name", "Values": ["shop-try-data"]}]
    volume = aws(cloud, "ec2", "describe_volumes", Filters=ours)["Volumes"][0]["VolumeId"]
    await plan_and_apply(cloud, environment, [network])

    kept = (await read(cloud, f"/environments/{environment}"))["snapshots"]
    assert len(kept) == 2, kept
    assert aws(cloud, "rds", "describe_db_snapshots", SnapshotType="manual")["DBSnapshots"]
    own = {"Filters": [{"Name": "volume-id", "Values": [volume]}]}  # moto preloads others
    assert aws(cloud, "ec2", "describe_snapshots", **own)["Snapshots"]

    await snapshots.tick(cloud.app.state)  # finds and tags them
    cloud.offset += timedelta(days=8)
    await snapshots.tick(cloud.app.state)
    assert not aws(cloud, "rds", "describe_db_snapshots", SnapshotType="manual")["DBSnapshots"]
    assert not aws(cloud, "ec2", "describe_snapshots", **own)["Snapshots"]
    left = (await read(cloud, f"/environments/{environment}"))["snapshots"]
    assert {row["status"] for row in left} == {"removed"}, left


class _Refuse(BaseHTTPRequestHandler):
    """AWS saying no to every call, the way a JSON service does."""

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps({"__type": "AccessDeniedException", "message": "not allowed"}).encode()
        self.send_response(403)
        self.send_header("Content-Type", "application/x-amz-json-1.1")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def refusing():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


async def rows(cloud, type_: str, q: str = "") -> list[dict]:
    return (await read(cloud, f"/inventory/{type_}?limit=500&q={q}"))["rows"]


async def test_a_seeded_estate_is_read_whole(tmp_path, moto_urls, refusing):
    made = await asyncio.to_thread(estate.seed, moto_urls["aws_ec2"], 600)
    del made["kms:key"]  # KMS refuses below
    async with aws_app(tmp_path, json.dumps(moto_urls | {"aws_kms": refusing})) as cloud:
        await cloud.synced(seconds=300)
        inventory = await read(cloud, "/inventory")
        counts = {t["type"]: t["count"] for c in inventory["categories"] for t in c["types"]}
        assert len(counts) >= 40, sorted(counts)
        assert {t: counts.get(t) for t in made} == dict(made)
        steps = (await read(cloud, "/scan"))["steps"]
        assert {"service": "ec2", "region": REGION, "status": "done"} in [
            {k: s[k] for k in ("service", "region", "status")} for s in steps
        ]
        assert sum(s["count"] or 0 for s in steps) == inventory["totals"]["resources"]
        search = [s["status"] for s in steps if s["service"] == "resource-explorer-2"]
        assert search == ["not_enabled"]  # as coverage says

        # what AWS fills in by default reaches the cells
        cells = {t: (await rows(cloud, t))[0]["cells"] for t in (
            "eks:cluster", "elasticloadbalancing:loadbalancer", "rds:db")}  # fmt: skip
        assert cells["eks:cluster"]["endpoint"] == "public"
        lb = cells["elasticloadbalancing:loadbalancer"]
        assert (lb["scheme"], lb["listeners"]) == ("internet-facing", "HTTP:80")
        assert cells["rds:db"]["public"] is False
        # moto has no CloudTrail LookupEvents: the Changes tab says so instead of failing
        db = (await rows(cloud, "rds:db"))[0]
        changes = await cloud.client.get(f"/api/infra/resources/{db['id']}/changes")
        assert changes.status_code == 200 and changes.json()["error"]["code"] == "cloud_error"

        # what AWS made, with its parent
        nodes = [r for r in await rows(cloud, "ec2:instance")
                 if r["ownership"]["reason"] == "Made by EKS node group workers."]  # fmt: skip
        assert len(nodes) == 5 and all(r["ownership"]["parent_id"] for r in nodes)
        assert nodes[0]["ownership"]["status"] == "cloud_made"
        assert nodes[0]["cells"]["instance_type"] == "t3.large"
        roots = [r for r in await rows(cloud, "ec2:volume")
                 if r["ownership"]["reason"].startswith("Root disk of instance")]  # fmt: skip
        assert roots and all(r["ownership"]["parent_id"] for r in roots)
        linked = await rows(cloud, "iam:role", "AWSServiceRoleForAutoScaling")
        assert linked[0]["ownership"]["status"] == "cloud_made"
        legacy = (await rows(cloud, "sqs:queue", "acme-legacy-jobs"))[0]["ownership"]
        assert legacy["status"] == "elsewhere" and "CloudFormation" in legacy["reason"]
        state = (await rows(cloud, "s3:bucket", "acme-terraform-state"))[0]["ownership"]
        assert state["status"] == "elsewhere"

        # launch-wizard-3, open on SSH and RDP, leads the list
        needs = (await read(cloud, "/overview"))["needs_look"]
        assert needs[0]["code"] == "open_admin_ports" and needs[0]["tone"] == "bad"
        wizard = (await rows(cloud, "ec2:security-group", "launch-wizard-3"))[0]
        assert {"code": "open_admin_ports", "text": "Open to the internet on admin ports",
                "tone": "bad"} in wizard["looks"]  # fmt: skip
        assert wizard["cells"]["open_to_internet"] == "22, 3389"

        # raw properties, with the secrets hidden everywhere
        fn = (await rows(cloud, "lambda:function", "acme-payments-webhook"))[0]
        props = (await read(cloud, f"/resources/{fn['id']}"))["properties"]
        assert props["FunctionName"] == "acme-payments-webhook"
        assert props["Environment"]["Variables"] == {"DB_URL": "(hidden)"}  # a password key goes
        shown = [await cloud.client.get("/api/infra/inventory")]
        for type_ in ("lambda:function", "ecs:task-definition", "secretsmanager:secret",
                      "rds:db", "rds:cluster"):  # fmt: skip
            for row in await rows(cloud, type_):
                shown.append(await cloud.client.get(f"/api/infra/resources/{row['id']}"))
        assert len(shown) > 10 and all(estate.SECRET not in r.text for r in shown)
        for db in (tmp_path / "infra").rglob("*.db*"):
            assert estate.SECRET.encode() not in db.read_bytes(), db.name

        # coverage names what AWS refused
        coverage = (await read(cloud, "/coverage"))["accounts"][0]
        assert coverage["next_scan_at"]
        kms = [s for s in coverage["services"] if s["service"] == "kms"]
        assert kms[0]["status"] == "denied" and kms[0]["action"] == "kms:ListKeys", kms
        search = [s for s in coverage["services"] if s["service"] == "resource-explorer-2"]
        assert search[0]["status"] == "not_enabled"


@pytest.mark.skipif(not os.environ.get("OMNIKRUX_ESTATE_5000"),
                    reason="set OMNIKRUX_ESTATE_5000=1 to time a 5,000 resource scan")  # fmt: skip
async def test_a_5000_resource_scan_time(tmp_path, moto_urls, capsys):
    made = await asyncio.to_thread(estate.seed, moto_urls["aws_ec2"], 5000)
    async with aws_app(tmp_path, json.dumps(moto_urls)) as cloud:
        started = time.monotonic()
        await cloud.synced(seconds=1800)
        took = time.monotonic() - started
        total = (await read(cloud, "/inventory"))["totals"]["resources"]
        with capsys.disabled():  # a miss is reported, not failed
            print(f"\nscanned {total} resources in {took:.0f} s (the target is 300 s)")
        assert total >= sum(made.values()) * 0.98  # per type counts: the 2,000 test


async def split_ready(cloud, seconds: float = 120) -> dict:
    answer = await cloud.client.post("/api/infra/split")
    assert answer.status_code == 202, answer.text
    await asyncio.wait_for(cloud.app.state.splitter.task, seconds)
    got = await read(cloud, "/split")
    assert got["status"] == "ready", got
    return got


async def test_the_seeded_estate_splits_into_states(tmp_path, moto_urls):
    await asyncio.to_thread(estate.seed, moto_urls["aws_ec2"], 600)
    async with aws_app(tmp_path, json.dumps(moto_urls)) as cloud:
        await cloud.synced(seconds=300)
        got = await split_ready(cloud)
        states = got["states"]
        assert {s["kind"] for s in states} == {"service", "foundation"}
        names = {s["name"] for s in states}
        assert {"foundation-network", "foundation-identity", "foundation-dns"} <= names
        assert all(s["reasons"] and s["count"] and s["regions"] for s in states)
        code = (await read(cloud, "/overview"))["code"]
        held = sum(s["count"] for s in states) + got["no_clear_home"] + got["left_out"]
        assert held == code["not_yet"] + code["in_code"] and code["cloud_made"] > 0
        done = await cloud.client.post("/api/infra/split/accept", json={"all": True})
        assert done.status_code == 200, done.text
        built = (await read(cloud, "/environments"))["environments"]
        assert len(built) == len(states)


@pytest.mark.skipif(not os.environ.get("OMNIKRUX_ESTATE_5000"),
                    reason="set OMNIKRUX_ESTATE_5000=1 to time a 5,000 resource split")  # fmt: skip
async def test_a_5000_resource_split_time(tmp_path, moto_urls, capsys):
    await asyncio.to_thread(estate.seed, moto_urls["aws_ec2"], 5000)
    async with aws_app(tmp_path, json.dumps(moto_urls)) as cloud:
        await cloud.synced(seconds=1800)
        started = time.monotonic()
        got = await split_ready(cloud, 600)
        took = time.monotonic() - started
        with capsys.disabled():
            print(f"\nsplit into {len(got['states'])} states in {took:.1f} s (the target is 60 s)")
        assert took < 60
