"""Review fixes in scanning and the reads built on it."""

from datetime import timedelta

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra import rules
from omnikrux.infra.hub import HubCloud
from omnikrux.infra.net import DENY, THE_INTERNET, Rule, check
from omnikrux.infra.providers import aws, azure
from omnikrux.infra.providers.base import Found
from tests.infra.conftest import NOW
from tests.infra.test_net import sg, vm
from tests.infra.test_providers_aws import CREDS
from tests.infra.test_providers_azure import CREDS as AZ_CREDS
from tests.infra.test_providers_azure import GRAPH, SUBS, access, subs
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

DOWN = CloudError("Couldn't reach the cloud.")


class _Down(dict):
    def get(self, key, default=None):
        return DOWN


async def test_a_scan_that_reads_nothing_fails_instead_of_finding_nothing():
    with pytest.raises(CloudError) as caught:
        await aws.collect(make_ctx(CREDS, aws=_Down(non_empty=1)))  # make_ctx drops an empty dict
    assert caught.value.message.startswith("Nothing could be read from AWS.")
    assert {c["status"] for c in caught.value.coverage} == {"failed"}
    http = FakeHttp(access("s1") | {SUBS: subs(("s1", "Enabled")), GRAPH: DOWN})
    with pytest.raises(CloudError) as caught:
        await azure.collect(make_ctx(AZ_CREDS, http))
    assert caught.value.message.startswith("Nothing could be read from Azure.")
    assert caught.value.coverage


async def test_a_snapshot_is_not_code_and_a_listed_bucket_has_its_region():
    ctx = make_ctx(CREDS, aws={
        ("ec2", "describe_snapshots"): {"Snapshots": [{"SnapshotId": "snap-1"}]},
        ("resource-explorer-2", "list_resources"): CloudError("off", status=404),
        ("s3", "list_buckets"): {"Buckets": [{"Name": "logs", "BucketRegion": "eu-west-1"}]},
    })  # fmt: skip
    got = await aws.collect(ctx)
    by = {r.type: r for r in got.resources}
    assert by["ec2:snapshot"].ownership == "cloud_made"
    assert by["s3:bucket"].region == "eu-west-1"
    search = next(c for c in got.coverage if c["service"] == "resource-explorer-2")
    assert search["status"] == "not_enabled" and "Resource Explorer is off" in search["message"]


def test_a_blocked_sentence_keeps_a_resource_name_as_it_is():
    rule = Rule("r", DENY, "tcp", (443, 443), ["0.0.0.0/0"])
    a, b = vm("web", "10.0.1.5/32", sg("a")), vm("db", "10.0.2.5/32", sg("b", rule))
    assert check([a], [b], "tcp", 22).sentence.startswith("web can't reach db")
    assert check([THE_INTERNET], [b], "tcp", 22).sentence.startswith("The internet")


async def test_lent_keys_go_when_the_account_is_added_again():
    answers = [[{"id": "a", "added_at": "1"}], [{"id": "a", "added_at": "2"}]]
    cloud = HubCloud(None, lambda: NOW)

    async def call(method, path, body=None):
        return answers.pop(0)

    cloud._call = call
    await cloud.accounts()
    cloud._cache["a"] = ({}, NOW + timedelta(hours=1))
    await cloud.accounts(fresh=True)
    assert cloud._cache == {}


def item(native_id, type_, region="eu-west-1", **extra) -> Found:
    return Found(native_id, native_id, type_, extra.pop("kind", None), "123", region,
                 "running", extra.pop("tags", {}), **extra)  # fmt: skip


async def test_resource_search_coverage_and_overview_reads(infra):
    expiry = [(NOW + timedelta(days=d)).isoformat() for d in (9, 2)]
    reader = infra.readers["azure"]
    reader.resources = [
        item("i-1", "ec2:instance", kind="vm", props={"SubnetId": "subnet-0abc",
             "BlockDeviceMappings": [{"Ebs": {"VolumeId": "vol-0abc1234"}}]}),
        item("subnet-0abc", "ec2:subnet"),
        item("vol-0abc1234", "ec2:volume", kind="disk", props={"Attachments": [{"InstanceId": "i-1"}]}),
        item("sg-1", "ec2:security-group", kind="firewall", facts={"open_ports": [22, 3389]}),
        item("late", "acm:certificate", kind="certificate", facts={"expires": expiry[0]},
             tags={"service": "a"}),
        item("soon", "acm:certificate", kind="certificate", facts={"expires": expiry[1]},
             tags={"service": "b"}),
        item("default-vpc", "ec2:vpc", "us-east-2", kind="network", ownership="cloud_made"),
        item("logs", "s3:bucket", kind="bucket"),
    ]  # fmt: skip
    await infra.synced()

    async def get(path):
        return (await infra.client.get(f"/api/infra/{path}")).json()

    web = (await get(f"resources/{rules.resource_id('az1', 'i-1')}"))["resource"]
    assert web["native_id"] == "i-1"
    assert [(r["name"], r["relation"]) for r in web["related"]] == [
        ("subnet-0abc", "uses"),
        ("vol-0abc1234", "uses"),
    ]  # each names the other: listed once
    subnet = (await get(f"resources/{rules.resource_id('az1', 'subnet-0abc')}"))["resource"]
    assert [(r["name"], r["relation"]) for r in subnet["related"]] == [("i-1", "used_by")]
    ports = (await get("search?look=open_admin_ports"))["groups"][0]["resources"][0]
    assert ports["reason"] == "Open to the internet: port 22, 3389"
    certs = (await get("search?look=certs_expiring"))["groups"]
    assert [g["resources"][0]["name"] for g in certs] == ["soon", "late"]
    made = (await get("inventory/ec2:vpc"))["rows"][0]
    assert "no_owner" not in made["looks"]
    bucket = (await get("inventory/s3:bucket"))["rows"][0]["cells"]
    assert bucket["region"] == "eu-west-1" and bucket["public"] == "Not read yet, open the bucket"
    assert "us-east-2" in (await get("map"))["regions"]
    assert (await get("coverage"))["accounts"][0]["tried_at"] == NOW.isoformat()
    assert (await get("overview"))["disappeared"] == 0
    reader.resources = reader.resources[:1]
    infra.app.state.clock = lambda: NOW + timedelta(minutes=1)
    await infra.synced()
    assert (await get("overview"))["disappeared"] == 7


async def test_the_overview_follows_the_account_list_at_once(infra):
    infra.app.state.sync_loop = True
    first = (await infra.client.get("/api/infra/overview")).json()
    assert first["accounts"][0]["state"] == "syncing"  # without waiting for the loop
    await infra.settle()
    infra.hub.accounts = []
    assert (await infra.client.get("/api/infra/overview")).json()["accounts"] == []
