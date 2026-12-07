from datetime import UTC, datetime

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers import aws
from omnikrux.infra.providers.base import Stored, backoff
from tests.infra.test_providers_fakes import make_ctx

CREDS = {
    "access_key_id": "k",
    "secret_access_key": "s",
    "session_token": "t",
    "regions": ["eu-west-1"],
}
ARN = "arn:aws:ec2:eu-west-1:123456789012:instance/i-1"
DENIED = CloudError("no", status=403)


def reads(over=None):
    base = {
        ("route53", "list_hosted_zones"): {
            "HostedZones": [{"Id": "/hostedzone/Z1", "Name": "a.com."}]
        },
        ("resource-explorer-2", "list_resources"): {"Resources": []},
    }
    return {**base, **(over or {})}


async def test_direct_reads_map_kinds_states_facts():
    when = datetime(2026, 1, 1, tzinfo=UTC)
    instance = {"InstanceId": "i-1", "State": {"Name": "running"}, "LaunchTime": when,
                "PrivateIpAddress": "10.0.0.4", "Tags": [{"Key": "Name", "Value": "web"}],
                "BlockDeviceMappings": [{}, {}]}  # fmt: skip
    ctx = make_ctx(CREDS, aws=reads({
        ("ec2", "describe_instances"): {"Reservations": [{"Instances": [instance]}]},
        ("acm", "list_certificates"): {"CertificateSummaryList": [
            {"CertificateArn": "arn:acm", "DomainName": "a.com", "NotAfter": when}]},
        ("rds", "describe_db_instances"): {"DBInstances": [
            {"DBInstanceArn": "arn:rds", "DBInstanceIdentifier": "db1", "DBInstanceStatus": "Available"}]},
        ("eks", "list_clusters"): {"clusters": ["k1"]},
        ("eks", "describe_cluster"): {"cluster": {"arn": "arn:eks", "status": "ACTIVE"}},
        ("resource-explorer-2", "list_resources"): {"Resources": [
            {"Arn": ARN, "ResourceType": "ec2:instance", "Region": "eu-west-1"},
            {"Arn": "arn:aws:s3:::logs", "ResourceType": "s3:bucket", "Region": "eu-west-1",
             "Properties": [{"Name": "tags", "Data": [{"Key": "Name", "Value": "Logs"}]}]},
            {"Arn": "arn:aws:lambda:eu-west-1:1:function:f", "ResourceType": "lambda:function"}]},
    }))  # fmt: skip
    got = await aws.collect(ctx)
    by = {r.native_id: r for r in got.resources}
    assert by[ARN].kind == "vm" and by[ARN].state == "running" and by[ARN].name == "web"
    assert by[ARN].facts == {"disks": 2} and by[ARN].ips == ["10.0.0.4"]
    assert by["arn:rds"].state == "available" and by["arn:eks"].kind == "kubernetes"
    assert by["arn:acm"].facts["expires"].startswith("2026-01-01")
    assert by["arn:aws:route53:::hostedzone/Z1"].kind == "dns"
    assert by["arn:aws:s3:::logs"].name == "Logs" and by["arn:aws:s3:::logs"].kind == "bucket"
    assert by["arn:aws:lambda:eu-west-1:1:function:f"].kind is None
    assert sum(r.native_id == ARN for r in got.resources) == 1  # not read twice
    assert got.scopes == 1 and not got.notices and not got.problems


async def test_paging_follows_next_token():
    def page(region, **params):
        if params.get("NextToken") == "t2":
            return {"Reservations": [{"Instances": [{"InstanceId": "i-2"}]}]}
        return {"Reservations": [{"Instances": [{"InstanceId": "i-1"}]}], "NextToken": "t2"}

    got = await aws.collect(make_ctx(CREDS, aws=reads({("ec2", "describe_instances"): page})))
    assert sorted(r.name for r in got.resources if r.kind == "vm") == ["i-1", "i-2"]


async def test_resource_explorer_off_notice_and_bucket_fallback():
    ctx = make_ctx(CREDS, aws=reads({
        ("resource-explorer-2", "list_resources"): CloudError("off", status=404),
        ("s3", "list_buckets"): {"Buckets": [{"Name": "logs"}]},
    }))  # fmt: skip
    got = await aws.collect(ctx)
    assert [n.code for n in got.notices] == ["search_off"]
    assert [r.native_id for r in got.resources if r.kind == "bucket"] == ["arn:aws:s3:::logs"]


async def test_one_region_denied_is_a_problem_all_denied_raises():
    two = {**CREDS, "regions": ["eu-west-1", "us-east-1"]}

    def second_denied(region, **_):
        return DENIED if region == "us-east-1" else {"Vpcs": [{"VpcId": "vpc-1"}]}

    got = await aws.collect(make_ctx(two, aws=reads({("ec2", "describe_vpcs"): second_denied})))
    assert got.problems == ["Region us-east-1: grant read access (ReadOnlyAccess) in us-east-1."]
    assert [r.name for r in got.resources if r.kind == "network"] == ["vpc-1"]
    with pytest.raises(CloudError):
        await aws.collect(make_ctx(two, aws=reads({("ec2", "describe_vpcs"): DENIED})))


async def test_security_group_detail_has_firewall_rules():
    group = {"GroupName": "web", "VpcId": "vpc-1", "IpPermissions": [
        {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}],
        "IpPermissionsEgress": [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]}  # fmt: skip
    ctx = make_ctx(CREDS, aws={("ec2", "describe_security_groups"): {"SecurityGroups": [group]}})
    got = await aws.detail(ctx, Stored("arn:aws:ec2:eu-west-1:1:security-group/sg-1", "web",
                                       "ec2:security-group", "firewall", "1", "eu-west-1"))  # fmt: skip
    assert got.sections[0]["rows"] == [["In", "Allow TCP 443 from 0.0.0.0/0"],
                                       ["Out", "Allow all to 0.0.0.0/0"]]  # fmt: skip
    assert ("VPC", "vpc-1") in got.fields


async def test_bucket_detail_public_from_policy_status():
    ctx = make_ctx(CREDS, aws={
        ("s3", "get_bucket_location"): {"LocationConstraint": None},
        ("s3", "get_public_access_block"): CloudError("none", status=404),
        ("s3", "get_bucket_policy_status"): {"PolicyStatus": {"IsPublic": True}},
    })  # fmt: skip
    got = await aws.detail(
        ctx, Stored("arn:aws:s3:::logs", "logs", "s3:bucket", "bucket", "1", None)
    )
    assert got.facts == {"public": True} and ("Region", "us-east-1") in got.fields


async def test_backoff_retries_throttling_then_succeeds():
    ctx = make_ctx(CREDS)
    answers = [CloudError("slow", status=429), CloudError("slow", status=503), "ok"]

    async def call():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    assert await backoff(ctx, call) == "ok"
    assert ctx.waits == [2.0, 5.0]
