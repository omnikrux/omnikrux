"""Azure reader: subscriptions, then Resource Graph for everything the login can see."""

from omnikrux.cloud.endpoints import same_origin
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
    "microsoft.compute/virtualmachines": "vm",
    "microsoft.compute/disks": "disk",
    "microsoft.network/virtualnetworks": "network",
    "microsoft.network/networksecuritygroups": "firewall",
    "microsoft.sql/servers/databases": "database",
    "microsoft.dbforpostgresql/flexibleservers": "database",
    "microsoft.dbformysql/flexibleservers": "database",
    "microsoft.documentdb/databaseaccounts": "database",
    "microsoft.storage/storageaccounts": "bucket",
    "microsoft.network/dnszones": "dns",
    "microsoft.network/loadbalancers": "lb",
    "microsoft.network/applicationgateways": "lb",
    "microsoft.web/certificates": "certificate",
    "microsoft.containerservice/managedclusters": "kubernetes",
}
API = {
    "microsoft.compute/virtualmachines": "2024-07-01",
    "microsoft.compute/disks": "2023-04-02",
    "microsoft.network/virtualnetworks": "2023-09-01",
    "microsoft.network/networksecuritygroups": "2023-09-01",
    "microsoft.network/loadbalancers": "2023-09-01",
    "microsoft.network/applicationgateways": "2023-09-01",
    "microsoft.network/dnszones": "2018-05-01",
    "microsoft.storage/storageaccounts": "2023-01-01",
    "microsoft.sql/servers/databases": "2021-11-01",
    "microsoft.dbforpostgresql/flexibleservers": "2022-12-01",
    "microsoft.dbformysql/flexibleservers": "2021-05-01",
    "microsoft.documentdb/databaseaccounts": "2023-04-15",
    "microsoft.web/certificates": "2022-03-01",
    "microsoft.containerservice/managedclusters": "2024-02-01",
}
_QUERY = (
    "Resources | project id, name, type, location, subscriptionId, tags, managedBy, "
    "created=tostring(properties.timeCreated), "
    "power=tostring(properties.extended.instanceView.powerState.code), "
    "blobPublic=tostring(properties.allowBlobPublicAccess), "
    "expires=tostring(properties.expirationDate), "
    "provisioning=tostring(properties.provisioningState)"
)
_CLOUD = "Azure"


async def _send(ctx, method, url, action, **kw):
    creds = await ctx.creds()
    headers = {"Authorization": f"Bearer {creds['token']}"}
    return await backoff(
        ctx, lambda: ctx.http.json(method, url, cloud=_CLOUD, action=action, headers=headers, **kw)
    )


async def collect(ctx: Ctx) -> Collected:
    arm = ctx.endpoints.url("azure_arm")
    ctx.phase("Finding subscriptions")
    subs, url = [], f"{arm}/subscriptions?api-version=2022-12-01"
    while url:
        page = await _send(ctx, "GET", url, "list subscriptions")
        subs += page.get("value") or []
        nxt = page.get("nextLink")
        url = nxt if isinstance(nxt, str) and same_origin(nxt, arm) else None  # never off-origin
    problems = [
        f"Subscription {s.get('displayName') or s['subscriptionId']}: it is {s.get('state')}."
        for s in subs
        if s.get("state") != "Enabled"
    ]
    ids = [s["subscriptionId"] for s in subs if s.get("state") == "Enabled"]
    rows: list[dict] = []
    token = None
    while ids:
        ctx.phase("Reading resources")
        options = {"$top": 1000, **({"$skipToken": token} if token else {})}
        body = {"subscriptions": ids, "query": _QUERY, "options": options}
        page = await _send(
            ctx, "POST", f"{arm}/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01",
            "list resources", json_body=body,
        )  # fmt: skip
        rows += page.get("data") or []
        token = page.get("$skipToken")
        if not token:
            break
    owned: dict[str, int] = {}
    for r in rows:
        if r.get("type", "").lower() == "microsoft.compute/disks" and r.get("managedBy"):
            owned[r["managedBy"].lower()] = owned.get(r["managedBy"].lower(), 0) + 1
    return Collected([_found(r, owned) for r in rows], len(subs), [], problems)


def _found(r: dict, owned: dict[str, int]) -> Found:
    type_ = r["type"]
    low = type_.lower()
    facts = {}
    state = (r.get("provisioning") or "").lower() or None
    if r.get("power"):
        state = r["power"].rsplit("/", 1)[-1].lower()
    if low == "microsoft.compute/virtualmachines":
        facts["disks"] = owned.get(r["id"].lower(), 0)
    if low == "microsoft.storage/storageaccounts" and r.get("blobPublic") in ("true", "false"):
        facts["public"] = r["blobPublic"] == "true"
    if low == "microsoft.web/certificates" and r.get("expires"):
        facts["expires"] = r["expires"]
    return Found(
        r["id"], r["name"], type_, KIND.get(low), r["subscriptionId"], r.get("location"), state,
        {str(k): str(v) for k, v in (r.get("tags") or {}).items()}, parse_time(r.get("created")),
        [], facts,
    )  # fmt: skip


_FIELDS = {
    "microsoft.compute/virtualmachines": [
        ("Size", "properties.hardwareProfile.vmSize"), ("OS", "properties.storageProfile.imageReference.offer"),
        ("OS disk", "properties.storageProfile.osDisk.name"), ("Admin user", "properties.osProfile.adminUsername"),
        ("Zones", "zones"), ("Provisioning", "properties.provisioningState")],
    "microsoft.compute/disks": [
        ("Size (GiB)", "properties.diskSizeGB"), ("SKU", "sku.name"), ("State", "properties.diskState"),
        ("Attached to", "managedBy"), ("Encryption", "properties.encryption.type")],
    "microsoft.network/virtualnetworks": [
        ("Address space", "properties.addressSpace.addressPrefixes"), ("Provisioning", "properties.provisioningState")],
    "microsoft.network/networksecuritygroups": [("Provisioning", "properties.provisioningState")],
    "microsoft.network/loadbalancers": [("SKU", "sku.name"), ("Provisioning", "properties.provisioningState")],
    "microsoft.network/applicationgateways": [("SKU", "properties.sku.name"), ("Provisioning", "properties.provisioningState")],
    "microsoft.network/dnszones": [("Records", "properties.numberOfRecordSets"), ("Name servers", "properties.nameServers"), ("Type", "properties.zoneType")],
    "microsoft.storage/storageaccounts": [
        ("Kind", "kind"), ("SKU", "sku.name"), ("Public blob access", "properties.allowBlobPublicAccess"),
        ("HTTPS only", "properties.supportsHttpsTrafficOnly"), ("Network default", "properties.networkAcls.defaultAction")],
    "microsoft.sql/servers/databases": [("Status", "properties.status"), ("SKU", "sku.name"), ("Max size (bytes)", "properties.maxSizeBytes")],
    "microsoft.dbforpostgresql/flexibleservers": [("State", "properties.state"), ("Version", "properties.version"), ("SKU", "sku.name"), ("Host", "properties.fullyQualifiedDomainName")],
    "microsoft.dbformysql/flexibleservers": [("State", "properties.state"), ("Version", "properties.version"), ("SKU", "sku.name"), ("Host", "properties.fullyQualifiedDomainName")],
    "microsoft.documentdb/databaseaccounts": [("Kind", "kind"), ("Endpoint", "properties.documentEndpoint"), ("Provisioning", "properties.provisioningState")],
    "microsoft.web/certificates": [("Subject", "properties.subjectName"), ("Issuer", "properties.issuer"), ("Expires", "properties.expirationDate"), ("Thumbprint", "properties.thumbprint")],
    "microsoft.containerservice/managedclusters": [
        ("Kubernetes version", "properties.kubernetesVersion"), ("Power", "properties.powerState.code"),
        ("API server", "properties.fqdn"), ("Provisioning", "properties.provisioningState")],
}  # fmt: skip


def _nsg_rows(raw: dict) -> list[list[str]]:
    rules = sorted(
        pick(raw, "properties.securityRules") or [],
        key=lambda r: pick(r, "properties.priority") or 0,
    )
    rows = []
    for rule in rules:
        p = rule.get("properties") or {}
        out = p.get("direction") == "Outbound"
        side = "destination" if out else "source"
        peers = p.get(f"{side}AddressPrefixes") or [p.get(f"{side}AddressPrefix")]
        ports = p.get("destinationPortRanges") or [p.get("destinationPortRange")]
        ports = [x for x in ports if x and x != "*"]
        rows.append(
            rule_row(
                out,
                p.get("access") == "Allow",
                p.get("protocol", "*"),
                ports,
                [x for x in peers if x],
            )
        )
    return rows


async def detail(ctx: Ctx, found: Stored) -> Detail:
    low = found.type.lower()
    if low not in API:
        return Detail([], rich=False)
    ctx.phase(f"Reading {found.name}")
    suffix = "&$expand=instanceView" if low == "microsoft.compute/virtualmachines" else ""
    url = f"{ctx.endpoints.url('azure_arm')}{found.native_id}?api-version={API[low]}{suffix}"
    raw = await _send(ctx, "GET", url, f"read {found.name}")
    fields = fields_from(raw, _FIELDS[low])
    sections, facts = [], {}
    if low == "microsoft.network/networksecuritygroups":
        sections = firewall_section(_nsg_rows(raw))
    elif low == "microsoft.compute/virtualmachines":
        os_disk = pick(raw, "properties.storageProfile.osDisk")
        disks = ([os_disk] if os_disk else []) + (
            pick(raw, "properties.storageProfile.dataDisks") or []
        )
        facts["disks"] = len(disks)
        if disks:
            rows = [[d.get("name", ""), str(d.get("diskSizeGB") or "")] for d in disks]
            sections.append(
                {"title": "Attached disks", "columns": ["Disk", "Size (GiB)"], "rows": rows}
            )
        power = next((s.get("code") for s in pick(raw, "properties.instanceView.statuses") or []
                      if str(s.get("code")).startswith("PowerState/")), None)  # fmt: skip
        if power:
            fields.insert(0, ("Power state", power.rsplit("/", 1)[-1]))
    elif low == "microsoft.network/loadbalancers":
        rules = pick(raw, "properties.loadBalancingRules") or []
        rows = [
            [
                r.get("name", ""),
                f"{r['properties'].get('protocol')} {r['properties'].get('frontendPort')}",
            ]
            for r in rules
        ]
        if rows:
            sections.append({"title": "Listeners", "columns": ["Name", "Port"], "rows": rows})
    elif low == "microsoft.storage/storageaccounts":
        if isinstance(pick(raw, "properties.allowBlobPublicAccess"), bool):
            facts["public"] = raw["properties"]["allowBlobPublicAccess"]
    elif low == "microsoft.web/certificates" and pick(raw, "properties.expirationDate"):
        facts["expires"] = raw["properties"]["expirationDate"]
    return Detail(fields, sections, facts)
