"""Oracle Cloud reader: Resource Search per region; every request is signed by the hub."""

import json
from urllib.parse import quote

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.base import (
    Collected,
    Ctx,
    Detail,
    Found,
    Stored,
    backoff,
    fields_from,
    firewall_section,
    parse_time,
    pick,
    rule_row,
)

KIND = {
    "Instance": "vm",
    "Volume": "disk",
    "BootVolume": "disk",
    "Vcn": "network",
    "SecurityList": "firewall",
    "NetworkSecurityGroup": "firewall",
    "DbSystem": "database",
    "AutonomousDatabase": "database",
    "MysqlDbSystem": "database",
    "Bucket": "bucket",
    "CustomerDnsZone": "dns",
    "LoadBalancer": "lb",
    "NetworkLoadBalancer": "lb",
    "Certificate": "certificate",
    "ClustersCluster": "kubernetes",
}
# type -> (endpoint, path)
_PATHS = {
    "Instance": ("oci_iaas", "/20160918/instances/{}"),
    "Volume": ("oci_iaas", "/20160918/volumes/{}"),
    "BootVolume": ("oci_iaas", "/20160918/bootVolumes/{}"),
    "Vcn": ("oci_iaas", "/20160918/vcns/{}"),
    "SecurityList": ("oci_iaas", "/20160918/securityLists/{}"),
    "NetworkSecurityGroup": ("oci_iaas", "/20160918/networkSecurityGroups/{}"),
    "DbSystem": ("oci_database", "/20160918/dbSystems/{}"),
    "AutonomousDatabase": ("oci_database", "/20160918/autonomousDatabases/{}"),
    "MysqlDbSystem": ("oci_mysql", "/20190415/dbSystems/{}"),
    "CustomerDnsZone": ("oci_dns", "/20180115/zones/{}"),
    "LoadBalancer": ("oci_iaas", "/20170115/loadBalancers/{}"),
    "Certificate": ("oci_certificates", "/20210224/certificates/{}"),
    "ClustersCluster": ("oci_containerengine", "/20180222/clusters/{}"),
}
_FIELDS = {
    "Instance": [("State", "lifecycleState"), ("Shape", "shape"), ("Zone", "availabilityDomain"), ("Fault domain", "faultDomain"), ("Created", "timeCreated")],
    "Volume": [("State", "lifecycleState"), ("Size (GB)", "sizeInGBs"), ("Zone", "availabilityDomain")],
    "BootVolume": [("State", "lifecycleState"), ("Size (GB)", "sizeInGBs"), ("Zone", "availabilityDomain")],
    "Vcn": [("State", "lifecycleState"), ("CIDR blocks", "cidrBlocks"), ("DNS label", "dnsLabel")],
    "SecurityList": [("State", "lifecycleState"), ("VCN", "vcnId")],
    "NetworkSecurityGroup": [("State", "lifecycleState"), ("VCN", "vcnId")],
    "DbSystem": [("State", "lifecycleState"), ("Shape", "shape"), ("Version", "version"), ("Edition", "databaseEdition"), ("Nodes", "nodeCount")],
    "AutonomousDatabase": [("State", "lifecycleState"), ("Workload", "dbWorkload"), ("Version", "dbVersion"), ("CPU cores", "cpuCoreCount"), ("Storage (TB)", "dataStorageSizeInTBs")],
    "MysqlDbSystem": [("State", "lifecycleState"), ("Shape", "shapeName"), ("Version", "mysqlVersion"), ("Highly available", "isHighlyAvailable")],
    "CustomerDnsZone": [("State", "lifecycleState"), ("Type", "zoneType"), ("Name servers", "nameservers")],
    "LoadBalancer": [("State", "lifecycleState"), ("Shape", "shapeName"), ("Private", "isPrivate"), ("IP addresses", "ipAddresses")],
    "Certificate": [("State", "lifecycleState"), ("Subject", "currentVersion.subject.commonName"), ("Valid from", "currentVersion.validity.timeOfValidityNotBefore"), ("Expires", "currentVersion.validity.timeOfValidityNotAfter")],
    "ClustersCluster": [("State", "lifecycleState"), ("Version", "kubernetesVersion"), ("Endpoint", "endpoints.kubernetes")],
}  # fmt: skip
_CLOUD = "Oracle Cloud"
_DENIED = (401, 403, 404)


async def _send(ctx, method, url, action, body: bytes = b"") -> object:
    async def go():
        headers = await ctx.sign(method, url, body)
        reply = await ctx.http.text(
            method, url, cloud=_CLOUD, action=action, headers=headers, data=body or None
        )
        try:
            return json.loads(reply)  # the namespace read answers a bare JSON string
        except (ValueError, RecursionError):
            raise CloudError(
                f"{_CLOUD} sent an unreadable reply while trying to {action}. Try again in a minute."
            ) from None

    return await backoff(ctx, go)


async def _page(ctx, method, url, action, body: bytes) -> tuple[dict, str | None]:
    """One page of Resource Search and the token of the next (OCI sends it as a header)."""

    async def go():
        headers = await ctx.sign(method, url, body)
        return await ctx.http.json_page(
            method, url, cloud=_CLOUD, action=action, headers=headers, data=body or None
        )

    return await backoff(ctx, go)


def _tags(item: dict) -> dict[str, str]:
    tags = {str(k): str(v) for k, v in (item.get("freeformTags") or {}).items()}
    for ns, keys in (item.get("definedTags") or {}).items():
        tags.update({f"{ns}.{k}": str(v) for k, v in (keys or {}).items()})
    return tags


async def collect(ctx: Ctx) -> Collected:
    creds = await ctx.creds()
    regions = creds["regions"]
    body = json.dumps(
        {"type": "Structured", "query": "query all resources", "matchingContextType": "NONE"}
    ).encode()
    out: list[Found] = []
    problems: list[str] = []
    denied: CloudError | None = None
    for region in regions:
        ctx.phase(f"Reading resources in {region}")
        base = f"{ctx.endpoints.url('oci_query', region)}/20180409/resources?limit=1000"
        url, page = base, None
        while True:
            try:
                reply, page = await _page(ctx, "POST", url, f"search resources in {region}", body)
            except CloudError as exc:
                if exc.status not in _DENIED:
                    raise
                denied = exc
                problems.append(f"Region {region}: grant read access to this tenancy in {region}.")
                break
            for i in reply.get("items") or []:
                t = i.get("resourceType") or ""
                out.append(Found(
                    i["identifier"], i.get("displayName") or i["identifier"], t, KIND.get(t),
                    i.get("compartmentId") or creds["tenancy"], region,
                    (i.get("lifecycleState") or "").lower() or None, _tags(i),
                    parse_time(i.get("timeCreated")),
                ))  # fmt: skip
            if not page:
                break
            url = f"{base}&page={quote(page, safe='')}"
    if denied and len(problems) == len(regions):
        raise denied
    return Collected(out, len({f.scope for f in out}), [], problems)


def _rules(raw: dict) -> list[list[str]]:
    rows = []
    for key, out in (("ingressSecurityRules", False), ("egressSecurityRules", True)):
        for r in raw.get(key) or []:
            rows.append(_rule(r, out, r.get("destination" if out else "source")))
    return rows


def _rule(r: dict, out: bool, peer) -> list[str]:
    opts = r.get("tcpOptions") or r.get("udpOptions") or {}
    span = opts.get("destinationPortRange") or {}
    ports = (
        None
        if not span
        else str(span["min"])
        if span["min"] == span["max"]
        else f"{span['min']}-{span['max']}"
    )
    return rule_row(out, True, r.get("protocol"), ports, peer)


async def detail(ctx: Ctx, found: Stored) -> Detail:
    region = found.region or (await ctx.creds())["regions"][0]
    ctx.phase(f"Reading {found.name}")
    sections, facts = [], {}
    if found.type == "Bucket":
        base = ctx.endpoints.url("oci_objectstorage", region)
        ns = await _send(ctx, "GET", f"{base}/n/", f"read {found.name}")
        raw = await _send(ctx, "GET", f"{base}/n/{ns}/b/{found.name}", f"read {found.name}")
        facts["public"] = raw.get("publicAccessType", "NoPublicAccess") != "NoPublicAccess"
        return Detail(
            fields_from(
                raw,
                [
                    ("Access", "publicAccessType"),
                    ("Tier", "storageTier"),
                    ("Versioning", "versioning"),
                    ("Created", "timeCreated"),
                ],
            ),
            [],
            facts,
        )
    if found.type not in _PATHS:
        # shortcut: NetworkLoadBalancer has no reader, so it shows the list facts only; add its path when needed
        return Detail([], rich=False)
    endpoint, path = _PATHS[found.type]
    url = ctx.endpoints.url(endpoint, region) + path.format(found.native_id)
    raw = await _send(ctx, "GET", url, f"read {found.name}")
    if found.type == "SecurityList":
        sections = firewall_section(_rules(raw))
    elif found.type == "NetworkSecurityGroup":
        rules = await _send(ctx, "GET", url + "/securityRules", f"read rules of {found.name}")
        rows = [
            _rule(
                r,
                r.get("direction") == "EGRESS",
                r.get("destination") if r.get("direction") == "EGRESS" else r.get("source"),
            )
            for r in (rules.get("items") if isinstance(rules, dict) else rules) or []
        ]
        sections = firewall_section(rows)
    elif found.type == "LoadBalancer":
        rows = [
            [n, f"{v.get('protocol')} {v.get('port')}"]
            for n, v in (pick(raw, "listeners") or {}).items()
        ]
        if rows:
            sections.append({"title": "Listeners", "columns": ["Name", "Port"], "rows": rows})
    elif found.type == "Certificate" and pick(
        raw, "currentVersion.validity.timeOfValidityNotAfter"
    ):
        facts["expires"] = raw["currentVersion"]["validity"]["timeOfValidityNotAfter"]
    return Detail(fields_from(raw, _FIELDS[found.type]), sections, facts)
