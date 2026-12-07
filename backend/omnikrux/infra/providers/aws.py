"""AWS reader: direct per-region reads (state comes from here), then Resource Explorer for the rest."""

import asyncio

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
    "Resource Explorer is off in this account, so OmniKrux lists the core types only.",
    "https://console.aws.amazon.com/resource-explorer/home",
)
_DENIED = (401, 403)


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


async def _all(ctx, keys, service, op, region, action, key, token="NextToken", out=None, **params):
    """Every item under `key`, following the service's own page token."""
    items = []
    while True:
        reply = await _call(ctx, keys, service, op, region, action, **params)
        items += reply.get(key) or []
        nxt = reply.get(out or token)
        if not nxt:
            return items
        params[token] = nxt


def _tags(items) -> dict[str, str]:
    if isinstance(items, dict):
        return {str(k): str(v) for k, v in items.items()}
    return {str(t["Key"]): str(t.get("Value", "")) for t in items or []}


async def _region(ctx, keys, region, acct) -> list[Found]:
    found: list[Found] = []

    def add(arn, name, type_, *, state=None, tags=None, created=None, ips=(), facts=None):
        found.append(
            Found(
                arn, tags.get("Name", name) if tags else name, type_, KIND.get(type_), acct,
                region, state.lower() if state else None, tags or {}, parse_time(created),
                [ip for ip in ips if ip], facts or {},
            )
        )  # fmt: skip

    def read(service, op, what, key, token="NextToken", **kw):
        return _all(ctx, keys, service, op, region, f"read {what} in {region}", key, token, **kw)

    def ec2(kind, rid):
        return f"arn:aws:ec2:{region}:{acct}:{kind}/{rid}"

    ctx.phase(f"Reading resources in {region}")
    for res in await read("ec2", "describe_instances", "instances", "Reservations"):
        for i in res["Instances"]:
            add(
                ec2("instance", i["InstanceId"]), i["InstanceId"], "ec2:instance",
                state=pick(i, "State.Name"), tags=_tags(i.get("Tags")), created=i.get("LaunchTime"),
                ips=[i.get("PrivateIpAddress"), i.get("PublicIpAddress")],
                facts={"disks": len(i.get("BlockDeviceMappings") or [])},
            )  # fmt: skip
    for v in await read("ec2", "describe_volumes", "disks", "Volumes"):
        add(ec2("volume", v["VolumeId"]), v["VolumeId"], "ec2:volume", state=v.get("State"),
            tags=_tags(v.get("Tags")), created=v.get("CreateTime"))  # fmt: skip
    for v in await read("ec2", "describe_vpcs", "networks", "Vpcs"):
        add(ec2("vpc", v["VpcId"]), v["VpcId"], "ec2:vpc", state=v.get("State"),
            tags=_tags(v.get("Tags")))  # fmt: skip
    for s in await read("ec2", "describe_subnets", "subnets", "Subnets"):
        add(ec2("subnet", s["SubnetId"]), s["SubnetId"], "ec2:subnet", state=s.get("State"),
            tags=_tags(s.get("Tags")))  # fmt: skip
    for g in await read("ec2", "describe_security_groups", "security groups", "SecurityGroups"):
        add(ec2("security-group", g["GroupId"]), g.get("GroupName") or g["GroupId"],
            "ec2:security-group", tags=_tags(g.get("Tags")))  # fmt: skip
    for d in await read("rds", "describe_db_instances", "databases", "DBInstances", "Marker"):
        add(d["DBInstanceArn"], d["DBInstanceIdentifier"], "rds:db", state=d.get("DBInstanceStatus"),
            tags=_tags(d.get("TagList")), created=d.get("InstanceCreateTime"))  # fmt: skip
    for d in await read("rds", "describe_db_clusters", "database clusters", "DBClusters", "Marker"):
        add(d["DBClusterArn"], d["DBClusterIdentifier"], "rds:cluster", state=d.get("Status"),
            tags=_tags(d.get("TagList")), created=d.get("ClusterCreateTime"))  # fmt: skip
    lbs = await read(
        "elbv2", "describe_load_balancers", "load balancers", "LoadBalancers", "Marker",
        out="NextMarker",
    )  # fmt: skip
    for b in lbs:
        add(b["LoadBalancerArn"], b["LoadBalancerName"], "elasticloadbalancing:loadbalancer",
            state=pick(b, "State.Code"), created=b.get("CreatedTime"))  # fmt: skip
    certs = await read("acm", "list_certificates", "certificates", "CertificateSummaryList")
    for c in certs:
        after = c.get("NotAfter")
        add(c["CertificateArn"], c.get("DomainName") or c["CertificateArn"], "acm:certificate",
            state=c.get("Status"), created=c.get("CreatedAt"),
            facts={"expires": after.isoformat()} if after else None)  # fmt: skip
    for name in await read("eks", "list_clusters", "clusters", "clusters", "nextToken"):
        cluster = (
            await _call(
                ctx, keys, "eks", "describe_cluster", region, f"read cluster {name}", name=name
            )
        )["cluster"]
        add(cluster.get("arn") or f"arn:aws:eks:{region}:{acct}:cluster/{name}", name,
            "eks:cluster", state=cluster.get("status"), tags=_tags(cluster.get("tags")),
            created=cluster.get("createdAt"))  # fmt: skip
    return found


async def collect(ctx: Ctx) -> Collected:
    creds, keys = await _keys(ctx)
    acct, regions = ctx.account["scope"], creds["regions"]
    resources: list[Found] = []
    problems: list[str] = []
    notices: list[Notice] = []
    denied: CloudError | None = None
    for region in regions:
        try:
            resources += await _region(ctx, keys, region, acct)
        except CloudError as exc:
            if exc.status not in _DENIED:
                raise
            denied = exc
            problems.append(f"Region {region}: grant read access (ReadOnlyAccess) in {region}.")
    if denied and len(problems) == len(regions):
        raise denied
    first = regions[0]
    ctx.phase("Reading DNS zones")
    for z in await _all(
        ctx, keys, "route53", "list_hosted_zones", first, "read DNS zones", "HostedZones",
        "Marker", out="NextMarker",
    ):  # fmt: skip
        zid = z["Id"].rsplit("/", 1)[-1]
        resources.append(Found(f"arn:aws:route53:::hostedzone/{zid}", z["Name"].rstrip("."),
                               "route53:hostedzone", "dns", acct))  # fmt: skip
    ctx.phase("Asking Resource Explorer")
    known = {r.native_id for r in resources}
    try:
        listed = await _all(
            ctx, keys, "resource-explorer-2", "list_resources", first, "search resources",
            "Resources", MaxResults=1000,
        )  # fmt: skip
    except CloudError as exc:
        if exc.status not in (*_DENIED, 404):
            raise
        notices.append(_RE_OFF)
        buckets = await _call(ctx, keys, "s3", "list_buckets", first, "read buckets")
        for b in buckets.get("Buckets") or []:
            resources.append(Found(f"arn:aws:s3:::{b['Name']}", b["Name"], "s3:bucket", "bucket",
                                   acct, None, None, {}, parse_time(b.get("CreationDate"))))  # fmt: skip
    else:
        for r in listed:
            arn, type_ = r["Arn"], r.get("ResourceType") or ""
            if arn in known:
                continue
            tags = {}
            for prop in r.get("Properties") or []:
                if prop.get("Name") == "tags":
                    tags = _tags(prop.get("Data"))
            resources.append(Found(arn, tags.get("Name") or arn.rsplit("/", 1)[-1].rsplit(":", 1)[-1],
                                   type_, KIND.get(type_), acct, r.get("Region"), None, tags))  # fmt: skip
    return Collected(resources, 1, notices, problems)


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
               ("Public", "PubliclyAccessible")],
    "rds:cluster": [("Status", "Status"), ("Engine", "Engine"), ("Version", "EngineVersion"),
                    ("Endpoint", "Endpoint"), ("Multi-AZ", "MultiAZ")],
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

    sections, facts = [], {}
    if t == "ec2:instance":
        raw = (await one("ec2", "describe_instances", "Reservations", InstanceIds=[rid]))[
            "Instances"
        ][0]
        maps = raw.get("BlockDeviceMappings") or []
        facts["disks"] = len(maps)
        if maps:
            rows = [[m.get("DeviceName", ""), pick(m, "Ebs.VolumeId") or ""] for m in maps]
            sections.append(
                {"title": "Attached disks", "columns": ["Device", "Volume"], "rows": rows}
            )
    elif t == "ec2:volume":
        raw = await one("ec2", "describe_volumes", "Volumes", VolumeIds=[rid])
    elif t == "ec2:vpc":
        raw = await one("ec2", "describe_vpcs", "Vpcs", VpcIds=[rid])
    elif t == "ec2:subnet":
        raw = await one("ec2", "describe_subnets", "Subnets", SubnetIds=[rid])
    elif t == "ec2:security-group":
        raw = await one("ec2", "describe_security_groups", "SecurityGroups", GroupIds=[rid])
        sections = firewall_section(_sg_rows(raw))
    elif t == "rds:db":
        raw = await one("rds", "describe_db_instances", "DBInstances", DBInstanceIdentifier=rid)
    elif t == "rds:cluster":
        raw = await one("rds", "describe_db_clusters", "DBClusters", DBClusterIdentifier=rid)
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
        return Detail(fields_from(raw, [("Region", "region"), ("Public", "public")]), [], facts)
    else:
        return Detail([], rich=False)
    return Detail(fields_from(raw, _FIELDS[t]), sections, facts)


async def _bucket(ctx, keys, region, name, label):
    async def tolerant(op, **kw):
        try:
            return await _call(ctx, keys, "s3", op, region, f"read {label}", Bucket=name, **kw)
        except CloudError as exc:
            if exc.status in (*_DENIED, 404):
                return {}
            raise

    loc = (await tolerant("get_bucket_location")).get("LocationConstraint")
    where = "eu-west-1" if loc == "EU" else loc or "us-east-1"
    block = (await tolerant("get_public_access_block")).get("PublicAccessBlockConfiguration") or {}
    status = (await tolerant("get_bucket_policy_status")).get("PolicyStatus") or {}
    facts = {}
    if "IsPublic" in status:
        facts["public"] = bool(status["IsPublic"])
    elif block and all(block.values()):
        facts["public"] = False
    # shortcut: bucket ACLs are not read, so an ACL-only public bucket shows as unknown; add get_bucket_acl if needed
    return {"region": where, "public": text(facts.get("public"))}, facts
