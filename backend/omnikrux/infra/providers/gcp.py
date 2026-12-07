"""Google Cloud reader: Cloud Asset search per project, direct lists when that API is off."""

from urllib.parse import quote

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
    rule_row,
)

C = "compute.googleapis.com/"
KIND = {
    C + "Instance": "vm",
    C + "Disk": "disk",
    C + "Network": "network",
    C + "Firewall": "firewall",
    "sqladmin.googleapis.com/Instance": "database",
    "storage.googleapis.com/Bucket": "bucket",
    "dns.googleapis.com/ManagedZone": "dns",
    C + "ForwardingRule": "lb",
    "certificatemanager.googleapis.com/Certificate": "certificate",
    C + "SslCertificate": "certificate",
    "container.googleapis.com/Cluster": "kubernetes",
}
# (assetType, endpoint, url path, reply key, aggregated, asset host, asset path)
_DIRECT = [
    (C + "Instance", "gcp_compute", "/compute/v1/projects/{p}/aggregated/instances", "instances", True, "compute", "projects/{p}/{scope}/instances/{name}"),
    (C + "Disk", "gcp_compute", "/compute/v1/projects/{p}/aggregated/disks", "disks", True, "compute", "projects/{p}/{scope}/disks/{name}"),
    (C + "Network", "gcp_compute", "/compute/v1/projects/{p}/global/networks", "items", False, "compute", "projects/{p}/global/networks/{name}"),
    (C + "Firewall", "gcp_compute", "/compute/v1/projects/{p}/global/firewalls", "items", False, "compute", "projects/{p}/global/firewalls/{name}"),
    (C + "SslCertificate", "gcp_compute", "/compute/v1/projects/{p}/global/sslCertificates", "items", False, "compute", "projects/{p}/global/sslCertificates/{name}"),
    (C + "ForwardingRule", "gcp_compute", "/compute/v1/projects/{p}/aggregated/forwardingRules", "forwardingRules", True, "compute", "projects/{p}/{scope}/forwardingRules/{name}"),
    ("sqladmin.googleapis.com/Instance", "gcp_sql", "/v1/projects/{p}/instances", "items", False, "cloudsql", "projects/{p}/instances/{name}"),
    ("container.googleapis.com/Cluster", "gcp_container", "/v1/projects/{p}/locations/-/clusters", "clusters", False, "container", "projects/{p}/locations/{location}/clusters/{name}"),
    ("dns.googleapis.com/ManagedZone", "gcp_dns", "/dns/v1/projects/{p}/managedZones", "managedZones", False, "dns", "projects/{p}/managedZones/{name}"),
    ("storage.googleapis.com/Bucket", "gcp_storage", "/storage/v1/b?project={p}", "items", False, "storage", "{name}"),
]  # fmt: skip
_CLOUD = "Google Cloud"


async def _get(ctx, url, action):
    token = (await ctx.creds())["token"]
    return await backoff(
        ctx,
        lambda: ctx.http.json(
            "GET", url, cloud=_CLOUD, action=action, headers={"Authorization": f"Bearer {token}"}
        ),
    )


async def _pages(ctx, url, action, key):
    """Every item under `key`, following nextPageToken."""
    items, sep, token = [], "&" if "?" in url else "?", None
    while True:
        page = await _get(ctx, url + (f"{sep}pageToken={quote(token)}" if token else ""), action)
        items += page.get(key) or []
        token = page.get("nextPageToken")
        if not token:
            return items


def _state(asset_type: str, value) -> str | None:
    state = str(value).lower() if value else None
    return "stopped" if asset_type == C + "Instance" and state == "terminated" else state


def _ips(value) -> list[str]:
    return [value] if isinstance(value, str) else [str(v) for v in value or []]


def _from_asset(a: dict, p: str) -> Found:
    t, attrs = a["assetType"], a.get("additionalAttributes") or {}
    return Found(
        a["name"], a.get("displayName") or a["name"].rsplit("/", 1)[-1], t, KIND.get(t), p,
        a.get("location"), _state(t, a.get("state")), a.get("labels") or {},
        parse_time(a.get("createTime")), _ips(attrs.get("internalIPs")) + _ips(attrs.get("externalIPs")),
    )  # fmt: skip


async def _direct(ctx, p, out: list[Found]) -> None:
    """Lists each core type; a type whose API is off is skipped, a denied one is raised at the end
    so the others are still listed."""
    denied = None
    for t, endpoint, path, key, aggregated, host, template in _DIRECT:
        url = ctx.endpoints.url(endpoint) + path.format(p=p)
        try:
            if aggregated:
                page = await _get(
                    ctx, url, f"read {key} in {p}"
                )  # shortcut: first page of the aggregated list, add pageToken if a project has more than 500
                groups = [
                    (scope, v.get(key) or []) for scope, v in (page.get("items") or {}).items()
                ]
            else:
                groups = [("global", await _pages(ctx, url, f"read {key} in {p}", key))]
        except CloudError as exc:
            if exc.status != 403:
                raise
            if exc.code != "SERVICE_DISABLED":
                denied = exc
            continue
        for scope, items in groups:
            for i in items:
                nics = i.get("networkInterfaces") or []
                ips = [n.get("networkIP") for n in nics] + [
                    c.get("natIP") for n in nics for c in n.get("accessConfigs") or []
                ]
                facts = {"disks": len(i["disks"])} if t == C + "Instance" and "disks" in i else {}
                if t == C + "SslCertificate" and i.get("expireTime"):
                    facts["expires"] = i["expireTime"]
                name = f"//{host}.googleapis.com/" + template.format(p=p, scope=scope, **i)
                out.append(Found(
                    name, i["name"], t, KIND[t], p,
                    scope.rsplit("/", 1)[-1] if aggregated else i.get("location") or i.get("region"),
                    _state(t, i.get("status") or i.get("state")),
                    i.get("labels") or i.get("resourceLabels") or {},
                    parse_time(i.get("creationTimestamp") or i.get("createTime")
                               or i.get("timeCreated") or i.get("creationTime")),
                    [ip for ip in ips if ip], facts,
                ))  # fmt: skip
    if denied is not None:
        raise denied


async def collect(ctx: Ctx) -> Collected:
    crm = ctx.endpoints.url("gcp_crm")
    ctx.phase("Finding projects")
    projects = [
        x["projectId"]
        for x in await _pages(
            ctx, f"{crm}/v1/projects?filter=lifecycleState:ACTIVE", "list projects", "projects"
        )
    ]
    out: list[Found] = []
    notices, problems = [], []
    asset = ctx.endpoints.url("gcp_asset")
    for p in projects:
        ctx.phase(f"Reading resources in {p}")
        mark = len(out)
        try:
            for a in await _pages(
                ctx,
                f"{asset}/v1/projects/{p}:searchAllResources?pageSize=500",
                f"read resources in {p}",
                "results",
            ):
                out.append(_from_asset(a, p))
            query = quote("policy:(allUsers OR allAuthenticatedUsers)")
            policies = await _pages(
                ctx,
                f"{asset}/v1/projects/{p}:searchAllIamPolicies?pageSize=500&query={query}",
                f"read access in {p}",
                "results",
            )
            public = {r.get("resource") for r in policies}
            for f in out[mark:]:
                if f.kind == "bucket" and f.native_id in public:
                    f.facts["public"] = True
        except CloudError as exc:
            if exc.code == "SERVICE_DISABLED":
                del out[mark:]
                notices.append(Notice(
                    "search_off",
                    f"Cloud Asset API is off in project {p}, so OmniKrux lists the core types only.",
                    f"https://console.cloud.google.com/apis/library/cloudasset.googleapis.com?project={p}",
                ))  # fmt: skip
                try:
                    await _direct(ctx, p, out)
                except CloudError as inner:
                    if inner.status != 403:
                        raise
                    problems.append(
                        f"Project {p}: Grant Viewer (or Cloud Asset Viewer) on project {p}."
                    )
            elif exc.status == 403:
                problems.append(
                    f"Project {p}: Grant Viewer (or Cloud Asset Viewer) on project {p}."
                )
            else:
                raise
    return Collected(out, len(projects), notices, problems)


_FIELDS = {
    C + "Instance": [("Status", "status"), ("Machine type", "machineType"), ("Zone", "zone"), ("CPU platform", "cpuPlatform"), ("Internal IP", "networkInterfaces.0.networkIP"), ("External IP", "networkInterfaces.0.accessConfigs.0.natIP")],
    C + "Disk": [("Status", "status"), ("Size (GB)", "sizeGb"), ("Type", "type"), ("Zone", "zone"), ("Attached to", "users")],
    C + "Network": [("Auto subnets", "autoCreateSubnetworks"), ("Routing", "routingConfig.routingMode"), ("Subnets", "subnetworks")],
    C + "Firewall": [("Network", "network"), ("Direction", "direction"), ("Priority", "priority"), ("Disabled", "disabled")],
    "sqladmin.googleapis.com/Instance": [("State", "state"), ("Version", "databaseVersion"), ("Tier", "settings.tier"), ("Region", "region"), ("Public IP", "ipAddresses.0.ipAddress")],
    "storage.googleapis.com/Bucket": [("Location", "location"), ("Class", "storageClass"), ("Public access prevention", "iamConfiguration.publicAccessPrevention"), ("Created", "timeCreated")],
    "dns.googleapis.com/ManagedZone": [("DNS name", "dnsName"), ("Visibility", "visibility"), ("Name servers", "nameServers")],
    C + "ForwardingRule": [("IP", "IPAddress"), ("Protocol", "IPProtocol"), ("Ports", "portRange"), ("Scheme", "loadBalancingScheme"), ("Target", "target")],
    "certificatemanager.googleapis.com/Certificate": [("Domains", "sanDnsnames"), ("Expires", "expireTime"), ("Scope", "scope")],
    C + "SslCertificate": [("Type", "type"), ("Expires", "expireTime"), ("Domains", "subjectAlternativeNames")],
    "container.googleapis.com/Cluster": [("Status", "status"), ("Version", "currentMasterVersion"), ("Endpoint", "endpoint"), ("Location", "location"), ("Nodes", "currentNodeCount")],
}  # fmt: skip
_BASE = {
    "compute.googleapis.com": ("gcp_compute", "/compute/v1/"),
    "cloudsql.googleapis.com": ("gcp_sql", "/v1/"),
    "sqladmin.googleapis.com": ("gcp_sql", "/v1/"),
    "dns.googleapis.com": ("gcp_dns", "/dns/v1/"),
    "container.googleapis.com": ("gcp_container", "/v1/"),
    "certificatemanager.googleapis.com": ("gcp_certificates", "/v1/"),
}


def _fw_rows(raw: dict) -> list[list[str]]:
    out = raw.get("direction") == "EGRESS"
    peers = raw.get("destinationRanges" if out else "sourceRanges") or raw.get("sourceTags")
    rows = []
    for key, allow in (("allowed", True), ("denied", False)):
        for r in raw.get(key) or []:
            rows.append(rule_row(out, allow, r.get("IPProtocol"), r.get("ports"), peers))
    return rows


async def detail(ctx: Ctx, found: Stored) -> Detail:
    if found.type not in _FIELDS:
        return Detail([], rich=False)
    ctx.phase(f"Reading {found.name}")
    host, _, path = found.native_id.removeprefix("//").partition("/")
    facts, sections = {}, []
    if host == "storage.googleapis.com":
        url = f"{ctx.endpoints.url('gcp_storage')}/storage/v1/b/{path}"
    else:
        endpoint, prefix = _BASE[host]
        url = ctx.endpoints.url(endpoint) + prefix + path
    raw = await _get(ctx, url, f"read {found.name}")
    if host == "storage.googleapis.com":
        if raw.get("iamConfiguration", {}).get("publicAccessPrevention") == "enforced":
            facts["public"] = False
        else:
            try:
                bindings = (await _get(ctx, url + "/iam", f"read access of {found.name}")).get(
                    "bindings"
                ) or []
                members = {m for b in bindings for m in b.get("members") or []}
                facts["public"] = bool(members & {"allUsers", "allAuthenticatedUsers"})
            except CloudError as exc:
                if exc.status not in (403, 404):
                    raise
    elif found.type == C + "Firewall":
        sections = firewall_section(_fw_rows(raw))
    elif found.type == C + "Instance":
        disks = raw.get("disks") or []
        facts["disks"] = len(disks)
        if disks:
            rows = [
                [d.get("deviceName", ""), str(d.get("source", "")).rsplit("/", 1)[-1]]
                for d in disks
            ]
            sections.append(
                {"title": "Attached disks", "columns": ["Device", "Disk"], "rows": rows}
            )
    elif raw.get("expireTime") and found.kind == "certificate":
        facts["expires"] = raw["expireTime"]
    fields = fields_from(raw, _FIELDS[found.type])
    return Detail(fields, sections, facts)
