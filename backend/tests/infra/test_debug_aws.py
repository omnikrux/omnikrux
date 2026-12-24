"""AWS debug reads against fake AWS answers: path rules, CloudTrail, status checks, policies."""

import json
from datetime import UTC, datetime

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra import net
from omnikrux.infra.providers import aws_debug
from omnikrux.infra.providers.base import Stored, Unsupported
from tests.infra.test_providers_fakes import make_ctx

CREDS = {"access_key_id": "k", "secret_access_key": "s", "regions": ["eu-west-1"]}
ACCT = "123456789012"
WEB = f"arn:aws:ec2:eu-west-1:{ACCT}:instance/i-web"
LB = f"arn:aws:elasticloadbalancing:eu-west-1:{ACCT}:loadbalancer/app/front/1"
BUCKET = "arn:aws:s3:::logs"
DENIED = CloudError("no", status=400, code="AccessDeniedException")
WHEN = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)


def stored(arn, type_, name="x"):
    return Stored(arn, name, type_, None, ACCT, "eu-west-1")


def world(web_port=443, lb_ingress=()):
    """One VPC: an internet-facing LB in subnet a, a private VM in subnet b, open NACL, igw."""
    allow_all = [{"RuleNumber": 100, "Protocol": "-1", "RuleAction": "allow", "CidrBlock": "0.0.0.0/0",
                  "Egress": e} for e in (False, True)]  # fmt: skip
    deny_all = [{"RuleNumber": 32767, "Protocol": "-1", "RuleAction": "deny", "CidrBlock": "0.0.0.0/0",
                 "Egress": e} for e in (False, True)]  # fmt: skip
    egress = [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}]
    groups = [
        {"GroupId": "sg-lb", "GroupName": "lb-sg", "IpPermissions": list(lb_ingress),
         "IpPermissionsEgress": egress},
        {"GroupId": "sg-web", "GroupName": "web-sg", "IpPermissionsEgress": egress,
         "IpPermissions": [{"IpProtocol": "tcp", "FromPort": web_port, "ToPort": web_port,
                            "UserIdGroupPairs": [{"GroupId": "sg-lb"}]}]},
    ]  # fmt: skip
    instance = {"InstanceId": "i-web", "VpcId": "vpc-1", "SubnetId": "sn-b",
                "PrivateIpAddress": "10.0.2.5", "SecurityGroups": [{"GroupId": "sg-web"}],
                "Tags": [{"Key": "Name", "Value": "web"}]}  # fmt: skip
    lb = {"LoadBalancerArn": LB, "LoadBalancerName": "front", "VpcId": "vpc-1", "Type": "application",
          "Scheme": "internet-facing", "SecurityGroups": ["sg-lb"],
          "AvailabilityZones": [{"SubnetId": "sn-a"}]}  # fmt: skip
    return {
        ("ec2", "describe_instances"): {"Reservations": [{"Instances": [instance]}]},
        ("ec2", "describe_subnets"): {"Subnets": [
            {"SubnetId": "sn-a", "CidrBlock": "10.0.1.0/24", "VpcId": "vpc-1"},
            {"SubnetId": "sn-b", "CidrBlock": "10.0.2.0/24", "VpcId": "vpc-1"}]},
        ("ec2", "describe_security_groups"): {"SecurityGroups": groups},
        ("ec2", "describe_network_acls"): {"NetworkAcls": [
            {"NetworkAclId": "acl-1", "Entries": allow_all + deny_all,
             "Associations": [{"SubnetId": "sn-a"}, {"SubnetId": "sn-b"}]}]},
        ("ec2", "describe_route_tables"): {"RouteTables": [
            {"Associations": [{"Main": True}], "Routes": [
                {"DestinationCidrBlock": "10.0.0.0/16", "GatewayId": "local"},
                {"DestinationCidrBlock": "0.0.0.0/0", "GatewayId": "igw-1"}]}]},
        ("elbv2", "describe_load_balancers"): {"LoadBalancers": [lb]},
        ("elbv2", "describe_target_groups"): {"TargetGroups": [
            {"TargetGroupArn": "tg", "TargetGroupName": "web", "Port": 443}]},
        ("elbv2", "describe_target_health"): {"TargetHealthDescriptions": [
            {"Target": {"Id": "i-web"}, "TargetHealth": {"State": "healthy"}}]},
        ("rds", "describe_db_instances"): {"DBInstances": []},
        ("ec2", "describe_vpc_peering_connections"): {"VpcPeeringConnections": []},
    }  # fmt: skip


async def ends(answers, arn, type_):
    return await aws_debug.endpoint(make_ctx(CREDS, aws=answers, scope=ACCT), stored(arn, type_))


async def test_security_group_from_the_lb_reaches_then_a_changed_rule_blocks():
    lb = await ends(world(), LB, "elasticloadbalancing:loadbalancer")
    web = await ends(world(), WEB, "ec2:instance")
    got = net.check(lb, web, "tcp", 443)
    assert got.verdict == "reachable", got
    assert got.hops[-1].text == "Allowed by security group web-sg: Allow TCP 443 from sg-lb"
    assert web[0].ingress[0].name == "network ACL acl-1" and web[0].routes[1].kind == "internet"

    web = await ends(world(web_port=22), WEB, "ec2:instance")
    got = net.check(lb, web, "tcp", 443)
    assert got.verdict == "blocked"
    assert "no rule in security group web-sg allows TCP 443" in got.sentence
    assert got.hops[-1].native_id == f"arn:aws:ec2:eu-west-1:{ACCT}:security-group/sg-web"


async def test_an_egress_only_gateway_is_no_internet_route_and_a_prefix_list_is_unread():
    tables = {
        "RouteTables": [
            {
                "Associations": [{"Main": True}],
                "Routes": [
                    {"DestinationCidrBlock": "10.0.0.0/16", "GatewayId": "local"},
                    {"DestinationPrefixListId": "pl-1", "NatGatewayId": "nat-1"},
                    {"DestinationCidrBlock": "0.0.0.0/0", "EgressOnlyInternetGatewayId": "eigw-1"},
                ],
            }
        ]
    }
    web = await ends({**world(), ("ec2", "describe_route_tables"): tables}, WEB, "ec2:instance")
    assert web[0].internet == net.DENY  # no public address, and no igw route either
    assert [r.cidr for r in web[0].routes][1] == "?a prefix list (pl-1)"
    lb = await ends(
        {**world(), ("ec2", "describe_route_tables"): tables},
        LB,
        "elasticloadbalancing:loadbalancer",
    )
    assert lb[0].internet == net.DENY and "no route to an internet gateway" in lb[0].internet_why


async def test_internet_needs_a_public_address_and_an_open_group():
    web = await ends(world(), WEB, "ec2:instance")
    got = net.check([net.THE_INTERNET], web, "tcp", 443)
    assert got.verdict == "blocked" and "has no public address" in got.sentence
    lb = await ends(world(), LB, "elasticloadbalancing:loadbalancer")
    assert net.check([net.THE_INTERNET], lb, "tcp", 443).verdict == "blocked"
    opened = [
        {"IpProtocol": "tcp", "FromPort": 443, "ToPort": 443, "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}
    ]
    lb = await ends(world(lb_ingress=opened), LB, "elasticloadbalancing:loadbalancer")
    assert net.check([net.THE_INTERNET], lb, "tcp", 443).verdict == "reachable"


async def test_a_bucket_has_no_path_and_a_refusal_names_the_grant():
    with pytest.raises(Unsupported):
        await ends(world(), BUCKET, "s3:bucket")
    answers = {**world(), ("ec2", "describe_security_groups"): DENIED}
    with pytest.raises(CloudError) as caught:
        await ends(answers, WEB, "ec2:instance")
    assert caught.value.message == "Grant ec2:DescribeSecurityGroups to this AWS login."
    assert caught.value.status == 403 and caught.value.code == "no_permission"


async def test_cloudtrail_events_newest_first_scrubbed_and_paced():
    asked = {}

    def lookup(region, **params):
        asked.update(params)
        raw = {"sourceIPAddress": "203.0.113.9", "errorCode": "AccessDenied",
               "responseElements": {"credentials": {"sessionToken": "x"}, "ok": 1},
               "requestParameters": {"environment": {"variables": {"A": "hunter2"}}}}  # fmt: skip
        return {"NextToken": "n2", "Events": [
            {"EventName": "StopInstances", "EventTime": WHEN, "Username": "ana",
             "CloudTrailEvent": json.dumps(raw)},
            {"EventName": "StartInstances", "EventTime": WHEN.replace(hour=10), "Username": "bob"},
        ]}  # fmt: skip

    ctx = make_ctx(CREDS, aws={("cloudtrail", "lookup_events"): lookup}, scope=ACCT)
    got = await aws_debug.history(ctx, stored(WEB, "ec2:instance"), "n1")
    assert asked["LookupAttributes"][0]["AttributeValue"] == "i-web" and asked["NextToken"] == "n1"
    assert [e.action for e in got.events] == ["Start instances", "Stop instances"]
    stop = got.events[1]
    assert stop.who == "ana" and stop.source_ip == "203.0.113.9" and stop.failed
    assert stop.raw["responseElements"] == {"ok": 1}
    assert "hunter2" not in json.dumps(stop.raw)
    assert got.next == "n2" and got.window == "90 days"
    await aws_debug.history(ctx, stored(WEB, "ec2:instance"), None)
    assert ctx.waits and ctx.waits[-1] <= aws_debug.TRAIL_GAP  # two calls a second at most


async def test_cloudtrail_refusal_names_the_exact_grant():
    ctx = make_ctx(CREDS, aws={("cloudtrail", "lookup_events"): DENIED}, scope=ACCT)
    with pytest.raises(CloudError) as caught:
        await aws_debug.history(ctx, stored(LB, "elasticloadbalancing:loadbalancer"), None)
    assert caught.value.message == "Grant cloudtrail:LookupEvents to this AWS login."


async def test_health_reads_status_checks_db_status_and_targets():
    answers = {
        **world(),
        ("ec2", "describe_instance_status"): {"InstanceStatuses": [{
            "InstanceState": {"Name": "running"}, "SystemStatus": {"Status": "ok"},
            "InstanceStatus": {"Status": "impaired"},
            "Events": [{"Code": "system-reboot", "Description": "Reboot", "NotBefore": WHEN}]}]},
        ("rds", "describe_db_instances"): {"DBInstances": [{"DBInstanceStatus": "storage-full"}]},
    }  # fmt: skip
    ctx = make_ctx(CREDS, aws=answers, scope=ACCT)
    vm = await aws_debug.health(ctx, stored(WEB, "ec2:instance"))
    assert vm.state == "running"
    assert [(c.name, c.status) for c in vm.checks] == [
        ("System status check", "ok"),
        ("Instance status check", "bad"),
        ("Scheduled event", "wait"),
    ]
    db = await aws_debug.health(ctx, stored("arn:aws:rds:eu-west-1:1:db:main", "rds:db"))
    assert db.checks[0].status == "bad" and db.checks[0].text == "Storage full"
    lb = await aws_debug.health(ctx, stored(LB, "elasticloadbalancing:loadbalancer"))
    assert lb.checks[-1].text == "1 healthy, 0 unhealthy" and lb.checks[-1].status == "ok"
    with pytest.raises(Unsupported):
        await aws_debug.health(ctx, stored(BUCKET, "s3:bucket"))


def iam(over=None):
    doc = {"Statement": [{"Effect": "Allow", "Action": ["ec2:StopInstances", "ec2:Describe*"],
                          "Resource": "*"}]}  # fmt: skip

    def entities(region, PolicyArn):
        if PolicyArn.endswith("AdministratorAccess"):
            return {"PolicyRoles": [{"RoleName": "admin"}]}
        if PolicyArn == "arn:p":
            return {"PolicyUsers": [{"UserName": "ops"}]}
        return {}

    return {
        ("iam", "list_entities_for_policy"): entities,
        ("iam", "list_policies"): {"Policies": [
            {"Arn": "arn:p", "PolicyName": "ops-ec2", "DefaultVersionId": "v1"}]},
        ("iam", "get_policy_version"): {"PolicyVersion": {"Document": json.dumps(doc)}},
        **(over or {}),
    }  # fmt: skip


async def test_access_reads_bucket_policy_and_attached_policies():
    policy = {"Statement": [
        {"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::1:role/deploy"},
         "Action": "s3:GetObject", "Resource": "arn:aws:s3:::logs/*",
         "Condition": {"IpAddress": {"aws:SourceIp": "10.0.0.0/8"}}},
        {"Effect": "Deny", "Principal": "*", "Action": "s3:DeleteBucket", "Resource": BUCKET},
        {"Effect": "Allow", "Principal": "*", "Action": "s3:*", "Resource": "arn:aws:s3:::other"},
    ]}  # fmt: skip
    answers = iam({("s3", "get_bucket_policy"): {"Policy": json.dumps(policy)}})
    got = await aws_debug.access(
        make_ctx(CREDS, aws=answers, scope=ACCT), stored(BUCKET, "s3:bucket")
    )
    rows = [(g.who, g.can, g.unsure is not None, g.deny) for g in got.grants]
    assert rows == [
        ("Role deploy", "can read it", True, False),
        ("Anyone", "can delete it", False, True),
        ("Role admin", "can do anything with it", False, False),
    ]
    assert "aws:SourceIp" in got.grants[0].unsure and got.grants[0].via == "the bucket policy"

    vm = await aws_debug.access(make_ctx(CREDS, aws=iam(), scope=ACCT), stored(WEB, "ec2:instance"))
    assert ("User ops", "can use and read it", "the policy ops-ec2") in [
        (g.who, g.can, g.via) for g in vm.grants]  # fmt: skip
    assert any("Inline policies" in n for n in vm.notes)


async def test_a_machine_with_only_a_public_ipv6_address_is_not_sure():
    answers = world()
    i = answers[("ec2", "describe_instances")]["Reservations"][0]["Instances"][0]
    del i["PrivateIpAddress"]
    i["NetworkInterfaces"] = [{"Ipv6Addresses": [{"Ipv6Address": "2600:1f18::5"}]}]
    web = await aws_debug.endpoint(
        make_ctx(CREDS, aws=answers, scope=ACCT), stored(WEB, "ec2:instance", "web")
    )
    got = net.check([net.THE_INTERNET], web, "tcp", 22)
    assert got.verdict == "unsure" and "public IPv6 address" in got.reasons[0], got


async def test_access_reads_a_folder_policy_and_every_page_of_entities():
    policy = {"Statement": [{"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::1:role/reports"},
                             "Action": "s3:GetObject", "Resource": f"{BUCKET}/reports/*"}]}  # fmt: skip

    def entities(region, PolicyArn, Marker=None):
        if PolicyArn != "arn:p":
            return {}
        if Marker:
            return {"PolicyRoles": [{"RoleName": "second"}]}
        return {"PolicyRoles": [{"RoleName": "first"}], "IsTruncated": True, "Marker": "m"}

    answers = iam({("s3", "get_bucket_policy"): {"Policy": json.dumps(policy)},
                   ("iam", "list_entities_for_policy"): entities})  # fmt: skip
    got = await aws_debug.access(
        make_ctx(CREDS, aws=answers, scope=ACCT), stored(BUCKET, "s3:bucket")
    )
    assert "Role reports" in [g.who for g in got.grants]
    vm = await aws_debug.access(
        make_ctx(CREDS, aws=answers, scope=ACCT), stored(WEB, "ec2:instance")
    )
    assert {"Role first", "Role second"} <= {g.who for g in vm.grants}


async def test_access_iam_refused_is_a_note_for_a_bucket_and_an_error_otherwise():
    answers = iam({("s3", "get_bucket_policy"): CloudError("none", status=404),
                   ("iam", "list_entities_for_policy"): DENIED})  # fmt: skip
    got = await aws_debug.access(
        make_ctx(CREDS, aws=answers, scope=ACCT), stored(BUCKET, "s3:bucket")
    )
    assert got.grants == [] and "Grant iam:ListEntitiesForPolicy" in got.notes[0]
    with pytest.raises(CloudError):
        await aws_debug.access(
            make_ctx(CREDS, aws=answers, scope=ACCT), stored(WEB, "ec2:instance")
        )


async def test_canvas_draws_the_vpc_with_routes_targets_and_rules():
    vpc = f"arn:aws:ec2:eu-west-1:{ACCT}:vpc/vpc-1"
    got = await aws_debug.canvas(
        make_ctx(CREDS, aws=world(), scope=ACCT), stored(vpc, "ec2:vpc", "main")
    )
    kinds = {b.id.rsplit("/", 1)[-1]: b.kind for b in got.blocks}
    assert kinds == {"vpc-1": "network", "sn-a": "subnet", "sn-b": "subnet", "igw-1": "gateway",
                     "i-web": "vm", "1": "lb"}  # fmt: skip
    lines = {(a.rsplit("/", 1)[-1], b.rsplit("/", 1)[-1], k) for a, b, k, _ in
             ((x.a, x.b, x.kind, x.label) for x in got.lines)}  # fmt: skip
    assert ("1", "i-web", "target") in lines and ("1", "i-web", "rule") in lines
    assert ("sn-a", "igw-1", "route") in lines


async def test_canvas_draws_the_rest_when_an_optional_read_is_refused():
    vpc = f"arn:aws:ec2:eu-west-1:{ACCT}:vpc/vpc-1"
    answers = {**world(), ("elbv2", "describe_target_groups"): DENIED,
               ("rds", "describe_db_instances"): DENIED}  # fmt: skip
    got = await aws_debug.canvas(
        make_ctx(CREDS, aws=answers, scope=ACCT), stored(vpc, "ec2:vpc", "main")
    )
    assert {"network", "subnet", "vm", "lb"} <= {b.kind for b in got.blocks}
    assert sorted(got.notes) == [
        "Databases not shown: Grant rds:DescribeDBInstances to this AWS login.",
        "Target groups not shown: Grant elasticloadbalancing:DescribeTargetGroups to this AWS login.",
    ]
    answers = {**world(), ("ec2", "describe_instances"): DENIED}
    with pytest.raises(CloudError):
        await aws_debug.canvas(
            make_ctx(CREDS, aws=answers, scope=ACCT), stored(vpc, "ec2:vpc", "main")
        )


async def test_a_database_on_a_group_outside_its_vpc_is_not_sure():
    database = {"DBSubnetGroup": {"VpcId": "vpc-1", "Subnets": [{"SubnetIdentifier": "sn-b"}]},
                "VpcSecurityGroups": [{"VpcSecurityGroupId": "sg-elsewhere"}]}  # fmt: skip
    answers = {**world(), ("rds", "describe_db_instances"): {"DBInstances": [database]}}
    db = await ends(answers, f"arn:aws:rds:eu-west-1:{ACCT}:db:orders", "rds:db")
    lb = await ends(world(), LB, "elasticloadbalancing:loadbalancer")
    got = net.check(lb, db, "tcp", 5432)
    assert got.verdict == "unsure", got
    assert any("sg-elsewhere" in reason for reason in got.reasons), got.reasons
    step = next(h for h in got.hops if "security group sg-elsewhere" in h.name)
    assert step.verdict == "unsure" and "sg-elsewhere" in step.text, got.hops


async def test_one_missing_group_of_two_leaves_the_security_step_not_sure():
    answers = world()
    answers[("ec2", "describe_instances")]["Reservations"][0]["Instances"][0]["SecurityGroups"] = [
        {"GroupId": "sg-web"},
        {"GroupId": "sg-elsewhere"},
    ]
    lb = await ends(world(), LB, "elasticloadbalancing:loadbalancer")
    web = await ends(answers, f"arn:aws:ec2:eu-west-1:{ACCT}:instance/i-web", "ec2:instance")
    got = net.check(lb, web, "tcp", 443)
    assert got.verdict == "unsure", got
    assert any(h.verdict == "unsure" and "sg-elsewhere" in h.text for h in got.hops), got.hops


async def test_a_database_without_the_public_flag_is_unknown_not_private():
    db = {
        "DBInstanceIdentifier": "d",
        "DBSubnetGroup": {"VpcId": "vpc-1", "Subnets": [{"SubnetIdentifier": "sn-b"}]},
        "Endpoint": {"Address": "d.local", "Port": 5432},
        "VpcSecurityGroups": [],
    }
    answers = {**world(), ("rds", "describe_db_instances"): {"DBInstances": [db]}}
    got = (await ends(answers, f"arn:aws:rds:eu-west-1:{ACCT}:db:d", "rds:db"))[0]
    assert got.internet == net.UNSURE and "didn't say" in got.internet_why
