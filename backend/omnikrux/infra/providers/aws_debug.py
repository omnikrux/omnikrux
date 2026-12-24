"""AWS debug reads (L2). Path check: security groups, network ACLs and route tables. What changed:
CloudTrail LookupEvents. Health: EC2 status checks, RDS status, target health. Access: bucket
policies and customer managed IAM policies. All free reads: never CloudWatch metrics, never
Reachability Analyzer or Network Access Analyzer."""

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from urllib.parse import unquote

from omnikrux.cloud.http import CloudError
from omnikrux.infra.net import ALLOW, DENY, UNSURE, End, Layer, Route, Rule, public_ipv6
from omnikrux.infra.providers.aws import _call, _keys
from omnikrux.infra.providers.base import (
    AUDIT_MAX_PAGES,
    Access,
    Block,
    Canvas,
    Check,
    Ctx,
    Event,
    Grant,
    Health,
    History,
    Line,
    Stored,
    Unsupported,
    audit_row,
    can_text,
    parse_time,
    pick,
    plain_action,
    redact,
    verb_of,
)

DENIED_CODES = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}
PREFIX = {"elbv2": "elasticloadbalancing"}
WINDOW = "90 days"
TRAIL_GAP = 0.5  # CloudTrail LookupEvents allows 2 calls a second per account
WRITE_PAGES = 20  # pages of 50 write events the watcher reads per region and round
MAX_POLICIES = 200  # shortcut: reads the first 200 attached customer policies, page on if needed
ADMIN = {"AdministratorAccess": "all", "PowerUserAccess": "all"}  # AWS managed, read by name
_trail_slot: dict[str, float] = {}
NLB_CLIENT = ("This network load balancer has no security group and passes the client's address "
              "on, so its targets see the client, not the load balancer.")  # fmt: skip
NO_PATH = "A path check covers EC2 instances, RDS databases and load balancers."
_ACTIONS = {"lookup_events": "read the change history",
            "list_entities_for_policy": "read who uses this policy"}  # fmt: skip


def _grant_for(service: str, op: str) -> str:
    name = "".join(w.title() for w in op.split("_")).replace("Db", "DB")
    return f"Grant {PREFIX.get(service, service)}:{name} to this AWS login."


async def _r(ctx: Ctx, keys, service: str, op: str, region: str, **params) -> dict:
    """One read; a refusal becomes the exact permission to grant."""
    try:
        return await _call(ctx, keys, service, op, region, _ACTIONS.get(op, "read this"), **params)
    except CloudError as exc:
        if exc.status == 403 or exc.code in DENIED_CODES:
            raise CloudError(_grant_for(service, op), status=403, code="no_permission") from None
        raise


async def _pages(ctx, keys, service, op, region, key, token="NextToken", out=None, **params):
    items = []
    while True:
        reply = await _r(ctx, keys, service, op, region, **params)
        items += reply.get(key) or []
        nxt = reply.get(out or token)
        if not nxt:
            return items
        params[token] = nxt


def _rid(arn: str) -> str:
    return arn.rsplit("/", 1)[-1].rsplit(":", 1)[-1]


def _name(raw: dict, fallback: str) -> str:
    return next((t["Value"] for t in raw.get("Tags") or [] if t.get("Key") == "Name"), fallback)


# ---------------------------------------------------------------- network model

_PROTO = {
    "-1": "all",
    "6": "tcp",
    "tcp": "tcp",
    "17": "udp",
    "udp": "udp",
    "1": "icmp",
    "icmp": "icmp",
}


def _proto(value) -> str:
    return _PROTO.get(str(value).lower(), str(value))


def _sg_rules(group: dict, key: str) -> list[Rule]:
    rules = []
    for p in group.get(key) or []:
        proto = _proto(p.get("IpProtocol"))
        lo, hi = p.get("FromPort"), p.get("ToPort")
        ports = (lo, hi) if proto in ("tcp", "udp") and lo is not None and lo >= 0 else None
        peers = (
            [r["CidrIp"] for r in p.get("IpRanges") or []]
            + [r["CidrIpv6"] for r in p.get("Ipv6Ranges") or []]
            + [f"sg:{r['GroupId']}" for r in p.get("UserIdGroupPairs") or []]
            + [f"?the prefix list {r['PrefixListId']}" for r in p.get("PrefixListIds") or []]
        )
        rules.append(Rule(f"security group {group.get('GroupName') or group['GroupId']}", ALLOW,
                          proto, ports, peers))  # fmt: skip
    return rules


def _acl_layer(acl: dict, arn: str) -> Layer:
    ingress, egress = [], []
    for e in acl.get("Entries") or []:
        num = e.get("RuleNumber", 32767)
        ports = pick(e, "PortRange")
        rule = Rule(
            "the default rule (*)" if num == 32767 else f"rule {num}",
            ALLOW if e.get("RuleAction") == "allow" else DENY,
            _proto(e.get("Protocol")),
            (ports["From"], ports["To"]) if ports else None,
            [e.get("CidrBlock") or e.get("Ipv6CidrBlock") or "?an address OmniKrux can't read"],
            num,
            stateless=True,
        )
        (egress if e.get("Egress") else ingress).append(rule)
    return Layer(f"network ACL {_name(acl, acl['NetworkAclId'])}", arn, True, ingress, egress,
                 edge=True)  # fmt: skip


def _route_kind(r: dict) -> tuple[str, str]:
    target = (r.get("GatewayId") or r.get("NatGatewayId") or r.get("VpcPeeringConnectionId")
              or r.get("TransitGatewayId") or r.get("NetworkInterfaceId") or r.get("InstanceId")
              or r.get("EgressOnlyInternetGatewayId") or r.get("LocalGatewayId") or "unknown")  # fmt: skip
    if r.get("State") == "blackhole":
        return target, "blackhole"
    for prefix, kind in (("local", "local"), ("igw-", "internet"), ("eigw-", "internet"),
                         ("nat-", "nat"), ("pcx-", "peering"), ("tgw-", "gateway"),
                         ("vgw-", "gateway"), ("eni-", "appliance"), ("i-", "appliance")):  # fmt: skip
        if target.startswith(prefix):
            return target, kind
    return target, "other"


def _routes(table: dict | None) -> list[Route]:
    out = []
    for r in (table or {}).get("Routes") or []:
        cidr = r.get("DestinationCidrBlock") or r.get("DestinationIpv6CidrBlock")
        target, kind = _route_kind(r)
        if cidr:
            out.append(Route(cidr, target, kind))
        elif r.get("DestinationPrefixListId"):  # unreadable, so the check says unsure
            out.append(Route(f"?a prefix list ({r['DestinationPrefixListId']})", target, kind))
    return out


@dataclass
class _Vpc:
    id: str
    region: str
    acct: str
    subnets: dict[str, dict]
    groups: dict[str, dict]
    acls: dict[str, dict]  # by subnet id
    tables: dict[str, dict | None]  # by subnet id

    def arn(self, kind: str, rid: str) -> str:
        return f"arn:aws:ec2:{self.region}:{self.acct}:{kind}/{rid}"

    def sg_layer(self, ids: list[str]) -> Layer | None:
        groups = [self.groups[i] for i in ids if i in self.groups]
        if not groups:
            return None
        names = ", ".join(g.get("GroupName") or g["GroupId"] for g in groups)
        ingress = [r for g in groups for r in _sg_rules(g, "IpPermissions")]
        egress = [r for g in groups for r in _sg_rules(g, "IpPermissionsEgress")]
        label = "security groups" if len(groups) > 1 else "security group"
        return Layer(f"{label} {names}", self.arn("security-group", groups[0]["GroupId"]), False,
                     ingress, egress)  # fmt: skip

    def end(self, name: str, kind: str, native_id: str, subnet: str, addrs: list[str],
            sgs: list[str], public: bool | None, private_why: str, unsure: list[str] | None = None) -> End:  # fmt: skip
        caveats = list(unsure or [])
        sg = self.sg_layer(sgs)
        # a group that was not found must not leave the answer "reachable" (or "blocked")
        missing = [g for g in sgs if g not in self.groups]
        if missing:
            label = "security groups" if len(missing) > 1 else "security group"
            unread = f"OmniKrux couldn't find the {label} {', '.join(missing)} of {name}."
            caveats.append(unread)
            sg = sg or Layer(f"{label} {', '.join(missing)}",
                             self.arn("security-group", missing[0]), False)  # fmt: skip
            sg.unread = unread
        acl = self.acls.get(subnet)
        acl_layer = _acl_layer(acl, self.arn("network-acl", acl["NetworkAclId"])) if acl else None
        if acl is None:
            caveats.append(f"OmniKrux couldn't find the network ACL of subnet {subnet}.")
        routes = _routes(self.tables.get(subnet))
        to_igw = any(r.cidr == "0.0.0.0/0" and r.target.startswith("igw-") for r in routes)
        if public is not None and not public:
            internet, why = DENY, private_why
        elif not to_igw:
            internet, why = DENY, f"The subnet of {name} has no route to an internet gateway."
        elif public is None:  # unknown stays unknown, never "not public"
            internet, why = UNSURE, f"The cloud didn't say whether {name} is publicly accessible."
        else:
            internet, why = ALLOW, ""
        return End(name, kind, None, native_id, self.id, addrs, {f"sg:{g}" for g in sgs},
                   [x for x in (sg, acl_layer) if x], [x for x in (acl_layer, sg) if x], routes,
                   internet, why, caveats, subnet)  # fmt: skip

    def cidr(self, subnet: str) -> str:
        return (self.subnets.get(subnet) or {}).get("CidrBlock") or "0.0.0.0/0"


_VPC_SECONDS = 30.0
# shortcut: a changed rule shows after 30 s; drop when the cloud's own change events clear this
_vpcs: dict[tuple, tuple[float, asyncio.Task]] = {}


async def _vpc(ctx: Ctx, keys, region: str, vpc_id: str) -> _Vpc:
    """One network's rules and routes, shared by the two ends of a path check and the Access tab."""
    key = (ctx.account["id"], keys.access_key_id, ctx.endpoints.url("aws_ec2", region),
           ctx.aws_call, region, vpc_id)  # fmt: skip
    now = time.monotonic()
    for old in [k for k, (at, _) in _vpcs.items() if now - at > _VPC_SECONDS]:
        del _vpcs[old]
    if key not in _vpcs:
        _vpcs[key] = now, asyncio.ensure_future(_read_vpc(ctx, keys, region, vpc_id))
    task = _vpcs[key][1]
    try:
        return await asyncio.shield(task)
    except Exception:
        _vpcs.pop(key, None)  # a failed read is never kept
        raise


async def _read_vpc(ctx: Ctx, keys, region: str, vpc_id: str) -> _Vpc:
    f = [{"Name": "vpc-id", "Values": [vpc_id]}]
    subnets, groups, acls, tables = await asyncio.gather(
        _pages(ctx, keys, "ec2", "describe_subnets", region, "Subnets", Filters=f),
        _pages(ctx, keys, "ec2", "describe_security_groups", region, "SecurityGroups", Filters=f),
        _pages(ctx, keys, "ec2", "describe_network_acls", region, "NetworkAcls", Filters=f),
        _pages(ctx, keys, "ec2", "describe_route_tables", region, "RouteTables", Filters=f),
    )
    main = next((t for t in tables if any(a.get("Main") for a in t.get("Associations") or [])),
                None)  # fmt: skip
    by_table = {a["SubnetId"]: t for t in tables for a in t.get("Associations") or []
                if a.get("SubnetId")}  # fmt: skip
    by_acl = {a["SubnetId"]: acl for acl in acls for a in acl.get("Associations") or []}
    return _Vpc(
        vpc_id, region, ctx.account["scope"], {s["SubnetId"]: s for s in subnets},
        {g["GroupId"]: g for g in groups}, by_acl,
        {s["SubnetId"]: by_table.get(s["SubnetId"], main) for s in subnets},
    )  # fmt: skip


async def _region_of(ctx, found: Stored) -> tuple[str, object]:
    creds, keys = await _keys(ctx)
    return found.region or creds["regions"][0], keys


async def endpoint(ctx: Ctx, found: Stored) -> list[End]:
    region, keys = await _region_of(ctx, found)
    rid, arn, t = _rid(found.native_id), found.native_id, found.type
    if t == "ec2:instance":
        reply = await _r(ctx, keys, "ec2", "describe_instances", region, InstanceIds=[rid])
        i = reply["Reservations"][0]["Instances"][0]
        if not i.get("VpcId"):
            raise Unsupported("This instance isn't in a VPC.")
        vpc = await _vpc(ctx, keys, region, i["VpcId"])
        sgs = [g["GroupId"] for g in i.get("SecurityGroups") or []]
        why = f"{found.name} has no public address."
        addrs = [f"{i['PrivateIpAddress']}/32"] if i.get("PrivateIpAddress") else []
        ends = [vpc.end(found.name, "vm", arn, i["SubnetId"], addrs, sgs,
                        bool(i.get("PublicIpAddress")), why)]  # fmt: skip
        if not i.get("PublicIpAddress"):
            v6 = [a.get("Ipv6Address") for n in i.get("NetworkInterfaces") or []
                  for a in n.get("Ipv6Addresses") or []]  # fmt: skip
            public_ipv6(ends[0], [i.get("Ipv6Address"), *v6])
    elif t in ("rds:db", "rds:cluster"):
        if t == "rds:db":
            d = (await _r(ctx, keys, "rds", "describe_db_instances", region,
                          DBInstanceIdentifier=rid))["DBInstances"][0]  # fmt: skip
            group = d.get("DBSubnetGroup") or {}
        else:
            d = (await _r(ctx, keys, "rds", "describe_db_clusters", region,
                          DBClusterIdentifier=rid))["DBClusters"][0]  # fmt: skip
            group = (await _r(ctx, keys, "rds", "describe_db_subnet_groups", region,
                              DBSubnetGroupName=d["DBSubnetGroup"]))["DBSubnetGroups"][0]  # fmt: skip
        vpc = await _vpc(ctx, keys, region, group["VpcId"])
        sgs = [g["VpcSecurityGroupId"] for g in d.get("VpcSecurityGroups") or []]
        why = f"{found.name} isn't publicly accessible."
        ends = [vpc.end(found.name, "database", arn, s["SubnetIdentifier"],
                        [vpc.cidr(s["SubnetIdentifier"])], sgs, d.get("PubliclyAccessible"), why)
                for s in group.get("Subnets") or []]  # fmt: skip
    elif t == "elasticloadbalancing:loadbalancer":
        b = (await _r(ctx, keys, "elbv2", "describe_load_balancers", region,
                      LoadBalancerArns=[arn]))["LoadBalancers"][0]  # fmt: skip
        vpc = await _vpc(ctx, keys, region, b["VpcId"])
        sgs = b.get("SecurityGroups") or []
        caveat = [] if sgs or b.get("Type") != "network" else [NLB_CLIENT]
        why = f"{found.name} is an internal load balancer."
        ends = [vpc.end(found.name, "lb", arn, z["SubnetId"], [vpc.cidr(z["SubnetId"])], sgs,
                        b.get("Scheme") == "internet-facing", why, caveat)
                for z in b.get("AvailabilityZones") or []]  # fmt: skip
    else:
        raise Unsupported(NO_PATH)
    for end in ends:
        end.cloud = ctx.account["id"]
    return ends


# ---------------------------------------------------------------- what changed


def _lookup_name(found: Stored) -> str:
    """CloudTrail's ResourceName: the short id for EC2, S3 and Route 53, the ARN otherwise."""
    if found.type.startswith(("ec2:", "s3:", "route53:")):
        return _rid(found.native_id)
    return found.native_id


async def _pace(ctx: Ctx) -> None:
    now = time.monotonic()
    slot = max(now, _trail_slot.get(ctx.account["id"], 0.0) + TRAIL_GAP)
    _trail_slot[ctx.account["id"]] = slot
    if slot > now:
        await ctx.sleep(slot - now)


def _failed(e: dict) -> bool:
    try:
        return bool(json.loads(e.get("CloudTrailEvent") or "{}").get("errorCode"))
    except ValueError:
        return False


def _event(e: dict) -> Event:
    try:
        raw = json.loads(e.get("CloudTrailEvent") or "{}")
    except ValueError:
        raw = {}
    who = e.get("Username") or pick(raw, "userIdentity.arn") or pick(raw, "userIdentity.invokedBy")
    return Event(parse_time(e.get("EventTime")) or datetime.now(UTC), who,
                 plain_action(e.get("EventName") or ""), raw.get("sourceIPAddress"), redact(raw),
                 bool(raw.get("errorCode")))  # fmt: skip


async def history(ctx: Ctx, found: Stored, cursor: str | None) -> History:
    # shortcut: global resources (buckets without a region, DNS zones) are looked up in the first
    # region; CloudTrail keeps global events in us-east-1, so read there too if users miss events
    region, keys = await _region_of(ctx, found)
    params = {
        "LookupAttributes": [
            {"AttributeKey": "ResourceName", "AttributeValue": _lookup_name(found)}
        ],
        "MaxResults": 50,
        "StartTime": datetime.now(UTC) - timedelta(days=90),
    }
    if cursor:
        params["NextToken"] = cursor
    await _pace(ctx)
    reply = await _r(ctx, keys, "cloudtrail", "lookup_events", region, **params)
    events = sorted(
        (_event(e) for e in reply.get("Events") or []), key=lambda e: e.at, reverse=True
    )
    return History(events, reply.get("NextToken"), WINDOW)


async def writes(
    ctx: Ctx, regions: list[str], since: datetime, until: datetime
) -> tuple[list[tuple[datetime, list[str]]], bool]:
    """The drift watcher's read (L26): the account's successful write events in the regions, as
    (when, the resource names CloudTrail gives), and whether a region had more than WRITE_PAGES
    pages, so the rest was not read."""
    _, keys = await _keys(ctx)
    found, cut = [], False
    for region in regions:
        params = {
            "LookupAttributes": [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}],
            "StartTime": since,
            "EndTime": until,
            "MaxResults": 50,
        }
        for _ in range(WRITE_PAGES):
            await _pace(ctx)
            reply = await _r(ctx, keys, "cloudtrail", "lookup_events", region, **params)
            for e in reply.get("Events") or []:
                at = parse_time(e.get("EventTime"))
                names = [r["ResourceName"] for r in e.get("Resources") or [] if r.get("ResourceName")]  # fmt: skip
                if at and names and not _failed(e):
                    found.append((at, names))
            if not reply.get("NextToken"):
                break
            params["NextToken"] = reply["NextToken"]
        else:
            cut = True
    return found, cut


_WHO = {"Root": "root", "IAMUser": "user", "AssumedRole": "role", "FederatedUser": "user",
        "SAMLUser": "user", "WebIdentityUser": "user", "AWSService": "service",
        "AWSAccount": "unknown"}  # fmt: skip


def _audit(e: dict, region: str) -> dict | None:
    at = parse_time(e.get("EventTime"))
    try:
        raw = json.loads(e.get("CloudTrailEvent") or "{}")
    except ValueError:
        raw = {}
    if not at or not e.get("EventName"):
        return None
    who = raw.get("userIdentity") or {}
    names = [r["ResourceName"] for r in e.get("Resources") or [] if r.get("ResourceName")]
    request = {"request": raw.get("requestParameters"), "extra": raw.get("additionalEventData")}
    return audit_row(e.get("EventId"), at, who.get("arn") or e.get("Username"),
                     _WHO.get(who.get("type"), "unknown"), e["EventName"],
                     names[0] if names else None, raw.get("sourceIPAddress"),
                     bool(raw.get("errorCode")), raw.get("awsRegion") or region,
                     raw.get("eventSource"), request)  # fmt: skip


async def audit(
    ctx: Ctx, regions: list[str], since: datetime, until: datetime, cap: int
) -> tuple[list[dict], bool]:
    """Security's read: the management write events (sign-ins and IAM changes among them) of
    each region, newest first, and whether more were left than `cap`. Free reads only."""
    _, keys = await _keys(ctx)
    found, seen = [], set()
    for region in regions:
        params = {
            "LookupAttributes": [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}],
            "StartTime": since,
            "EndTime": until,
            "MaxResults": 50,
        }
        for _ in range(AUDIT_MAX_PAGES):
            await _pace(ctx)
            reply = await _r(ctx, keys, "cloudtrail", "lookup_events", region, **params)
            for e in reply.get("Events") or []:
                row = _audit(e, region)
                if row and row["id"] not in seen:
                    seen.add(row["id"])
                    found.append(row)
            if len(found) >= cap:
                return found[:cap], len(found) > cap or bool(reply.get("NextToken"))
            if not reply.get("NextToken"):
                break
            params["NextToken"] = reply["NextToken"]
        else:  # too many pages that held nothing to keep: the rest was not read
            return found, True
    return found, False


# ---------------------------------------------------------------- health

_STATUS = {"ok": ("ok", "Passed"), "impaired": ("bad", "Failed"),
           "initializing": ("wait", "Starting"), "insufficient-data": ("unknown", "Not enough data yet"),
           "not-applicable": ("unknown", "Not checked while it's stopped")}  # fmt: skip
_DB_BAD = ("failed", "storage-full", "incompatible", "inaccessible", "restore-error")


def _check(name: str, status: str | None) -> Check:
    tone, words = _STATUS.get(status or "", ("unknown", status or "Unknown"))
    return Check(name, tone, words)


def _db_check(status: str | None) -> Check:
    s = (status or "unknown").lower()
    tone = "ok" if s == "available" else "bad" if s.startswith(_DB_BAD) else (
        "unknown" if s in ("stopped", "unknown") else "wait")  # fmt: skip
    return Check("Database status", tone, s.replace("-", " ").capitalize())


async def health(ctx: Ctx, found: Stored) -> Health:
    region, keys = await _region_of(ctx, found)
    rid, arn, t = _rid(found.native_id), found.native_id, found.type
    if t == "ec2:instance":
        reply = await _r(ctx, keys, "ec2", "describe_instance_status", region, InstanceIds=[rid],
                         IncludeAllInstances=True)  # fmt: skip
        s = (reply.get("InstanceStatuses") or [{}])[0]
        checks = [_check("System status check", pick(s, "SystemStatus.Status")),
                  _check("Instance status check", pick(s, "InstanceStatus.Status"))]  # fmt: skip
        if pick(s, "AttachedEbsStatus.Status"):
            checks.append(_check("Attached disk status check", pick(s, "AttachedEbsStatus.Status")))
        for e in s.get("Events") or []:
            when = parse_time(e.get("NotBefore"))
            on = f" from {when:%Y-%m-%d %H:%M} UTC" if when else ""
            checks.append(
                Check("Scheduled event", "wait", f"{e.get('Description') or e.get('Code')}{on}")
            )
        return Health(pick(s, "InstanceState.Name"), checks)
    if t == "rds:db":
        d = (await _r(ctx, keys, "rds", "describe_db_instances", region,
                      DBInstanceIdentifier=rid))["DBInstances"][0]  # fmt: skip
        return Health(d.get("DBInstanceStatus"), [_db_check(d.get("DBInstanceStatus"))])
    if t == "rds:cluster":
        d = (await _r(ctx, keys, "rds", "describe_db_clusters", region,
                      DBClusterIdentifier=rid))["DBClusters"][0]  # fmt: skip
        return Health(d.get("Status"), [_db_check(d.get("Status"))])
    if t == "elasticloadbalancing:loadbalancer":
        b = (await _r(ctx, keys, "elbv2", "describe_load_balancers", region,
                      LoadBalancerArns=[arn]))["LoadBalancers"][0]  # fmt: skip
        code = pick(b, "State.Code")
        tone = {"active": "ok", "provisioning": "wait"}.get(code, "bad")
        checks = [
            Check("Load balancer state", tone, (code or "unknown").replace("_", " ").capitalize())
        ]
        groups = await _pages(ctx, keys, "elbv2", "describe_target_groups", region, "TargetGroups",
                              "Marker", "NextMarker", LoadBalancerArn=arn)  # fmt: skip
        for g in groups:
            states = [pick(h, "TargetHealth.State") for h in (await _r(
                ctx, keys, "elbv2", "describe_target_health", region,
                TargetGroupArn=g["TargetGroupArn"])).get("TargetHealthDescriptions") or []]  # fmt: skip
            healthy, bad = states.count("healthy"), states.count("unhealthy")
            words = f"{healthy} healthy, {bad} unhealthy" + (
                f", {len(states) - healthy - bad} other" if len(states) > healthy + bad else "")  # fmt: skip
            tone = (
                "unknown"
                if not states
                else "bad"
                if bad
                else "ok"
                if healthy == len(states)
                else "wait"
            )
            checks.append(Check(f"Targets in {g.get('TargetGroupName')}", tone,
                                words if states else "No targets"))  # fmt: skip
        return Health(code, checks)
    raise Unsupported("AWS has no status checks for this kind of resource.")


# ---------------------------------------------------------------- access


def _list(value) -> list:
    return value if isinstance(value, list) else [] if value is None else [value]


def _principals(statement: dict) -> list[str]:
    p = statement.get("Principal")
    if p == "*" or (isinstance(p, dict) and "*" in _list(p.get("AWS"))):
        return ["Anyone"]
    out = []
    for key, label in (("AWS", None), ("Service", "Service"), ("Federated", "Federated login")):
        for item in _list((p or {}).get(key)):
            if label:
                out.append(f"{label} {item}")
            elif ":role/" in item:
                out.append(f"Role {item.rsplit('/', 1)[-1]}")
            elif ":user/" in item:
                out.append(f"User {item.rsplit('/', 1)[-1]}")
            else:
                out.append(f"Account {item.split(':')[4] if item.startswith('arn:') else item}")
    return out or ["Someone OmniKrux can't name"]


def _covers(statement: dict, arn: str, service: str) -> set[str] | None:
    """The neutral verbs a statement gives on `arn`, or None when it doesn't name it."""
    resources = _list(statement.get("Resource"))
    if "NotResource" not in statement and not any(
        fnmatchcase(arn, r) or fnmatchcase(f"{arn}/x", r) or r.startswith(f"{arn}/")
        for r in resources
    ):
        return None
    actions = [a for a in _list(statement.get("Action"))
               if a == "*" or a.split(":", 1)[0].lower() == service]  # fmt: skip
    if "NotAction" in statement:
        return {"all"}
    return {verb_of(a) for a in actions} or None


def _unsure(statement: dict) -> str | None:
    if statement.get("Condition"):
        keys = sorted(
            {k for c in statement["Condition"].values() if isinstance(c, dict) for k in c}
        )
        return f"a condition applies ({', '.join(keys)})"
    for odd in ("NotAction", "NotResource", "NotPrincipal"):
        if odd in statement:
            return f"the statement uses {odd}, which OmniKrux reads only roughly"
    return None


def _doc(raw) -> dict:
    if isinstance(raw, str):
        try:
            raw = json.loads(unquote(raw))
        except ValueError:
            return {}
    return raw if isinstance(raw, dict) else {}


def _service_of(found: Stored) -> str:
    return found.type.split(":", 1)[0]


async def _bucket_grants(ctx, keys, region, found: Stored) -> list[Grant]:
    try:
        reply = await _r(ctx, keys, "s3", "get_bucket_policy", region, Bucket=_rid(found.native_id))
    except CloudError as exc:
        if exc.status == 404:  # NoSuchBucketPolicy
            return []
        raise
    grants = []
    for s in _list(_doc(reply.get("Policy")).get("Statement")):
        verbs = _covers(s, found.native_id, "s3")
        if verbs is None:
            continue
        for who in _principals(s):
            grants.append(Grant(who, can_text(verbs), "the bucket policy", None, _unsure(s),
                                s.get("Effect") == "Deny"))  # fmt: skip
    return grants


async def _entities(ctx, keys, region, policy_arn: str) -> list[str]:
    out, more = [], {}
    while True:
        reply = await _r(ctx, keys, "iam", "list_entities_for_policy", region, PolicyArn=policy_arn,
                         **more)  # fmt: skip
        out += ([f"Role {r['RoleName']}" for r in reply.get("PolicyRoles") or []]
                + [f"User {u['UserName']}" for u in reply.get("PolicyUsers") or []]
                + [f"Group {g['GroupName']}" for g in reply.get("PolicyGroups") or []])  # fmt: skip
        if not reply.get("IsTruncated"):
            return out
        more = {"Marker": reply["Marker"]}  # fmt: skip


async def _iam_grants(ctx, keys, region, found: Stored) -> tuple[list[Grant], list[str]]:
    grants, notes = [], []
    service = PREFIX.get(_service_of(found), _service_of(found))
    gate = asyncio.Semaphore(5)  # the IAM reads run side by side, five at a time

    async def admin(name: str) -> list[Grant]:
        arn = f"arn:aws:iam::aws:policy/{name}"
        async with gate:
            whos = await _entities(ctx, keys, region, arn)
        return [
            Grant(who, can_text({"all"}), f"the AWS managed policy {name}", arn) for who in whos
        ]

    for found_grants in await asyncio.gather(*(admin(n) for n in ADMIN)):
        grants += found_grants
    policies = await _pages(ctx, keys, "iam", "list_policies", region, "Policies", "Marker",
                            Scope="Local", OnlyAttached=True)  # fmt: skip
    if len(policies) > MAX_POLICIES:
        notes.append(
            f"OmniKrux read the first {MAX_POLICIES} of {len(policies)} customer policies."
        )

    async def policy(p: dict) -> list[Grant]:
        async with gate:
            version = await _r(ctx, keys, "iam", "get_policy_version", region, PolicyArn=p["Arn"],
                               VersionId=p["DefaultVersionId"])  # fmt: skip
            doc = _doc(pick(version, "PolicyVersion.Document"))
            hits = [(s, v) for s in _list(doc.get("Statement"))
                    if (v := _covers(s, found.native_id, service)) is not None]  # fmt: skip
            whos = await _entities(ctx, keys, region, p["Arn"]) if hits else []
        return [Grant(who, can_text(verbs), f"the policy {p['PolicyName']}", p["Arn"], _unsure(s),
                      s.get("Effect") == "Deny") for who in whos for s, verbs in hits]  # fmt: skip

    for found_grants in await asyncio.gather(*(policy(p) for p in policies[:MAX_POLICIES])):
        grants += found_grants
    notes.append("Inline policies and AWS managed policies other than AdministratorAccess and "
                 "PowerUserAccess are not read.")  # fmt: skip
    return grants, notes


async def access(ctx: Ctx, found: Stored) -> Access:
    region, keys = await _region_of(ctx, found)
    grants: list[Grant] = []
    bucket = found.type == "s3:bucket"
    if bucket:
        grants += await _bucket_grants(ctx, keys, region, found)
    try:
        more, notes = await _iam_grants(ctx, keys, region, found)
    except CloudError as exc:
        if not bucket or exc.code != "no_permission":
            raise
        more, notes = [], [f"OmniKrux can't read IAM policies. {exc.message}"]
    return Access(grants + more, notes)


# ---------------------------------------------------------------- canvas


async def canvas(ctx: Ctx, network: Stored) -> Canvas:
    region, keys = await _region_of(ctx, network)
    rid = _rid(network.native_id)
    if network.type == "ec2:subnet":
        rid = (await _r(ctx, keys, "ec2", "describe_subnets", region,
                        SubnetIds=[rid]))["Subnets"][0]["VpcId"]  # fmt: skip
    elif network.type != "ec2:vpc":
        raise Unsupported("The canvas draws a VPC.")
    vpc = await _vpc(ctx, keys, region, rid)
    f = [{"Name": "vpc-id", "Values": [rid]}]
    notes: dict[str, str] = {}  # by what is missing, so a refusal is said once

    async def optional(what: str, read, empty=()):
        """A part of the drawing the rest does without: its refusal is a note."""
        try:
            return await read
        except CloudError as exc:
            notes.setdefault(what, f"{what} not shown: {exc.message}")
            return empty

    reservations, lbs, dbs, peerings = await asyncio.gather(
        _pages(ctx, keys, "ec2", "describe_instances", region, "Reservations", Filters=f),
        optional("Load balancers", _pages(ctx, keys, "elbv2", "describe_load_balancers", region,
                                          "LoadBalancers", "Marker", "NextMarker")),
        optional("Databases", _pages(ctx, keys, "rds", "describe_db_instances", region,
                                     "DBInstances", "Marker")),
        optional("Peerings", _pages(ctx, keys, "ec2", "describe_vpc_peering_connections", region,
                                    "VpcPeeringConnections")),
    )  # fmt: skip
    me = vpc.arn("vpc", rid)
    blocks = [Block(me, network.name if network.type == "ec2:vpc" else rid, "network")]
    lines: list[Line] = []
    for s in vpc.subnets.values():
        sid = vpc.arn("subnet", s["SubnetId"])
        blocks.append(Block(sid, _name(s, s["SubnetId"]), "subnet", me))
        for route in _routes(vpc.tables.get(s["SubnetId"])):
            if route.kind in ("local", "blackhole"):
                continue
            gid = vpc.arn(route.target.split("-", 1)[0], route.target)
            if all(b.id != gid for b in blocks):
                blocks.append(
                    Block(gid, route.target, "peer" if route.kind == "peering" else "gateway", me)
                )
            lines.append(Line(sid, gid, "route", route.cidr.lstrip("?")))
    members: dict[str, list[str]] = {}  # security group id -> blocks using it
    by_instance: dict[str, str] = {}
    for i in (i for r in reservations for i in r.get("Instances") or []):
        iid = vpc.arn("instance", i["InstanceId"])
        by_instance[i["InstanceId"]] = iid
        blocks.append(
            Block(iid, _name(i, i["InstanceId"]), "vm", vpc.arn("subnet", i.get("SubnetId", "")))
        )
        for g in i.get("SecurityGroups") or []:
            members.setdefault(g["GroupId"], []).append(iid)
    for b in (b for b in lbs if b.get("VpcId") == rid):
        blocks.append(Block(b["LoadBalancerArn"], b["LoadBalancerName"], "lb", me))
        for g in b.get("SecurityGroups") or []:
            members.setdefault(g, []).append(b["LoadBalancerArn"])
        groups = await optional("Target groups", _pages(
            ctx, keys, "elbv2", "describe_target_groups", region, "TargetGroups", "Marker",
            "NextMarker", LoadBalancerArn=b["LoadBalancerArn"]))  # fmt: skip
        for tg in groups:
            health = await optional("Load balancer targets", _r(
                ctx, keys, "elbv2", "describe_target_health", region,
                TargetGroupArn=tg["TargetGroupArn"]), {})  # fmt: skip
            for h in health.get("TargetHealthDescriptions") or []:
                target = by_instance.get(pick(h, "Target.Id") or "")
                if target:
                    lines.append(
                        Line(b["LoadBalancerArn"], target, "target", str(tg.get("Port", "")))
                    )
    for d in (d for d in dbs if pick(d, "DBSubnetGroup.VpcId") == rid):
        blocks.append(Block(d["DBInstanceArn"], d["DBInstanceIdentifier"], "database", me))
        for g in d.get("VpcSecurityGroups") or []:
            members.setdefault(g["VpcSecurityGroupId"], []).append(d["DBInstanceArn"])
    for p in peerings:
        ends = {pick(p, "RequesterVpcInfo.VpcId"), pick(p, "AccepterVpcInfo.VpcId")}
        if rid not in ends or pick(p, "Status.Code") != "active":
            continue
        other = next(iter(ends - {rid}), None)
        pid = vpc.arn("vpc-peering-connection", p["VpcPeeringConnectionId"])
        if all(b.id != pid for b in blocks):
            blocks.append(Block(pid, f"Peering to {other}", "peer", me))
        lines.append(Line(me, pid, "peering", other or ""))
    for gid, group in vpc.groups.items():
        for rule, perm in zip(_sg_rules(group, "IpPermissions"), group.get("IpPermissions") or [],
                              strict=True):  # fmt: skip
            label = f"{rule.protocol.upper()} {'all' if rule.ports is None else rule.ports[0]}"
            for pair in perm.get("UserIdGroupPairs") or []:
                for a in members.get(pair["GroupId"], []):
                    lines += [Line(a, b, "rule", label) for b in members.get(gid, []) if a != b]
    # shortcut: DNS lines (Route 53 records naming a load balancer) are not drawn yet; add them
    # when a private zone read is added to the canvas
    return Canvas(blocks, lines, list(notes.values()))
