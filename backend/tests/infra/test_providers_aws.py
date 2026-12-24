import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers import aws
from omnikrux.infra.providers.base import Stored, backoff, fields_from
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
                "BlockDeviceMappings": [{}, {}], "Platform": "windows",
                "PlatformDetails": "Windows"}  # fmt: skip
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
    assert by[ARN].facts == {"disks": 2, "os": "windows", "os_detail": "Windows"} and by[
        ARN
    ].ips == ["10.0.0.4"]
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
    glue = "arn:aws:glue:eu-west-1:123456789012:job/etl"
    ctx = make_ctx(CREDS, aws=reads({
        ("resource-explorer-2", "list_resources"): CloudError("off", status=404),
        ("s3", "list_buckets"): {"Buckets": [{"Name": "logs"}]},
        ("resourcegroupstaggingapi", "get_resources"): {"ResourceTagMappingList": [
            {"ResourceARN": glue, "Tags": [{"Key": "team", "Value": "data"}]}]},
    }))  # fmt: skip
    last = {}
    ctx.step = lambda service, region, status, count: last.__setitem__(
        (service, region), (status, count)
    )
    got = await aws.collect(ctx)
    assert [n.code for n in got.notices] == ["search_off"]
    assert "only when they carry tags" in got.notices[0].message
    assert [r.native_id for r in got.resources if r.kind == "bucket"] == ["arn:aws:s3:::logs"]
    # the scan says what coverage says, and adds up to what was found, tag-only finds included
    assert last[("resource-explorer-2", "global")] == ("not_enabled", None)
    assert last[("tagging", "eu-west-1")] == ("done", 1)
    assert glue in {r.native_id for r in got.resources}
    assert sum(count or 0 for _, count in last.values()) == len(got.resources)


class _AllDenied(dict):
    """Every call refused in us-east-1 (or everywhere), answers from `base` elsewhere."""

    def __init__(self, base, everywhere=False):
        super().__init__(base)
        self.everywhere = everywhere

    def get(self, key, default=None):
        answer = super().get(key, default)

        def pick(region, **params):
            if self.everywhere or region == "us-east-1":
                return DENIED
            return answer(region, **params) if callable(answer) else answer

        return pick


async def test_one_region_denied_is_a_problem_all_denied_raises():
    two = {**CREDS, "regions": ["eu-west-1", "us-east-1"]}
    base = reads({("ec2", "describe_vpcs"): {"Vpcs": [{"VpcId": "vpc-1"}]}})
    got = await aws.collect(make_ctx(two, aws=_AllDenied(base)))
    assert got.problems == ["Region us-east-1: grant read access (ReadOnlyAccess) in us-east-1."]
    assert [r.name for r in got.resources if r.kind == "network"] == ["vpc-1"]
    with pytest.raises(CloudError):
        await aws.collect(make_ctx(two, aws=_AllDenied(base, everywhere=True)))


async def test_coverage_names_the_refused_action_and_steps_are_live():
    steps = []
    ctx = make_ctx(CREDS, aws=reads({
        ("lambda", "list_functions"): CloudError("no", status=400, code="AccessDeniedException"),
        ("sqs", "list_queues"): {"QueueUrls": ["https://sqs/123456789012/jobs"]},
        ("dynamodb", "list_tables"): CloudError("broken", status=500),
    }))  # fmt: skip
    ctx.step = lambda *a: steps.append(a)
    got = await aws.collect(ctx)
    cov = {(c["service"], c["region"]): c for c in got.coverage}
    assert cov[("lambda", "eu-west-1")]["status"] == "denied"
    assert cov[("lambda", "eu-west-1")]["action"] == "lambda:ListFunctions"
    assert cov[("sqs", "eu-west-1")] | {} == {"service": "sqs", "region": "eu-west-1",
        "status": "read", "count": 1, "action": None, "message": None}  # fmt: skip
    assert cov[("dynamodb", "eu-west-1")]["status"] == "failed"
    assert cov[("dynamodb", "eu-west-1")]["message"] == "broken"
    assert got.problems == [
        "AWS refused some reads: grant ReadOnlyAccess. Coverage names each action."
    ]
    assert ("sqs", "eu-west-1", "waiting", None) in steps and (
        "sqs",
        "eu-west-1",
        "done",
        1,
    ) in steps
    assert ("lambda", "eu-west-1", "denied", 0) in steps
    assert got.regions == [{"region": "eu-west-1", "enabled": True}]


async def test_region_not_turned_on_is_not_enabled():
    two = {**CREDS, "regions": ["eu-west-1", "ap-east-1"]}
    ctx = make_ctx(two, aws=reads({("ec2", "describe_regions"): {"Regions": [
        {"RegionName": "eu-west-1", "OptInStatus": "opt-in-not-required"},
        {"RegionName": "ap-east-1", "OptInStatus": "not-opted-in"}]}}))  # fmt: skip
    got = await aws.collect(ctx)
    assert {c["status"] for c in got.coverage if c["region"] == "ap-east-1"} == {"not_enabled"}
    assert got.regions[1] == {"region": "ap-east-1", "enabled": False} and not got.problems


async def test_ownership_parents_and_admin_ports():
    node = {"InstanceId": "i-n", "RootDeviceName": "/dev/xvda", "Tags": [
        {"Key": "eks:cluster-name", "Value": "platform-prod"},
        {"Key": "eks:nodegroup-name", "Value": "general"},
        {"Key": "aws:autoscaling:groupName", "Value": "eks-general-1"}]}  # fmt: skip
    wizard = {"GroupId": "sg-w", "GroupName": "launch-wizard-3", "IpPermissions": [
        {"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]},
        {"IpProtocol": "tcp", "FromPort": 3389, "ToPort": 3389,
         "Ipv6Ranges": [{"CidrIpv6": "::/0"}]},
        {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]}  # fmt: skip
    ctx = make_ctx(CREDS, aws=reads({
        ("ec2", "describe_instances"): {"Reservations": [{"Instances": [node]}]},
        ("ec2", "describe_volumes"): {"Volumes": [{"VolumeId": "vol-r", "Attachments": [
            {"InstanceId": "i-n", "Device": "/dev/xvda"}]}]},
        ("ec2", "describe_security_groups"): {"SecurityGroups": [wizard]},
        ("eks", "list_clusters"): {"clusters": ["platform-prod"]},
        ("eks", "describe_cluster"): {"cluster": {"name": "platform-prod", "arn": "arn:eks:c",
                                                  "version": "1.29"}},
        ("eks", "list_nodegroups"): {"nodegroups": ["general"]},
        ("eks", "describe_nodegroup"): {"nodegroup": {"nodegroupName": "general",
            "nodegroupArn": "arn:eks:ng", "instanceTypes": ["m5.large"],
            "scalingConfig": {"minSize": 1, "desiredSize": 3, "maxSize": 5}}},
        ("sns", "list_topics"): {"Topics": [{"TopicArn": "arn:aws:sns:eu-west-1:1:alerts"}]},
        ("resource-explorer-2", "list_resources"): {"Resources": [
            {"Arn": "arn:aws:sns:eu-west-1:1:alerts", "Properties": [{"Name": "tags", "Data": [
                {"Key": "aws:cloudformation:stack-name", "Value": "shop-alerts"}]}]}]},
    }))  # fmt: skip
    by = {r.native_id: r for r in (await aws.collect(ctx)).resources}
    vm = by["arn:aws:ec2:eu-west-1:123456789012:instance/i-n"]
    assert (vm.ownership, vm.parent) == ("cloud_made", "arn:eks:ng")
    disk = by["arn:aws:ec2:eu-west-1:123456789012:volume/vol-r"]
    assert (disk.ownership, disk.parent) == ("cloud_made", vm.native_id)
    topic = by["arn:aws:sns:eu-west-1:1:alerts"]
    assert topic.ownership == "elsewhere" and "shop-alerts" in topic.reason
    sg = by["arn:aws:ec2:eu-west-1:123456789012:security-group/sg-w"]
    assert sg.facts["open_ports"] == [22, 3389] and sg.cells["open_to_internet"] == "22, 3389"
    assert by["arn:eks:c"].cells["node_groups"] == "general (m5.large, 3 nodes)"
    assert by["arn:eks:ng"].cells["sizes"] == "1, 3, 5"


def test_iam_action_names():
    assert aws.iam_action("ec2", "describe_instances") == "ec2:DescribeInstances"
    assert aws.iam_action("stepfunctions", "list_state_machines") == "states:ListStateMachines"
    assert aws.iam_action("s3", "list_buckets") == "s3:ListAllMyBuckets"
    assert aws.iam_action("apigatewayv2", "get_apis") == "apigateway:GET"
    assert aws.type_of("arn:aws:ec2:r:1:natgateway/nat-1") == "ec2:natgateway"
    assert aws.type_of("arn:aws:sqs:r:1:jobs") == "sqs:queue"
    assert aws.type_of("arn:aws:glue:r:1:job/x") == "glue:job"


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


@pytest.mark.parametrize("new_grants_too", [True, False])
async def test_a_public_access_block_wins_over_a_public_policy(new_grants_too):
    # the grade's Fix adds the block and keeps the policy: the finding must close. Only these two
    # settings close existing access; the other two stop new public grants.
    block = {"IgnorePublicAcls": True, "RestrictPublicBuckets": True,
             "BlockPublicAcls": new_grants_too, "BlockPublicPolicy": new_grants_too}  # fmt: skip
    ctx = make_ctx(CREDS, aws={
        ("s3", "get_bucket_location"): {"LocationConstraint": None},
        ("s3", "get_public_access_block"): {"PublicAccessBlockConfiguration": block},
        ("s3", "get_bucket_policy_status"): {"PolicyStatus": {"IsPublic": True}},
    })  # fmt: skip
    got = await aws.detail(
        ctx, Stored("arn:aws:s3:::logs", "logs", "s3:bucket", "bucket", "1", None)
    )
    assert got.facts == {"public": False}


@pytest.mark.parametrize(
    ("ignore_acls", "is_public", "public"),
    [(False, False, None), (True, False, False), (False, True, True)],
)
async def test_a_policy_that_is_not_public_says_nothing_about_acls(ignore_acls, is_public, public):
    block = {"PublicAccessBlockConfiguration": {"IgnorePublicAcls": ignore_acls}}
    ctx = make_ctx(CREDS, aws={
        ("s3", "get_bucket_location"): {"LocationConstraint": None},
        ("s3", "get_public_access_block"): block,
        ("s3", "get_bucket_policy_status"): {"PolicyStatus": {"IsPublic": is_public}},
    })  # fmt: skip
    got = await aws.detail(
        ctx, Stored("arn:aws:s3:::logs", "logs", "s3:bucket", "bucket", "1", None)
    )
    assert got.facts == {"public": public}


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


def test_one_day_of_backups_reads_as_one_day():
    assert [aws._backups(d) for d in (0, 1, 7)] == ["Off", "1 day", "7 days"]


def test_a_launch_time_is_sent_as_iso():
    launched = datetime(2026, 12, 9, 16, 45, 21, tzinfo=UTC)
    fields = dict(fields_from({"LaunchTime": launched}, [("Launched", "LaunchTime")]))
    assert fields == {"Launched": "2026-12-09T16:45:21+00:00"}


def _bucket_reads(**over):
    replies = {
        ("s3", "get_bucket_versioning"): {"Status": "Enabled"},
        ("s3", "get_bucket_encryption"): {"ServerSideEncryptionConfiguration": {"Rules": [
            {"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms"}}]}},
    }  # fmt: skip
    return {**replies, **{("s3", op): reply for op, reply in over.items()}}


async def _bucket_detail(replies):
    stored = Stored("arn:aws:s3:::logs", "logs", "s3:bucket", "bucket", "1", None)
    return dict((await aws.detail(make_ctx(CREDS, aws=replies), stored)).fields)


async def test_bucket_detail_shows_versioning_and_encryption():
    got = await _bucket_detail(_bucket_reads())
    assert got["Versioning"] == "on" and got["Encryption"] == "aws:kms"
    assert (await _bucket_detail(_bucket_reads(get_bucket_versioning={})))["Versioning"] == "off"
    denied = await _bucket_detail(_bucket_reads(get_bucket_versioning=DENIED))
    assert "Versioning" not in denied


async def test_database_detail_has_backups_and_no_made_up_aurora_storage():
    db = {"BackupRetentionPeriod": 7, "AllocatedStorage": 1, "Engine": "aurora-postgresql"}
    ctx = make_ctx(CREDS, aws={("rds", "describe_db_clusters"): {"DBClusters": [db]}})
    got = await aws.detail(ctx, Stored("arn:aws:rds:r:1:cluster:c1", "c1", "rds:cluster",
                                       "database", "1", "eu-west-1"))  # fmt: skip
    fields = dict(got.fields)
    assert fields["Backup retention (days)"] == "7" and "Storage (GiB)" not in fields


async def test_vm_detail_has_disk_sizes_and_rules():
    instance = {"BlockDeviceMappings": [{"DeviceName": "/dev/xvda", "Ebs": {"VolumeId": "vol-1"}}],
                "SecurityGroups": [{"GroupId": "sg-1"}]}  # fmt: skip
    group = {"IpPermissions": [{"IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
                                "IpRanges": [{"CidrIp": "10.0.0.0/8"}]}]}  # fmt: skip
    replies = {
        ("ec2", "describe_instances"): {"Reservations": [{"Instances": [instance]}]},
        ("ec2", "describe_volumes"): {"Volumes": [{"VolumeId": "vol-1", "Size": 40}]},
        ("ec2", "describe_security_groups"): {"SecurityGroups": [group]},
    }
    stored = Stored(ARN, "web", "ec2:instance", "vm", "1", "eu-west-1")
    got = await aws.detail(make_ctx(CREDS, aws=replies), stored)
    assert got.sections[0]["rows"] == [["/dev/xvda", "vol-1", "40"]]
    assert got.sections[1]["rows"] == [["In", "Allow TCP 22 from 10.0.0.0/8"]]
    replies[("ec2", "describe_volumes")] = DENIED
    got = await aws.detail(make_ctx(CREDS, aws=replies), stored)
    assert got.sections[0]["rows"] == [["/dev/xvda", "vol-1", ""]]


async def test_network_detail_lists_its_peerings():
    peering = {"VpcPeeringConnectionId": "pcx-1", "Status": {"Code": "active"},
               "RequesterVpcInfo": {"VpcId": "vpc-2", "CidrBlock": "10.2.0.0/16"},
               "AccepterVpcInfo": {"VpcId": "vpc-1"}}  # fmt: skip
    other = {"RequesterVpcInfo": {"VpcId": "vpc-8"}, "AccepterVpcInfo": {"VpcId": "vpc-9"}}
    ctx = make_ctx(CREDS, aws={
        ("ec2", "describe_vpcs"): {"Vpcs": [{"VpcId": "vpc-1"}]},
        ("ec2", "describe_vpc_peering_connections"): {"VpcPeeringConnections": [peering, other]},
    })  # fmt: skip
    got = await aws.detail(ctx, Stored("arn:aws:ec2:eu-west-1:1:vpc/vpc-1", "main", "ec2:vpc",
                                       "network", "1", "eu-west-1"))  # fmt: skip
    assert got.sections[0]["rows"] == [["pcx-1", "vpc-2", "10.2.0.0/16", "active"]]


@pytest.mark.parametrize("status,said,off", [
    (404, "not_enabled", True), (500, "failed", False), (None, "failed", False),
    (403, "denied", True),
])  # fmt: skip
async def test_only_a_missing_or_refused_search_says_search_is_off(status, said, off):
    ctx = make_ctx(CREDS, aws=reads({
        ("resource-explorer-2", "list_resources"): CloudError("broken", status=status),
    }))  # fmt: skip
    got = await aws.collect(ctx)
    cov = {c["service"]: c["status"] for c in got.coverage}
    assert cov["resource-explorer-2"] == said
    assert [n.code for n in got.notices] == (["search_off"] if off else [])
    # rows that only the search found are kept unless there is no index at all
    assert (got.only_read is None) is (status in (403, 404))
    if status not in (403, 404):
        assert "ec2:instance" in got.only_read and "glue:job" not in got.only_read


def test_every_type_a_read_adds_is_listed_as_read():
    source = Path(aws.__file__).read_text()
    added = re.findall(r'"([a-z0-9-]+:[A-Za-z-]+)", (?:state|tags|props|created)=', source)
    partly = {"ecs:task-definition", "events:rule", "elasticloadbalancing:loadbalancer",
              "wafv2:webacl"}  # fmt: skip
    assert len(set(added)) > 25 and set(added) - aws._READ_TYPES <= partly


async def test_every_queue_and_every_certificate_key_type_is_asked_for():
    def queues(region, **params):
        assert params["MaxResults"] == 1000
        if params.get("NextToken") == "t2":
            return {"QueueUrls": ["https://sqs/1/two"]}
        return {"QueueUrls": ["https://sqs/1/one"], "NextToken": "t2"}

    def certs(region, **params):
        types = params.get("Includes", {}).get("keyTypes", [])
        found = [{"CertificateArn": "arn:ec", "DomainName": "a.com"}]
        return {"CertificateSummaryList": found if "EC_prime256v1" in types else []}

    got = await aws.collect(make_ctx(CREDS, aws=reads(
        {("sqs", "list_queues"): queues, ("acm", "list_certificates"): certs})))  # fmt: skip
    assert sorted(r.name for r in got.resources if r.type == "sqs:queue") == ["one", "two"]
    assert "arn:ec" in {r.native_id for r in got.resources}


async def test_ecs_and_ecr_lists_are_read_past_the_first_page():
    def pages(key, first, second):
        def page(region, **params):
            if params.get("nextToken") == "t2":
                return {key: second}
            return {key: first, "nextToken": "t2"}

        return page

    services = [f"arn:aws:ecs:eu-west-1:1:service/c/s{i}" for i in range(11)]
    repos = [{"repositoryArn": f"arn:repo/{n}", "repositoryName": n} for n in ("a", "b")]

    def described(region, services, **params):
        return {"services": [{"serviceArn": a, "serviceName": a} for a in services]}

    cluster = "arn:aws:ecs:eu-west-1:1:cluster/c"
    got = await aws.collect(make_ctx(CREDS, aws=reads({
        ("ecs", "list_clusters"): {"clusterArns": [cluster]},
        ("ecs", "describe_clusters"): {"clusters": [{"clusterArn": cluster, "clusterName": "c"}]},
        ("ecs", "describe_services"): described,
        ("ecs", "list_services"): pages("serviceArns", services[:10], services[10:]),
        ("ecr", "describe_repositories"): pages("repositories", repos[:1], repos[1:]),
    })))  # fmt: skip
    ids = {r.native_id for r in got.resources}
    assert set(services) | {"arn:repo/a", "arn:repo/b"} <= ids


async def test_a_slow_credential_report_keeps_the_root_user():
    got = await aws.collect(make_ctx(CREDS, aws=reads({
        ("iam", "generate_credential_report"): {"State": "STARTED"},
    })))  # fmt: skip
    assert ("iam:root", None) in got.unread
