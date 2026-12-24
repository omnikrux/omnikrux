"""AWS reader: every service the catalog knows, read per region with list and describe calls, a
few services at a time. Resource Explorer (or the tagging API when it is off) then adds the types
no read covers, and the tags the list calls leave out. Each service and region ends as a
coverage row: read, denied (with the IAM action AWS refused), not_enabled or failed."""

import asyncio
import csv
import functools
import io
from collections import defaultdict

from botocore import xform_name
from botocore.exceptions import UnknownServiceError
from botocore.session import get_session

from omnikrux.cloud.aws import AwsKeys
from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.base import (
    Collected,
    Ctx,
    Detail,
    Found,
    Notice,
    Stored,
    backoff,
    fields_from,
    firewall_section,
    owned_elsewhere,
    parse_time,
    pick,
    rule_row,
    text,
)

KIND = {
    "ec2:instance": "vm",
    "ec2:volume": "disk",
    "ec2:vpc": "network",
    "ec2:subnet": "network",
    "ec2:security-group": "firewall",
    "rds:db": "database",
    "rds:cluster": "database",
    "s3:bucket": "bucket",
    "route53:hostedzone": "dns",
    "elasticloadbalancing:loadbalancer": "lb",
    "acm:certificate": "certificate",
    "eks:cluster": "kubernetes",
}
_RE_OFF = Notice(
    "search_off",
    "Resource Explorer is off in this account, so OmniKrux reads the common types directly and "
    "finds other types only when they carry tags.",
    "https://console.aws.amazon.com/resource-explorer/home",
)
_DENIED = (401, 403)
# the types the reads below list in full; Resource Explorer finds others too. Left out, as their
# read sees only some: task definitions (latest revision), rules (default bus), web ACLs
# (regional), load balancers (not classic)
_READ_TYPES = frozenset({
    "ec2:instance", "ec2:volume", "ec2:vpc", "ec2:subnet", "ec2:internet-gateway",
    "ec2:route-table", "ec2:security-group", "ec2:network-interface", "ec2:natgateway",
    "ec2:elastic-ip", "ec2:vpc-endpoint", "ec2:transit-gateway", "ec2:transit-gateway-attachment",
    "ec2:launch-template", "ec2:snapshot", "ec2:image", "autoscaling:autoScalingGroup", "rds:db",
    "rds:cluster", "acm:certificate", "eks:cluster", "eks:nodegroup", "lambda:function",
    "ecs:cluster", "ecs:service", "ecr:repository", "dynamodb:table", "elasticache:cluster",
    "sqs:queue", "sns:topic", "states:stateMachine", "apigateway:restapis", "apigateway:apis",
    "kms:key", "secretsmanager:secret", "cloudwatch:alarm", "logs:log-group",
    "elasticfilesystem:file-system", "backup:backup-plan", "backup:backup-vault", "iam:role",
    "iam:user", "iam:policy", "iam:root", "route53:hostedzone", "cloudfront:distribution",
    "s3:bucket",
})  # fmt: skip
_DENIED_CODES = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}
ADMIN_PORTS = (22, 3389, 3306, 5432, 1433, 27017)
_ANYWHERE = ("0.0.0.0/0", "::/0")
_STEPS = 8  # services read at once
_EACH = 8  # describe calls at once inside one service
_PREFIX = {"stepfunctions": "states", "elbv2": "elasticloadbalancing", "efs": "elasticfilesystem",
           "resourcegroupstaggingapi": "tag"}  # fmt: skip
_ACTION_NAMES = {("s3", "list_buckets"): "ListAllMyBuckets",
                 ("s3", "get_bucket_encryption"): "GetEncryptionConfiguration"}  # fmt: skip


@functools.cache
def _operations(service: str) -> dict[str, str]:
    try:
        model = get_session().get_service_model(service)
    except UnknownServiceError:  # the op name alone still tells the user what to grant
        return {}
    return {xform_name(name): name for name in model.operation_names}


def iam_action(service: str, op: str) -> str:
    """The IAM action a call needs, as a policy names it: ec2 describe_instances is
    ec2:DescribeInstances."""
    if service.startswith("apigateway"):
        return "apigateway:GET"
    name = _ACTION_NAMES.get((service, op)) or _operations(service).get(op, op)
    return f"{_PREFIX.get(service, service)}:{name}"


async def _keys(ctx: Ctx) -> tuple[dict, AwsKeys]:
    creds = await ctx.creds()
    return creds, AwsKeys(
        creds["access_key_id"], creds["secret_access_key"], creds.get("session_token")
    )


async def _call(ctx, keys, service, op, region, action, **params):
    return await backoff(
        ctx,
        lambda: asyncio.to_thread(
            ctx.aws_call, service, op, action, region, ctx.endpoints, keys, **params
        ),
    )


def _tags(items) -> dict[str, str]:
    if isinstance(items, dict):
        return {str(k): str(v) for k, v in items.items()}
    return {
        str(t.get("Key", t.get("key"))): str(t.get("Value", t.get("value", "")))
        for t in items or []
    }


def _refused(exc: CloudError) -> bool:
    return exc.status == 403 or exc.code in _DENIED_CODES


class _Refused(Exception):
    def __init__(self, action: str, error: CloudError) -> None:
        self.action, self.error = action, error


class _Scan:
    def __init__(self, ctx: Ctx, keys: AwsKeys, acct: str, first: str) -> None:
        self.ctx, self.keys, self.acct, self.first = ctx, keys, acct, first
        self.steps = asyncio.Semaphore(_STEPS)
        self.found: list[Found] = []
        self.coverage: list[dict] = []
        self.refused: CloudError | None = None
        self.search_status: int | None = None  # how Resource Explorer failed
        self.tags: dict[str, tuple[dict, str | None, str | None]] = {}  # arn: tags, type, region

    async def run(self, service: str, region: str, reads, enabled: bool = True) -> "_Step":
        s = _Step(self, service, region)
        if not enabled:
            self._end(s, "not_enabled", None)
            return s
        async with self.steps:
            self.ctx.step(service, region, "reading", None)
            for read in reads:
                try:
                    await read(s)
                except _Refused as exc:
                    s.denied.append(exc.action)
                    self.refused = exc.error
                except CloudError as exc:
                    if exc.status == 401:
                        raise
                    s.failed = s.failed or exc.message
                    if service == "resource-explorer-2":
                        self.search_status = exc.status
        self.found += s.found
        status = "denied" if s.denied else "failed" if s.failed else "read"
        self._end(s, status, s.failed)
        return s

    def _end(self, s: "_Step", status: str, message: str | None) -> None:
        count = None if status == "not_enabled" else len(s.found)
        self.ctx.step(s.service, s.region, "done" if status == "read" else status, count)
        self.coverage.append({
            "service": s.service, "region": s.region, "status": status, "count": count or 0,
            "action": ", ".join(dict.fromkeys(s.denied)) or None,
            "message": message if status == "failed" else None,
        })  # fmt: skip


class _Step:
    """One service in one region ("global" for IAM, Route 53, CloudFront and S3)."""

    def __init__(self, scan: _Scan, service: str, region: str) -> None:
        self.scan, self.service, self.region = scan, service, region
        self.at = scan.first if region == "global" else region  # where the calls go
        self.found: list[Found] = []
        self.denied: list[str] = []
        self.failed: str | None = None
        self.limit = asyncio.Semaphore(_EACH)
        self.roots: dict[str, str] = {}  # instance id: its root device
        self.defaults: set[str] = set()  # default VPC ids

    async def call(self, op: str, service: str | None = None, **params) -> dict:
        service = service or self.service
        scan = self.scan
        action = f"read {service} in {self.region}"
        try:
            return await _call(scan.ctx, scan.keys, service, op, self.at, action, **params)
        except CloudError as exc:
            if exc.status != 401 and _refused(exc):
                raise _Refused(iam_action(service, op), exc) from None
            raise

    async def soft(self, op: str, service: str | None = None, **params) -> dict:
        """A describe call for one item: missing (404) or refused reads as {} and the scan goes
        on; a refusal is still counted."""
        try:
            return await self.call(op, service, **params)
        except _Refused as exc:
            self.denied.append(exc.action)
            self.scan.refused = exc.error
        except CloudError as exc:
            if exc.status != 404:
                raise
        return {}

    async def list(self, op, key, token="NextToken", out=None, service=None, **params) -> list:
        """Every item under `key`, following the service's own page token."""
        items = []
        while True:
            reply = await self.call(op, service, **params)
            items += reply.get(key) or []
            nxt = reply.get(out or token)
            if not nxt:
                return items
            params[token] = nxt

    async def each(self, items, read) -> list:
        """`read(item)` for every item, a few at a time; the first error is raised once all end."""

        async def one(item):
            async with self.limit:
                return await read(item)

        results = await asyncio.gather(*(one(i) for i in items), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result
        return results

    def arn(self, kind: str, rid: str, account: bool = True) -> str:
        return f"arn:aws:ec2:{self.region}:{self.scan.acct if account else ''}:{kind}/{rid}"

    def add(self, arn, name, type_, *, state=None, tags=None, created=None, ips=(), facts=None,
            props=None, cells=None) -> Found:  # fmt: skip
        tags = tags or {}
        found = Found(
            arn, tags.get("Name") or name, type_, KIND.get(type_), self.scan.acct,
            None if self.region == "global" else self.region,
            state.lower() if isinstance(state, str) else None, tags, parse_time(created),
            [ip for ip in ips if ip], facts or {}, props,
            {k: v for k, v in (cells or {}).items() if v not in (None, "", [])},
        )  # fmt: skip
        self.found.append(found)
        return found


def _made(found: Found, reason: str, parent: str | None = None) -> None:
    found.ownership, found.reason, found.parent = "cloud_made", reason, parent


def _user_tags(tags: dict) -> bool:
    return any(not str(k).startswith("aws:") for k in tags)


# EC2 and VPC, read in this order: instances before volumes (root disks), VPCs before the rest.


async def _instances(s: _Step) -> None:
    for res in await s.list("describe_instances", "Reservations"):
        for i in res["Instances"]:
            iid = i["InstanceId"]
            s.roots[iid] = i.get("RootDeviceName")
            groups = [g.get("GroupName") or g.get("GroupId") for g in i.get("SecurityGroups") or []]
            s.add(s.arn("instance", iid), iid, "ec2:instance", state=pick(i, "State.Name"),
                  tags=_tags(i.get("Tags")), created=i.get("LaunchTime"),
                  ips=[i.get("PrivateIpAddress"), i.get("PublicIpAddress")],
                  facts={"disks": len(i.get("BlockDeviceMappings") or []),
                         "os": "windows" if i.get("Platform") == "windows" else "linux",
                         "os_detail": i.get("PlatformDetails")}, props=i,
                  cells={"instance_type": i.get("InstanceType"),
                         "zone": pick(i, "Placement.AvailabilityZone"),
                         "private_ip": i.get("PrivateIpAddress"),
                         "public_ip": i.get("PublicIpAddress"),
                         "security_groups": ", ".join(g for g in groups if g)})  # fmt: skip


async def _volumes(s: _Step) -> None:
    for v in await s.list("describe_volumes", "Volumes"):
        att = (v.get("Attachments") or [{}])[0]
        iid = att.get("InstanceId")
        found = s.add(s.arn("volume", v["VolumeId"]), v["VolumeId"], "ec2:volume",
                      state=v.get("State"), tags=_tags(v.get("Tags")), created=v.get("CreateTime"),
                      props=v, cells={"size": v.get("Size"), "volume_type": v.get("VolumeType"),
                                      "encrypted": v.get("Encrypted"),
                                      "zone": v.get("AvailabilityZone"), "attached_to": iid})  # fmt: skip
        if iid and att.get("Device") and att["Device"] == s.roots.get(iid):
            _made(found, f"Root disk of instance {iid}.", s.arn("instance", iid))


async def _networks(s: _Step) -> None:
    vpcs = await s.list("describe_vpcs", "Vpcs")
    s.defaults = {v["VpcId"] for v in vpcs if v.get("IsDefault")}

    def default_part(found: Found, vpc: str | None, what: str) -> None:
        if vpc in s.defaults and not _user_tags(found.tags):
            _made(found, f"Part of the default VPC AWS made ({what}).", s.arn("vpc", vpc))

    for v in vpcs:
        found = s.add(s.arn("vpc", v["VpcId"]), v["VpcId"], "ec2:vpc", state=v.get("State"),
                      tags=_tags(v.get("Tags")), props=v)  # fmt: skip
        if v["VpcId"] in s.defaults and not _user_tags(found.tags):
            _made(found, "The default VPC AWS makes in every region.")
    for n in await s.list("describe_subnets", "Subnets"):
        found = s.add(s.arn("subnet", n["SubnetId"]), n["SubnetId"], "ec2:subnet",
                      state=n.get("State"), tags=_tags(n.get("Tags")), props=n)  # fmt: skip
        if n.get("DefaultForAz"):
            default_part(found, n.get("VpcId"), "default subnet")
    for g in await s.list("describe_internet_gateways", "InternetGateways"):
        found = s.add(s.arn("internet-gateway", g["InternetGatewayId"]), g["InternetGatewayId"],
                      "ec2:internet-gateway", state=pick(g, "Attachments.0.State"),
                      tags=_tags(g.get("Tags")), props=g)  # fmt: skip
        default_part(found, pick(g, "Attachments.0.VpcId"), "internet gateway")
    for t in await s.list("describe_route_tables", "RouteTables"):
        found = s.add(s.arn("route-table", t["RouteTableId"]), t["RouteTableId"],
                      "ec2:route-table", tags=_tags(t.get("Tags")), props=t)  # fmt: skip
        main = any(a.get("Main") for a in t.get("Associations") or [])
        plain = all(
            r.get("GatewayId") == "local" or str(r.get("GatewayId", "")).startswith("igw-")
            for r in t.get("Routes") or []
        )
        if main and plain:
            default_part(found, t.get("VpcId"), "main route table")


def _sg_cells(g: dict) -> tuple[dict, list[int]]:
    """The inbound summary and the admin ports open to the whole internet."""
    rules, open_ports = [], set()
    for p in g.get("IpPermissions") or []:
        lo, hi, proto = p.get("FromPort"), p.get("ToPort"), str(p.get("IpProtocol"))
        every = proto == "-1" or lo is None or lo == -1
        ports = "all" if every else str(lo) if lo == hi else f"{lo}-{hi}"
        peers = ([r.get("CidrIp") for r in p.get("IpRanges") or []]
                 + [r.get("CidrIpv6") for r in p.get("Ipv6Ranges") or []]
                 + [r.get("GroupId") for r in p.get("UserIdGroupPairs") or []]
                 + [r.get("PrefixListId") for r in p.get("PrefixListIds") or []])  # fmt: skip
        rules.append(f"{ports} from {', '.join(x for x in peers if x) or 'nobody'}")
        if any(x in _ANYWHERE for x in peers):
            open_ports |= {
                port for port in ADMIN_PORTS
                if (proto == "-1") or (proto in ("tcp", "6") and (every or lo <= port <= hi))
            }  # fmt: skip
    shown = "; ".join(rules[:5]) + (f"; {len(rules) - 5} more" if len(rules) > 5 else "")
    ports = sorted(open_ports)
    return {"inbound": shown or "none", "open_to_internet": ", ".join(map(str, ports))}, ports


async def _security_groups(s: _Step) -> None:
    for g in await s.list("describe_security_groups", "SecurityGroups"):
        cells, ports = _sg_cells(g)
        found = s.add(s.arn("security-group", g["GroupId"]), g.get("GroupName") or g["GroupId"],
                      "ec2:security-group", tags=_tags(g.get("Tags")), props=g, cells=cells,
                      facts={"open_ports": ports})  # fmt: skip
        perms = g.get("IpPermissions") or []
        plain = len(perms) <= 1 and not any(p.get("IpRanges") or p.get("Ipv6Ranges") for p in perms)
        vpc = g.get("VpcId")
        if (
            g.get("GroupName") == "default"
            and vpc in s.defaults
            and plain
            and not _user_tags(found.tags)
        ):
            _made(found, "Part of the default VPC AWS made (default security group).",
                  s.arn("vpc", vpc))  # fmt: skip


async def _interfaces(s: _Step) -> None:
    for n in await s.list("describe_network_interfaces", "NetworkInterfaces"):
        nid, att = n["NetworkInterfaceId"], n.get("Attachment") or {}
        found = s.add(s.arn("network-interface", nid), nid, "ec2:network-interface",
                      state=n.get("Status"), tags=_tags(n.get("TagSet")), props=n,
                      ips=[n.get("PrivateIpAddress"), pick(n, "Association.PublicIp")])  # fmt: skip
        kind = n.get("InterfaceType")
        if n.get("RequesterManaged") or kind not in (None, "interface"):
            _made(found, f"Made by AWS for {n.get('Description') or kind}.")
        elif att.get("InstanceId") and att.get("DeviceIndex") == 0:
            iid = att["InstanceId"]
            _made(found, f"The network card of instance {iid}.", s.arn("instance", iid))


async def _gateways(s: _Step) -> None:
    for g in await s.list("describe_nat_gateways", "NatGateways"):
        s.add(s.arn("natgateway", g["NatGatewayId"]), g["NatGatewayId"], "ec2:natgateway",
              state=g.get("State"), tags=_tags(g.get("Tags")), created=g.get("CreateTime"),
              props=g, ips=[a.get("PublicIp") for a in g.get("NatGatewayAddresses") or []])  # fmt: skip
    for a in (await s.call("describe_addresses")).get("Addresses") or []:
        rid = a.get("AllocationId") or a.get("PublicIp")
        s.add(s.arn("elastic-ip", rid), a.get("PublicIp") or rid, "ec2:elastic-ip",
              tags=_tags(a.get("Tags")), props=a, ips=[a.get("PublicIp")],
              state="in-use" if a.get("AssociationId") else "unattached")  # fmt: skip
    for e in await s.list("describe_vpc_endpoints", "VpcEndpoints"):
        s.add(s.arn("vpc-endpoint", e["VpcEndpointId"]), e.get("ServiceName") or e["VpcEndpointId"],
              "ec2:vpc-endpoint", state=e.get("State"), tags=_tags(e.get("Tags")),
              created=e.get("CreationTimestamp"), props=e)  # fmt: skip
    for t in await s.list("describe_transit_gateways", "TransitGateways"):
        s.add(t.get("TransitGatewayArn") or s.arn("transit-gateway", t["TransitGatewayId"]),
              t["TransitGatewayId"], "ec2:transit-gateway", state=t.get("State"),
              tags=_tags(t.get("Tags")), created=t.get("CreationTime"), props=t)  # fmt: skip
    for t in await s.list("describe_transit_gateway_attachments", "TransitGatewayAttachments"):
        rid = t["TransitGatewayAttachmentId"]
        s.add(s.arn("transit-gateway-attachment", rid), rid, "ec2:transit-gateway-attachment",
              state=t.get("State"), tags=_tags(t.get("Tags")), created=t.get("CreationTime"),
              props=t)  # fmt: skip


async def _images(s: _Step) -> None:
    for t in await s.list("describe_launch_templates", "LaunchTemplates"):
        s.add(s.arn("launch-template", t["LaunchTemplateId"]),
              t.get("LaunchTemplateName") or t["LaunchTemplateId"], "ec2:launch-template",
              tags=_tags(t.get("Tags")), created=t.get("CreateTime"), props=t)  # fmt: skip
    for n in await s.list("describe_snapshots", "Snapshots", OwnerIds=["self"]):
        found = s.add(s.arn("snapshot", n["SnapshotId"], account=False), n["SnapshotId"],
                      "ec2:snapshot", state=n.get("State"), tags=_tags(n.get("Tags")),
                      created=n.get("StartTime"), props=n)  # fmt: skip
        _made(found, "A snapshot is a point in time backup, so it is not written as code.")
    for i in (await s.call("describe_images", Owners=["self"])).get("Images") or []:
        s.add(s.arn("image", i["ImageId"], account=False), i.get("Name") or i["ImageId"],
              "ec2:image", state=i.get("State"), tags=_tags(i.get("Tags")),
              created=i.get("CreationDate"), props=i)  # fmt: skip


async def _asgs(s: _Step) -> None:
    for g in await s.list("describe_auto_scaling_groups", "AutoScalingGroups"):
        s.add(g["AutoScalingGroupARN"], g["AutoScalingGroupName"], "autoscaling:autoScalingGroup",
              tags=_tags(g.get("Tags")), created=g.get("CreatedTime"), props=g,
              state=g.get("Status") or "active")  # fmt: skip


def _engine(d: dict) -> str:
    return " ".join(x for x in (d.get("Engine"), d.get("EngineVersion")) if x)


def _backups(days) -> str:
    return f"{days} day{'' if days == 1 else 's'}" if days else "Off"


async def _rds(s: _Step) -> None:
    for d in await s.list("describe_db_instances", "DBInstances", "Marker"):
        s.add(d["DBInstanceArn"], d["DBInstanceIdentifier"], "rds:db",
              state=d.get("DBInstanceStatus"), tags=_tags(d.get("TagList")),
              created=d.get("InstanceCreateTime"), props=d,
              cells={"engine": _engine(d), "class": d.get("DBInstanceClass"),
                     "multi_az": d.get("MultiAZ"), "storage": d.get("AllocatedStorage"),
                     "endpoint": pick(d, "Endpoint.Address"),
                     "public": d.get("PubliclyAccessible"),
                     "backups": _backups(d.get("BackupRetentionPeriod"))})  # fmt: skip
    for d in await s.list("describe_db_clusters", "DBClusters", "Marker"):
        s.add(d["DBClusterArn"], d["DBClusterIdentifier"], "rds:cluster", state=d.get("Status"),
              tags=_tags(d.get("TagList")), created=d.get("ClusterCreateTime"), props=d,
              cells={"engine": _engine(d), "multi_az": d.get("MultiAZ"),
                     "storage": d.get("AllocatedStorage"), "endpoint": d.get("Endpoint"),
                     "backups": _backups(d.get("BackupRetentionPeriod"))})  # fmt: skip


async def _lbs(s: _Step) -> None:
    lbs = await s.list("describe_load_balancers", "LoadBalancers", "Marker", out="NextMarker")
    arns = [b["LoadBalancerArn"] for b in lbs]
    tags: dict[str, dict] = {}
    for start in range(0, len(arns), 20):  # describe_tags takes 20 at most
        reply = await s.soft("describe_tags", ResourceArns=arns[start : start + 20])
        for d in reply.get("TagDescriptions") or []:
            tags[d["ResourceArn"]] = _tags(d.get("Tags"))
    groups = await s.list("describe_target_groups", "TargetGroups", "Marker", out="NextMarker")

    async def health(group):
        reply = await s.soft("describe_target_health", TargetGroupArn=group["TargetGroupArn"])
        return group, [
            pick(t, "TargetHealth.State") for t in reply.get("TargetHealthDescriptions") or []
        ]

    targets: dict[str, list] = defaultdict(list)
    for group, states in await s.each(groups, health):
        for lb in group.get("LoadBalancerArns") or []:
            targets[lb] += states

    async def listeners(b):
        reply = await s.soft("describe_listeners", LoadBalancerArn=b["LoadBalancerArn"])
        return reply.get("Listeners") or []

    for b, ls in zip(lbs, await s.each(lbs, listeners), strict=True):
        arn = b["LoadBalancerArn"]
        health_of = targets.get(arn, [])
        s.add(arn, b["LoadBalancerName"], "elasticloadbalancing:loadbalancer",
              state=pick(b, "State.Code"), created=b.get("CreatedTime"), tags=tags.get(arn),
              props=b | {"Listeners": ls},
              cells={"scheme": b.get("Scheme"), "dns": b.get("DNSName"),
                     "listeners": ", ".join(f"{x.get('Protocol')}:{x.get('Port')}" for x in ls)
                     or "none",
                     "targets": f"{health_of.count('healthy')} of {len(health_of)} healthy"
                     if health_of else "none"})  # fmt: skip


# without this filter ACM lists only the two smaller RSA sizes
_KEY_TYPES = ["RSA_1024", "RSA_2048", "RSA_3072", "RSA_4096",
              "EC_prime256v1", "EC_secp384r1", "EC_secp521r1"]  # fmt: skip


async def _certs(s: _Step) -> None:
    listed = await s.list(
        "list_certificates", "CertificateSummaryList", Includes={"keyTypes": _KEY_TYPES}
    )

    async def one(c):
        reply = await s.soft("describe_certificate", CertificateArn=c["CertificateArn"])
        return c | (reply.get("Certificate") or {})

    for c in await s.each(listed, one):
        after = c.get("NotAfter")
        users = [x.split("loadbalancer/", 1)[-1] for x in c.get("InUseBy") or []]
        s.add(c["CertificateArn"], c.get("DomainName") or c["CertificateArn"], "acm:certificate",
              state=c.get("Status"), created=c.get("CreatedAt"), props=c,
              facts={"expires": after.isoformat()} if after else None,
              cells={"in_use_by": ", ".join(users) or "nothing"})  # fmt: skip


def _group_line(g: dict) -> str:
    size = g.get("scalingConfig") or {}
    kinds = ", ".join(g.get("instanceTypes") or [])
    return f"{g['nodegroupName']} ({kinds or 'type unknown'}, {size.get('desiredSize', '?')} nodes)"


async def _eks(s: _Step) -> None:
    async def cluster(name):
        found = (await s.call("describe_cluster", name=name))["cluster"]
        groups = await s.list("list_nodegroups", "nodegroups", "nextToken", clusterName=name)
        described = []
        for g in groups:
            reply = await s.soft("describe_nodegroup", clusterName=name, nodegroupName=g)
            described.append(reply.get("nodegroup") or {"nodegroupName": g})
        return found, described

    names = await s.list("list_clusters", "clusters", "nextToken")
    for c, groups in await s.each(names, cluster):
        name = c.get("name")
        vpc = c.get("resourcesVpcConfig") or {}
        access = [w for w, on in (("public", vpc.get("endpointPublicAccess")),
                                  ("private", vpc.get("endpointPrivateAccess"))) if on]  # fmt: skip
        nodes = sum(pick(g, "scalingConfig.desiredSize") or 0 for g in groups)
        s.add(c.get("arn") or f"arn:aws:eks:{s.region}:{s.scan.acct}:cluster/{name}", name,
              "eks:cluster", state=c.get("status"), tags=_tags(c.get("tags")),
              created=c.get("createdAt"), props=c | {"nodegroups": groups},
              cells={"version": c.get("version"), "endpoint": " and ".join(access) or None,
                     "node_groups": "; ".join(_group_line(g) for g in groups) or "none",
                     "nodes": nodes})  # fmt: skip
        for g in groups:
            if not g.get("nodegroupArn"):
                continue
            size = g.get("scalingConfig") or {}
            s.add(g["nodegroupArn"], g["nodegroupName"], "eks:nodegroup", state=g.get("status"),
                  tags=_tags(g.get("tags")), created=g.get("createdAt"), props=g,
                  cells={"cluster": name, "instance_types": ", ".join(g.get("instanceTypes") or []),
                         "sizes": f"{size.get('minSize')}, {size.get('desiredSize')}, "
                                  f"{size.get('maxSize')}",
                         "nodes": size.get("desiredSize")})  # fmt: skip


# The other regional services: list calls, a describe only where the list leaves out what the
# inventory shows.


async def _lambdas(s: _Step) -> None:
    for f in await s.list("list_functions", "Functions", "Marker", out="NextMarker"):
        s.add(f["FunctionArn"], f["FunctionName"], "lambda:function", state=f.get("State"),
              props=f)  # fmt: skip


async def _ecs(s: _Step) -> None:
    arns = await s.list("list_clusters", "clusterArns", "nextToken")
    for start in range(0, len(arns), 100):
        reply = await s.call(
            "describe_clusters", clusters=arns[start : start + 100], include=["TAGS"]
        )
        for c in reply.get("clusters") or []:
            s.add(c["clusterArn"], c["clusterName"], "ecs:cluster", state=c.get("status"),
                  tags=_tags(c.get("tags")), props=c)  # fmt: skip

    async def services(cluster):
        listed = await s.list("list_services", "serviceArns", "nextToken", cluster=cluster)
        out = []
        for start in range(0, len(listed), 10):
            reply = await s.call("describe_services", cluster=cluster,
                                 services=listed[start : start + 10], include=["TAGS"])  # fmt: skip
            out += reply.get("services") or []
        return out

    for group in await s.each(arns, services):
        for v in group:
            s.add(v["serviceArn"], v["serviceName"], "ecs:service", state=v.get("status"),
                  tags=_tags(v.get("tags")), created=v.get("createdAt"), props=v)  # fmt: skip
    families = await s.list(
        "list_task_definition_families", "families", "nextToken", status="ACTIVE"
    )

    async def latest(family):
        return await s.soft("describe_task_definition", taskDefinition=family, include=["TAGS"])

    for reply in await s.each(families, latest):
        t = reply.get("taskDefinition")
        if t:
            s.add(t["taskDefinitionArn"], f"{t.get('family')}:{t.get('revision')}",
                  "ecs:task-definition", state=t.get("status"), tags=_tags(reply.get("tags")),
                  created=t.get("registeredAt"), props=t)  # fmt: skip


async def _ecr(s: _Step) -> None:
    for r in await s.list("describe_repositories", "repositories", "nextToken"):
        s.add(r["repositoryArn"], r["repositoryName"], "ecr:repository",
              created=r.get("createdAt"), props=r)  # fmt: skip


async def _dynamodb(s: _Step) -> None:
    names = await s.list("list_tables", "TableNames", "ExclusiveStartTableName",
                         out="LastEvaluatedTableName")  # fmt: skip

    async def one(name):
        return (await s.soft("describe_table", TableName=name)).get("Table") or {"TableName": name}

    for t in await s.each(names, one):
        name = t["TableName"]
        arn = t.get("TableArn") or f"arn:aws:dynamodb:{s.region}:{s.scan.acct}:table/{name}"
        s.add(arn, name, "dynamodb:table", state=t.get("TableStatus"),
              created=t.get("CreationDateTime"), props=t)  # fmt: skip


async def _elasticache(s: _Step) -> None:
    for c in await s.list("describe_cache_clusters", "CacheClusters", "Marker"):
        s.add(c["ARN"], c["CacheClusterId"], "elasticache:cluster",
              state=c.get("CacheClusterStatus"), created=c.get("CacheClusterCreateTime"),
              props=c)  # fmt: skip


async def _sqs(s: _Step) -> None:
    # shortcut: queue attributes are not read (one call per queue), read them when a column needs them
    for url in await s.list("list_queues", "QueueUrls", MaxResults=1000):
        name = url.rstrip("/").rsplit("/", 1)[-1]
        s.add(f"arn:aws:sqs:{s.region}:{s.scan.acct}:{name}", name, "sqs:queue",
              props={"QueueUrl": url})  # fmt: skip


async def _sns(s: _Step) -> None:
    for t in await s.list("list_topics", "Topics"):
        s.add(t["TopicArn"], t["TopicArn"].rsplit(":", 1)[-1], "sns:topic", props=t)


async def _events(s: _Step) -> None:
    for r in await s.list("list_rules", "Rules"):
        s.add(r["Arn"], r["Name"], "events:rule", state=r.get("State"), props=r)


async def _states(s: _Step) -> None:
    for m in await s.list("list_state_machines", "stateMachines", "nextToken"):
        s.add(m["stateMachineArn"], m["name"], "states:stateMachine",
              created=m.get("creationDate"), props=m)  # fmt: skip


async def _rest_apis(s: _Step) -> None:
    for a in await s.list("get_rest_apis", "items", "position"):
        s.add(f"arn:aws:apigateway:{s.region}::/restapis/{a['id']}", a.get("name") or a["id"],
              "apigateway:restapis", tags=_tags(a.get("tags")), created=a.get("createdDate"),
              props=a)  # fmt: skip


async def _http_apis(s: _Step) -> None:
    for a in await s.list("get_apis", "Items", service="apigatewayv2"):
        s.add(f"arn:aws:apigateway:{s.region}::/apis/{a['ApiId']}", a.get("Name") or a["ApiId"],
              "apigateway:apis", tags=_tags(a.get("Tags")), created=a.get("CreatedDate"),
              props=a)  # fmt: skip


async def _waf(s: _Step) -> None:
    for w in await s.list("list_web_acls", "WebACLs", "NextMarker", Scope="REGIONAL"):
        s.add(w["ARN"], w["Name"], "wafv2:webacl", props=w)


async def _kms(s: _Step) -> None:
    keys = await s.list("list_keys", "Keys", "Marker", out="NextMarker")
    aliases = await s.list("list_aliases", "Aliases", "Marker", out="NextMarker")
    named: dict[str, list[str]] = defaultdict(list)
    for a in aliases:
        if a.get("TargetKeyId"):
            named[a["TargetKeyId"]].append(a["AliasName"])
    for k in keys:
        names = named.get(k["KeyId"], [])
        found = s.add(k["KeyArn"], (names or [k["KeyId"]])[0], "kms:key",
                      props=k | {"Aliases": names})  # fmt: skip
        if any(n.startswith("alias/aws/") for n in names):
            _made(found, "AWS managed key, made by AWS for a service.")


async def _secrets(s: _Step) -> None:
    # list_secrets gives metadata only: secret values are never read
    for x in await s.list("list_secrets", "SecretList"):
        s.add(x["ARN"], x["Name"], "secretsmanager:secret", tags=_tags(x.get("Tags")),
              created=x.get("CreatedDate"), props=x)  # fmt: skip


async def _alarms(s: _Step) -> None:
    params: dict = {"AlarmTypes": ["MetricAlarm", "CompositeAlarm"]}
    while True:
        reply = await s.call("describe_alarms", **params)
        for key in ("MetricAlarms", "CompositeAlarms"):
            for a in reply.get(key) or []:
                s.add(a["AlarmArn"], a["AlarmName"], "cloudwatch:alarm",
                      state=a.get("StateValue"), props=a)  # fmt: skip
        if not reply.get("NextToken"):
            return
        params["NextToken"] = reply["NextToken"]


async def _log_groups(s: _Step) -> None:
    for g in await s.list("describe_log_groups", "logGroups", "nextToken"):
        arn = g.get("logGroupArn") or str(g.get("arn", "")).removesuffix(":*")
        s.add(arn, g["logGroupName"], "logs:log-group", created=g.get("creationTime"), props=g)


async def _efs(s: _Step) -> None:
    for f in await s.list("describe_file_systems", "FileSystems", "Marker", out="NextMarker"):
        s.add(f["FileSystemArn"], f.get("Name") or f["FileSystemId"],
              "elasticfilesystem:file-system", state=f.get("LifeCycleState"),
              tags=_tags(f.get("Tags")), created=f.get("CreationTime"), props=f)  # fmt: skip


async def _backup(s: _Step) -> None:
    for p in await s.list("list_backup_plans", "BackupPlansList"):
        s.add(p["BackupPlanArn"], p.get("BackupPlanName") or p["BackupPlanId"],
              "backup:backup-plan", created=p.get("CreationDate"), props=p)  # fmt: skip
    for v in await s.list("list_backup_vaults", "BackupVaultList"):
        s.add(v["BackupVaultArn"], v["BackupVaultName"], "backup:backup-vault",
              created=v.get("CreationDate"), props=v)  # fmt: skip


# Global services, read once from the first region.


async def _iam(s: _Step) -> None:
    for r in await s.list("list_roles", "Roles", "Marker"):
        found = s.add(r["Arn"], r["RoleName"], "iam:role", created=r.get("CreateDate"), props=r)
        if str(r.get("Path", "")).startswith("/aws-service-role/"):
            _made(found, "Service-linked role, made by AWS for a service.")
    for u in await s.list("list_users", "Users", "Marker"):
        s.add(u["Arn"], u["UserName"], "iam:user", created=u.get("CreateDate"), props=u)
    for p in await s.list("list_policies", "Policies", "Marker", Scope="Local"):
        s.add(p["Arn"], p["PolicyName"], "iam:policy", created=p.get("CreateDate"), props=p)


_ADMIN_POLICY = "AdministratorAccess"


def _iso(value) -> str | None:
    when = parse_time(value)
    return when.isoformat() if when else None


def _latest(*values) -> str | None:
    """The newest of some times, as ISO text; the report's "N/A" and "no_information" count as none."""
    whens = [w for v in values if (w := parse_time(v))]
    return max(whens).isoformat() if whens else None


async def _credentials(s: _Step) -> None:
    """Who has a password, MFA and keys, and when each was last used, for the identity read.
    Free, and part of ReadOnlyAccess. Keeps the last 4 characters of a key id, never the id, and
    never a secret. Reads here are quiet: a refusal does not turn the IAM listing into "denied"
    (Compliance and the grade read that); it becomes the `iam-credentials` coverage row, and the
    identity read says Not checked.
    shortcut: admin means AdministratorAccess attached to the user itself, not through a group;
    read group memberships when that misses admins in use."""
    users = {u.name: u for u in s.found if u.type == "iam:user"}
    bad: list[CloudError] = []
    denied: list[str] = []

    async def quiet(op: str, **params) -> dict:
        try:
            return await s.call(op, **params)
        except _Refused as exc:
            denied.append(exc.action)
            bad.append(exc.error)
        except CloudError as exc:
            if exc.status == 401:
                raise
            bad.append(exc)
        return {}

    report = {}
    for attempt in range(5):
        if (await quiet("generate_credential_report")).get("State") == "COMPLETE":
            body = (await quiet("get_credential_report")).get("Content") or b""
            text_ = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
            report = {r["user"]: r for r in csv.DictReader(io.StringIO(text_))}
            break
        if bad or attempt == 4:
            break
        await s.scan.ctx.sleep(2)
    if root := report.get("<root_account>"):
        used = _latest(root.get("password_last_used"), root.get("access_key_1_last_used_date"),
                       root.get("access_key_2_last_used_date"))  # fmt: skip
        keys = sum(root.get(f"access_key_{n}_active") == "true" for n in (1, 2))
        found = s.add(f"arn:aws:iam::{s.scan.acct}:root", "root", "iam:root",
                      facts={"identity": {"last_used": used, "mfa": root.get("mfa_active") == "true",
                                          "keys": keys}})  # fmt: skip
        _made(found, "The account's root user, not a resource.")

    async def one(user: Found) -> None:
        row = report.get(user.name)
        keys = []
        listed = await quiet("list_access_keys", UserName=user.name)
        for k in listed.get("AccessKeyMetadata") or []:
            last = (await quiet("get_access_key_last_used", AccessKeyId=k["AccessKeyId"])).get(
                "AccessKeyLastUsed"
            ) or {}
            keys.append({"hint": k["AccessKeyId"][-4:], "created": _iso(k.get("CreateDate")),
                         "last_used": _iso(last.get("LastUsedDate")),
                         "active": k.get("Status") == "Active"})  # fmt: skip
        attached = (await quiet("list_attached_user_policies", UserName=user.name)).get(
            "AttachedPolicies"
        ) or []
        user.facts["identity"] = {
            "console": row["password_enabled"] == "true" if row else None,
            "mfa": row["mfa_active"] == "true" if row else None,
            "admin": any(p.get("PolicyName") == _ADMIN_POLICY for p in attached),
            "last_used": _latest(row and row.get("password_last_used"),
                                 *(k["last_used"] for k in keys)),
            "keys": keys,
        }  # fmt: skip

    if not bad:  # one refusal ends it: the same login would be refused for every user
        await s.each(list(users.values()), one)
    status = "denied" if denied else "failed" if bad or not report else "read"
    s.scan.coverage.append({
        "service": "iam-credentials", "region": "global", "status": status, "count": len(users),
        "action": ", ".join(dict.fromkeys(denied)) or None,
        "message": None if status == "read" else (bad[0].message if bad else "AWS was still writing the IAM credential report. Scan again in a few minutes."),
    })  # fmt: skip


async def _zones(s: _Step) -> None:
    for z in await s.list("list_hosted_zones", "HostedZones", "Marker", out="NextMarker"):
        zid = z["Id"].rsplit("/", 1)[-1]
        s.add(f"arn:aws:route53:::hostedzone/{zid}", z["Name"].rstrip("."), "route53:hostedzone",
              props=z)  # fmt: skip


async def _cloudfront(s: _Step) -> None:
    params: dict = {}
    while True:
        page = (await s.call("list_distributions", **params)).get("DistributionList") or {}
        for d in page.get("Items") or []:
            s.add(d["ARN"], d.get("DomainName") or d["Id"], "cloudfront:distribution",
                  state=d.get("Status"), props=d)  # fmt: skip
        if not page.get("NextMarker"):
            return
        params["Marker"] = page["NextMarker"]


async def _buckets(s: _Step) -> None:
    # S3 requests are billed: one listing per scan, and only when Resource Explorer is off.
    # A bucket's settings (public, versioning, encryption) are read when its detail is opened.
    # AWS names each bucket's region only when the listing is paged
    for b in await s.list("list_buckets", "Buckets", "ContinuationToken", MaxBuckets=1000):
        s.add(f"arn:aws:s3:::{b['Name']}", b["Name"], "s3:bucket", created=b.get("CreationDate"),
              props=b).region = b.get("BucketRegion")  # fmt: skip


REGIONAL = {
    "ec2": [_instances, _volumes, _networks, _security_groups, _interfaces, _gateways, _images],
    "autoscaling": [_asgs], "rds": [_rds], "elbv2": [_lbs], "acm": [_certs], "eks": [_eks],
    "lambda": [_lambdas], "ecs": [_ecs], "ecr": [_ecr], "dynamodb": [_dynamodb],
    "elasticache": [_elasticache], "sqs": [_sqs], "sns": [_sns], "events": [_events],
    "stepfunctions": [_states], "apigateway": [_rest_apis, _http_apis], "wafv2": [_waf],
    "kms": [_kms], "secretsmanager": [_secrets], "cloudwatch": [_alarms], "logs": [_log_groups],
    "efs": [_efs], "backup": [_backup],
}  # fmt: skip
GLOBAL = {"iam": [_iam, _credentials], "route53": [_zones], "cloudfront": [_cloudfront]}


def type_of(arn: str) -> str:
    """The `service:type` of an ARN no read covered: arn:aws:ec2:r:a:natgateway/x is
    ec2:natgateway."""
    parts = arn.split(":", 5)
    if len(parts) < 6:
        return "unknown"
    service, rest = parts[2], parts[5]
    special = {"s3": "bucket", "sqs": "queue", "sns": "topic"}
    if service in special:
        return f"{service}:{special[service]}"
    if rest.startswith("/"):
        return f"{service}:{rest.split('/')[1]}"
    if service == "wafv2":
        return "wafv2:webacl" if "/webacl/" in rest else f"wafv2:{rest.split('/')[1]}"
    return f"{service}:{rest.replace(':', '/').split('/')[0]}"


async def _search(s: _Step) -> None:
    """Resource Explorer: every resource of the account, with tags."""
    for r in await s.list("list_resources", "Resources", MaxResults=1000):
        tags = {}
        for prop in r.get("Properties") or []:
            if prop.get("Name") == "tags":
                tags = _tags(prop.get("Data"))
        region = r.get("Region")
        s.scan.tags[r["Arn"]] = (
            tags,
            r.get("ResourceType"),
            None if region == "global" else region,
        )


async def _tagging(s: _Step) -> None:
    for r in await s.list("get_resources", "ResourceTagMappingList", "PaginationToken",
                          service="resourcegroupstaggingapi", ResourcesPerPage=100):  # fmt: skip
        s.scan.tags[r["ResourceARN"]] = (_tags(r.get("Tags")), None, s.region)


async def _enabled(s: _Step, wanted: list[str]) -> dict[str, bool]:
    """Which of the wanted regions the account has turned on; unknown counts as on."""
    try:
        listed = (await s.call("describe_regions", AllRegions=True)).get("Regions") or []
    except (_Refused, CloudError) as exc:
        if isinstance(exc, CloudError) and exc.status == 401:
            raise
        return dict.fromkeys(wanted, True)
    on = {r["RegionName"]: r.get("OptInStatus") != "not-opted-in" for r in listed}
    return {r: on.get(r, True) for r in wanted}


async def collect(ctx: Ctx) -> Collected:
    creds, keys = await _keys(ctx)
    acct, wanted = ctx.account["scope"], creds["regions"]
    scan = _Scan(ctx, keys, acct, wanted[0])
    ctx.phase("Finding the regions")
    enabled = await _enabled(_Step(scan, "ec2", wanted[0]), wanted)
    plan = [(service, region, reads, enabled[region])
            for region in wanted for service, reads in REGIONAL.items()]  # fmt: skip
    plan += [(service, "global", reads, True) for service, reads in GLOBAL.items()]
    plan.append(("resource-explorer-2", "global", [_search], True))
    for service, region, _reads, on in plan:
        ctx.step(service, region, "waiting" if on else "not_enabled", None)
    ctx.phase(f"Reading {len(plan)} services and regions")
    notices: list[Notice] = []
    lost_search = False
    try:
        async with asyncio.TaskGroup() as group:
            for service, region, reads, on in plan:
                group.create_task(scan.run(service, region, reads, on))
        search = next(c for c in scan.coverage if c["service"] == "resource-explorer-2")
        if search["status"] != "read":
            # an index that does not exist answers 404 or 400; in an outage it just failed
            if search["status"] == "failed" and scan.search_status not in (400, 404):
                lost_search = True
            else:
                if search["status"] == "failed" and any(
                    c["status"] == "read" for c in scan.coverage
                ):
                    search["status"], search["message"] = "not_enabled", _RE_OFF.message
                    ctx.step("resource-explorer-2", "global", "not_enabled", None)
                lost_search = search["status"] == "denied"  # it showed nothing either
                notices.append(_RE_OFF)
            ctx.phase("Reading tags")
            ctx.step("s3", "global", "waiting", None)
            for region in wanted:
                ctx.step("tagging", region, "waiting" if enabled[region] else "not_enabled", None)
            async with asyncio.TaskGroup() as group:
                group.create_task(scan.run("s3", "global", [_buckets], True))
                for region in wanted:
                    group.create_task(scan.run("tagging", region, [_tagging], enabled[region]))
    except* CloudError as failed:
        raise failed.exceptions[0] from None
    before = len(scan.found)
    found = _finish(scan)
    for c in scan.coverage:  # what only the search or the tags found counts on that step
        if c["service"] in ("resource-explorer-2", "tagging") and c["status"] == "read":
            c["count"] = sum(c["region"] in ("global", f.region) for f in found[before:])
            ctx.step(c["service"], c["region"], "done", c["count"])
    reads = [
        c
        for c in scan.coverage
        if c["service"] not in ("resource-explorer-2", "tagging", "iam-credentials")
    ]
    if scan.refused and not any(c["status"] == "read" for c in reads):
        raise scan.refused
    failed = [c for c in reads if c["status"] == "failed"]
    if failed and not any(c["status"] == "read" for c in reads):  # an outage is not a sync
        error = CloudError(f"Nothing could be read from AWS. {failed[0]['message']}")
        error.coverage = scan.coverage
        raise error
    problems = []
    for region in wanted:
        mine = [c for c in reads if c["region"] == region and c["status"] != "not_enabled"]
        if mine and all(c["status"] == "denied" for c in mine):
            problems.append(f"Region {region}: grant read access (ReadOnlyAccess) in {region}.")
    if not problems and any(c["status"] == "denied" for c in reads):
        problems.append("AWS refused some reads: grant ReadOnlyAccess. Coverage names each action.")
    # shortcut: a failed tag read is not kept, so types only tags find drop out until the next
    # scan; keep them per region too if that shows up in use
    unread = {(_PREFIX.get(c["service"], c["service"]), None if c["region"] == "global" else c["region"])
              for c in reads if c["status"] in ("denied", "failed")}  # fmt: skip
    if any(c["service"] == "iam-credentials" and c["status"] != "read" for c in scan.coverage):
        unread.add(("iam:root", None))  # only the credential report lists the root user
    return Collected(found, 1, notices, problems, scan.coverage,
                     [{"region": r, "enabled": enabled[r]} for r in wanted], unread,
                     only_read=_READ_TYPES if lost_search else None)  # fmt: skip


def _finish(scan: _Scan) -> list[Found]:
    """Adds what only the search saw, fills missing tags, links what AWS made to its parent,
    and marks what another tool owns."""
    found, seen = scan.found, {f.native_id for f in scan.found}
    for arn, (tags, type_, region) in scan.tags.items():
        if arn in seen:
            continue
        seen.add(arn)
        type_ = type_ or type_of(arn)
        name = tags.get("Name") or arn.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
        found.append(Found(arn, name, type_, KIND.get(type_), scan.acct, region, None, tags))
    for f in found:
        if not f.tags and f.native_id in scan.tags:
            f.tags = scan.tags[f.native_id][0]
            f.name = f.tags.get("Name") or f.name
    _link(found)
    for f in found:
        if f.ownership is None and (why := owned_elsewhere(f.tags)):
            f.ownership, f.reason = "elsewhere", why
    return found


def _link(found: list[Found]) -> None:
    by_type: dict[str, list[Found]] = defaultdict(list)
    for f in found:
        by_type[f.type].append(f)
    asgs = {f.name: f for f in by_type["autoscaling:autoScalingGroup"]}
    asgs.update({pick(f.props or {}, "AutoScalingGroupName"): f for f in asgs.values()})
    groups = {(f.cells.get("cluster"), f.name): f for f in by_type["eks:nodegroup"]}
    group_of_asg = {
        a.get("name"): g
        for g in by_type["eks:nodegroup"]
        for a in pick(g.props or {}, "resources.autoScalingGroups") or []
    }
    for f in by_type["autoscaling:autoScalingGroup"]:
        g = group_of_asg.get(pick(f.props or {}, "AutoScalingGroupName")) or groups.get(
            (f.tags.get("eks:cluster-name"), f.tags.get("eks:nodegroup-name"))
        )
        if g:
            _made(f, f"Made by EKS node group {g.name}.", g.native_id)
    for f in by_type["ec2:instance"]:
        g = groups.get((f.tags.get("eks:cluster-name"), f.tags.get("eks:nodegroup-name")))
        asg = asgs.get(f.tags.get("aws:autoscaling:groupName"))
        if g:
            _made(f, f"Made by EKS node group {g.name}.", g.native_id)
        elif asg:
            _made(f, f"Made by Auto Scaling group {asg.name}.", asg.native_id)
        elif f.tags.get("aws:autoscaling:groupName"):
            _made(f, f"Made by Auto Scaling group {f.tags['aws:autoscaling:groupName']}.")
    # requester-managed network cards: their parent, where AWS names it
    card_owner: dict[str, Found] = {}
    for f in by_type["ec2:natgateway"]:
        for a in pick(f.props or {}, "NatGatewayAddresses") or []:
            card_owner[a.get("NetworkInterfaceId")] = f
    for f in by_type["ec2:vpc-endpoint"]:
        for card in pick(f.props or {}, "NetworkInterfaceIds") or []:
            card_owner[card] = f
    lbs = {
        f.native_id.split("loadbalancer/", 1)[-1]: f
        for f in by_type["elasticloadbalancing:loadbalancer"]
    }
    attached: dict[str, int] = defaultdict(int)
    for f in by_type["ec2:network-interface"]:
        props = f.props or {}
        for g in props.get("Groups") or []:
            attached[g.get("GroupId")] += 1
        if f.ownership and f.parent is None:
            desc = str(props.get("Description") or "")
            parent = card_owner.get(props.get("NetworkInterfaceId")) or (
                lbs.get(desc.removeprefix("ELB ")) if desc.startswith("ELB ") else None
            )
            if parent:
                f.parent = parent.native_id
    for f in by_type["ec2:security-group"]:
        n = attached.get((f.props or {}).get("GroupId"), 0)
        f.cells["attached_to"] = f"{n} network interface{'' if n == 1 else 's'}"
    # each EKS cluster's version against the newest one in the account
    clusters = by_type["eks:cluster"]
    versions = [_minor(f.cells.get("version")) for f in clusters]
    newest = max((v for v in versions if v), default=None)
    for f, v in zip(clusters, versions, strict=True):
        if v and newest and v < newest:
            gap = f"{newest[1] - v[1]} behind" if newest[0] == v[0] else "behind"
            f.cells["version"] = f"{f.cells['version']} ({gap} {newest[0]}.{newest[1]})"


def _minor(version) -> tuple[int, int] | None:
    try:
        major, minor = str(version).split(".")[:2]
        return int(major), int(minor)
    except ValueError:
        return None


_FIELDS = {
    "ec2:instance": [("Instance type", "InstanceType"), ("State", "State.Name"),
                     ("Private IP", "PrivateIpAddress"), ("Public IP", "PublicIpAddress"),
                     ("Image", "ImageId"), ("VPC", "VpcId"), ("Subnet", "SubnetId"),
                     ("Key pair", "KeyName"), ("Launched", "LaunchTime")],
    "ec2:volume": [("State", "State"), ("Size (GiB)", "Size"), ("Type", "VolumeType"),
                   ("Encrypted", "Encrypted"), ("Zone", "AvailabilityZone"),
                   ("Attached to", "Attachments.0.InstanceId")],
    "ec2:vpc": [("State", "State"), ("CIDR", "CidrBlock"), ("Default", "IsDefault")],
    "ec2:subnet": [("State", "State"), ("CIDR", "CidrBlock"), ("VPC", "VpcId"),
                   ("Zone", "AvailabilityZone"), ("Free addresses", "AvailableIpAddressCount")],
    "ec2:security-group": [("Name", "GroupName"), ("Description", "Description"), ("VPC", "VpcId")],
    "rds:db": [("Status", "DBInstanceStatus"), ("Engine", "Engine"), ("Version", "EngineVersion"),
               ("Class", "DBInstanceClass"), ("Storage (GiB)", "AllocatedStorage"),
               ("Endpoint", "Endpoint.Address"), ("Multi-AZ", "MultiAZ"),
               ("Public", "PubliclyAccessible"), ("Backup retention (days)", "BackupRetentionPeriod")],
    "rds:cluster": [("Status", "Status"), ("Engine", "Engine"), ("Version", "EngineVersion"),
                    ("Class", "DBClusterInstanceClass"), ("Storage (GiB)", "AllocatedStorage"),
                    ("Endpoint", "Endpoint"), ("Multi-AZ", "MultiAZ"),
                    ("Backup retention (days)", "BackupRetentionPeriod")],
    "elasticloadbalancing:loadbalancer": [("State", "State.Code"), ("Type", "Type"),
                                          ("Scheme", "Scheme"), ("DNS name", "DNSName"),
                                          ("VPC", "VpcId")],
    "route53:hostedzone": [("Name", "HostedZone.Name"), ("Records", "HostedZone.ResourceRecordSetCount"),
                           ("Private", "HostedZone.Config.PrivateZone")],
    "acm:certificate": [("Domain", "DomainName"), ("Status", "Status"), ("Issuer", "Issuer"),
                        ("Valid from", "NotBefore"), ("Expires", "NotAfter"),
                        ("In use by", "InUseBy")],
    "eks:cluster": [("Status", "status"), ("Version", "version"), ("Endpoint", "endpoint"),
                    ("Platform", "platformVersion")],
}  # fmt: skip


def _sg_rows(sg: dict) -> list[list[str]]:
    rows = []
    for key, out in (("IpPermissions", False), ("IpPermissionsEgress", True)):
        for p in sg.get(key) or []:
            lo, hi = p.get("FromPort"), p.get("ToPort")
            ports = None if lo is None else str(lo) if lo == hi else f"{lo}-{hi}"
            peers = (
                [r["CidrIp"] for r in p.get("IpRanges") or []]
                + [r["CidrIpv6"] for r in p.get("Ipv6Ranges") or []]
                + [r["GroupId"] for r in p.get("UserIdGroupPairs") or []]
                + [r["PrefixListId"] for r in p.get("PrefixListIds") or []]
            )
            rows.append(rule_row(out, True, p.get("IpProtocol"), ports, peers))
    return rows


async def detail(ctx: Ctx, found: Stored) -> Detail:
    creds, keys = await _keys(ctx)
    region = found.region or creds["regions"][0]
    ctx.phase(f"Reading {found.name}")
    t, arn = found.type, found.native_id
    rid = arn.rsplit("/", 1)[-1].rsplit(":", 1)[-1]

    async def one(service, op, key, **kw):
        reply = await _call(ctx, keys, service, op, region, f"read {found.name}", **kw)
        return reply[key][0] if key else reply

    async def extra(op, key, **kw):
        """A second read that only adds to the detail: when refused, its part is left out."""
        try:
            return (await _call(ctx, keys, "ec2", op, region, f"read {found.name}", **kw))[key]
        except CloudError as exc:
            if exc.status in _DENIED or _refused(exc):
                return []
            raise

    sections, facts = [], {}
    if t == "ec2:instance":
        raw = (await one("ec2", "describe_instances", "Reservations", InstanceIds=[rid]))[
            "Instances"
        ][0]
        maps = raw.get("BlockDeviceMappings") or []
        facts["disks"] = len(maps)
        if maps:
            ids = [i for m in maps if (i := pick(m, "Ebs.VolumeId"))]
            volumes = await extra("describe_volumes", "Volumes", VolumeIds=ids) if ids else []
            sizes = {v["VolumeId"]: str(v.get("Size") or "") for v in volumes}
            rows = [
                [m.get("DeviceName", ""), vid, sizes.get(vid, "")]
                for m in maps
                for vid in [pick(m, "Ebs.VolumeId") or ""]
            ]
            columns = ["Device", "Volume", "Size (GiB)"]
            sections.append({"title": "Attached disks", "columns": columns, "rows": rows})
        if gids := [g["GroupId"] for g in raw.get("SecurityGroups") or [] if g.get("GroupId")]:
            groups = await extra("describe_security_groups", "SecurityGroups", GroupIds=gids)
            sections += firewall_section([row for g in groups for row in _sg_rows(g)])
    elif t == "ec2:volume":
        raw = await one("ec2", "describe_volumes", "Volumes", VolumeIds=[rid])
    elif t == "ec2:vpc":
        raw = await one("ec2", "describe_vpcs", "Vpcs", VpcIds=[rid])
        rows = []
        for p in await extra("describe_vpc_peering_connections", "VpcPeeringConnections"):
            a, b = p.get("RequesterVpcInfo") or {}, p.get("AccepterVpcInfo") or {}
            if rid in (a.get("VpcId"), b.get("VpcId")):
                other = b if a.get("VpcId") == rid else a
                rows.append([p.get("VpcPeeringConnectionId", ""), other.get("VpcId", ""),
                             other.get("CidrBlock", ""), pick(p, "Status.Code") or ""])  # fmt: skip
        if rows:
            columns = ["Peering", "Other VPC", "CIDR", "Status"]
            sections.append({"title": "Peerings", "columns": columns, "rows": rows})
    elif t == "ec2:subnet":
        raw = await one("ec2", "describe_subnets", "Subnets", SubnetIds=[rid])
    elif t == "ec2:security-group":
        raw = await one("ec2", "describe_security_groups", "SecurityGroups", GroupIds=[rid])
        sections = firewall_section(_sg_rows(raw))
    elif t == "rds:db":
        raw = await one("rds", "describe_db_instances", "DBInstances", DBInstanceIdentifier=rid)
    elif t == "rds:cluster":
        raw = await one("rds", "describe_db_clusters", "DBClusters", DBClusterIdentifier=rid)
        if str(raw.get("Engine")).startswith("aurora"):
            raw = {**raw, "AllocatedStorage": None}  # AWS always answers 1 here for Aurora
    elif t == "elasticloadbalancing:loadbalancer":
        raw = await one("elbv2", "describe_load_balancers", "LoadBalancers", LoadBalancerArns=[arn])
        listeners = (await one("elbv2", "describe_listeners", None, LoadBalancerArn=arn))[
            "Listeners"
        ]
        rows = [[str(x.get("Protocol", "")), str(x.get("Port", ""))] for x in listeners]
        if rows:
            sections.append({"title": "Listeners", "columns": ["Protocol", "Port"], "rows": rows})
    elif t == "route53:hostedzone":
        raw = await one("route53", "get_hosted_zone", None, Id=rid)
    elif t == "acm:certificate":
        raw = (await one("acm", "describe_certificate", None, CertificateArn=arn))["Certificate"]
        if raw.get("NotAfter"):
            facts["expires"] = raw["NotAfter"].isoformat()
    elif t == "eks:cluster":
        raw = (await one("eks", "describe_cluster", None, name=rid))["cluster"]
    elif t == "s3:bucket":
        raw, facts = await _bucket(ctx, keys, region, rid, found.name)
        wanted = [("Region", "region"), ("Public", "public"), ("Versioning", "versioning"),
                  ("Encryption", "encryption")]  # fmt: skip
        return Detail(fields_from(raw, wanted), [], facts)
    else:
        return Detail([], rich=False)
    return Detail(fields_from(raw, _FIELDS[t]), sections, facts)


async def _bucket(ctx, keys, region, name, label):
    async def tolerant(op, **kw):
        try:
            return await _call(ctx, keys, "s3", op, region, f"read {label}", Bucket=name, **kw)
        except CloudError as exc:
            if exc.status in (*_DENIED, 404):
                return None
            raise

    loc = (await tolerant("get_bucket_location") or {}).get("LocationConstraint")
    where = "eu-west-1" if loc == "EU" else loc or "us-east-1"
    block = (await tolerant("get_public_access_block") or {}).get(
        "PublicAccessBlockConfiguration"
    ) or {}
    status = (await tolerant("get_bucket_policy_status") or {}).get("PolicyStatus") or {}
    facts = {"public": None}  # read, and still unknown unless one of these says
    # these two close a public ACL or policy; the other two only stop new public grants
    if block.get("IgnorePublicAcls") and block.get("RestrictPublicBuckets"):
        facts["public"] = False
    elif status.get("IsPublic"):
        facts["public"] = True
    elif block.get("IgnorePublicAcls") and "IsPublic" in status:
        facts["public"] = False
    # shortcut: bucket ACLs are not read, so a policy that is not public says nothing unless they
    # are ignored; add get_bucket_acl if unknown is too common
    versions = await tolerant("get_bucket_versioning")
    encryption = await tolerant("get_bucket_encryption") or {}
    return {
        "region": where,
        "public": text(facts.get("public")),
        # None is a refused read: no cell, never "off"
        "versioning": None
        if versions is None
        else "on"
        if versions.get("Status") == "Enabled"
        else "off",
        "encryption": pick(
            encryption,
            "ServerSideEncryptionConfiguration.Rules.0.ApplyServerSideEncryptionByDefault.SSEAlgorithm",
        ),
    }, facts
