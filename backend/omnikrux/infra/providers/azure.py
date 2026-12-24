"""Azure reader: subscriptions, then Resource Graph for everything the login can see, each
resource with its properties. Ownership rules and what is hidden before it is kept live here."""

import re
import time
from collections import Counter, defaultdict
from typing import Any

from omnikrux.cloud.endpoints import same_origin
from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.aws import ADMIN_PORTS, _minor
from omnikrux.infra.providers.base import (
    _SECRET_WORDS,
    HIDDEN,
    Collected,
    Ctx,
    Detail,
    Found,
    Stored,
    backoff,
    fields_from,
    firewall_section,
    owned_elsewhere,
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
    "microsoft.certificateregistration/certificateorders": "certificate",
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
    "Resources | project id, name, type, location, resourceGroup, subscriptionId, tags, "
    "managedBy, sku, kind, zones, identity, properties | order by id asc"
)
_GROUPS = (
    "ResourceContainers | where type =~ 'microsoft.resources/subscriptions/resourcegroups' "
    "| project id, name, subscriptionId, managedBy | order by id asc"
)
_PAGE = 500  # rows carry their whole properties, and a page has a size limit
_CLOUD = "Azure"
_VM = "microsoft.compute/virtualmachines"
_DISK = "microsoft.compute/disks"
_AKS = "microsoft.containerservice/managedclusters"
_POOL = f"{_AKS}/agentpools"
_SQL_DB = "microsoft.sql/servers/databases"
_STACK = "/providers/microsoft.resources/deploymentstacks/"
_INTERNET = ("*", "internet", "any", "0.0.0.0/0", "::/0")
_USER_IDENTITY = "microsoft.managedidentity/userassignedidentities"
_AUTH = "2022-04-01"
# role assignment principal type to ours; anything else is an app's identity
_PRINCIPAL = {"User": "entra:user", "Group": "entra:group", "ForeignGroup": "entra:group"}


async def _send(ctx, method, url, action, **kw):
    creds = await ctx.creds()
    headers = {"Authorization": f"Bearer {creds['token']}"}
    return await backoff(
        ctx, lambda: ctx.http.json(method, url, cloud=_CLOUD, action=action, headers=headers, **kw)
    )


async def _graph(ctx: Ctx, subscription: str, query: str) -> list[dict]:
    """Every row of one Resource Graph query over one subscription, all pages."""
    arm = ctx.endpoints.url("azure_arm")
    url = f"{arm}/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01"
    rows: list[dict] = []
    token = None
    while True:
        options = {"$top": _PAGE, **({"$skipToken": token} if token else {})}
        body = {"subscriptions": [subscription], "query": query, "options": options}
        page = await _send(ctx, "POST", url, "list resources", json_body=body)
        rows += page.get("data") or []
        token = page.get("$skipToken")
        if not token:
            return rows


# no new subscription is started after this, so the sync's own limit never throws all away
# shortcut: one subscription at a time, read several at once if a tenant hits this
_BUDGET_SECONDS = 480


async def _listed(ctx: Ctx, url: str, what: str) -> list[dict]:
    arm, items = ctx.endpoints.url("azure_arm"), []
    while url:
        page = await _send(ctx, "GET", url, what)
        items += page.get("value") or []
        nxt = page.get("nextLink")
        url = nxt if isinstance(nxt, str) and same_origin(nxt, arm) else None  # never off-origin
    return items


def _lost_login(exc: CloudError) -> bool:
    return exc.status == 401 or exc.code in ("hub_down", "unknown_account", "cloud_login")


async def _may_read_all(ctx: Ctx, sub: str) -> bool:
    """Resource Graph answers with whatever the login may see, so ask what it may see: without
    a read of everything, a missing resource is not a deleted one."""
    url = (
        f"{ctx.endpoints.url('azure_arm')}/subscriptions/{sub}"
        "/providers/Microsoft.Authorization/permissions?api-version=2022-04-01"
    )
    granted = await _listed(ctx, url, "read your role")
    return any(
        {"*", "*/read"} & set(p.get("actions") or [])
        and not any(a == "*" or a.lower().endswith("/read") for a in p.get("notActions") or [])
        for p in granted
    )


async def _stacked(ctx: Ctx, sub: str) -> dict[str, str]:
    """Each resource a Deployment Stack manages, to the stack's name."""
    # shortcut: stacks made on the subscription only, add each resource group's when asked for
    url = (
        f"{ctx.endpoints.url('azure_arm')}/subscriptions/{sub}"
        "/providers/Microsoft.Resources/deploymentStacks?api-version=2024-03-01"
    )
    return {
        str(r["id"]).lower(): s.get("name")
        for s in await _listed(ctx, url, "list deployment stacks")
        for r in pick(s, "properties.resources") or []
        if r.get("id")
    }


async def _assigned(ctx: Ctx, sub: str, found: dict[str, dict]) -> int:
    """Adds who holds a role anywhere in (or above) the subscription, to `found` by principal id."""
    base = f"{ctx.endpoints.url('azure_arm')}/subscriptions/{sub}/providers/Microsoft.Authorization"
    names = {
        _tail(str(r.get("id"))).lower(): pick(r, "properties.roleName")
        for r in await _listed(ctx, f"{base}/roleDefinitions?api-version={_AUTH}", "read roles")
    }
    url = f"{base}/roleAssignments?api-version={_AUTH}"
    mine = set()
    for a in await _listed(ctx, url, "read role assignments"):
        p = a.get("properties") or {}
        if not (pid := p.get("principalId")):
            continue
        mine.add(pid)
        role = _tail(str(p.get("roleDefinitionId") or ""))
        entry = found.setdefault(
            pid, {"kind": p.get("principalType"), "scope": sub, "roles": set()}
        )
        entry["roles"].add(f"{names.get(role.lower()) or role} at {p.get('scope')}")
    return len(mine)


def _principals(assigned: dict[str, dict], rows: list[dict]) -> list[Found]:
    """The principals that hold a role. A managed identity takes its name from the resource it
    belongs to.
    Users, groups and apps show by object id: names live in Microsoft Graph, and the hub lends an
    ARM token only. Compliance names users and groups from the hub's own directory read.
    shortcut: apps (service principals) show by object id everywhere, as the directory read lacks
    Application.Read.All; add a read-only hub lookup when reviewers need their names."""
    identities = {}
    for r in rows:
        own = r["type"].lower() == _USER_IDENTITY
        if pid := pick(r, "properties.principalId") if own else pick(r, "identity.principalId"):
            identities[pid] = r["name"]
    out = []
    for pid, a in assigned.items():
        type_ = _PRINCIPAL.get(a["kind"]) or (
            "entra:managedidentity" if pid in identities else "entra:serviceprincipal"
        )
        roles = sorted(a["roles"])
        out.append(
            Found(
                pid,
                identities.get(pid, pid),
                type_,
                None,
                a["scope"],
                props={"principalId": pid, "principalType": a["kind"], "roles": roles},
                cells={"roles": "; ".join(roles)},
                ownership="elsewhere",
                reason="Kept in Microsoft Entra ID, so it is not written as code here.",
            )
        )
    return out


def _iam_row(label: str, status: str, count: int | None, message: str | None) -> dict:
    return {"service": "iam", "region": label, "status": status, "count": count,
            "action": "Reader" if status == "denied" else None, "message": message}  # fmt: skip


async def collect(ctx: Ctx) -> Collected:
    arm = ctx.endpoints.url("azure_arm")
    ctx.phase("Finding subscriptions")
    url = f"{arm}/subscriptions?api-version=2022-12-01"
    subs = await _listed(ctx, url, "list subscriptions")
    off = ("Disabled", "Deleted")  # Warned and PastDue still run and can still be read
    problems = [
        f"Subscription {s.get('displayName') or s['subscriptionId']}: it is {s.get('state')}."
        for s in subs
        if s.get("state") in off
    ]
    enabled = [s for s in subs if s.get("state") not in off]
    names = Counter(s.get("displayName") for s in enabled)
    labels = {}
    for s in enabled:
        sub, name = s["subscriptionId"], s.get("displayName")
        labels[sub] = sub if not name else name if names[name] == 1 else f"{name} ({sub[:8]})"
    for label in labels.values():
        ctx.step("resource-graph", label, "waiting", None)
    rows: list[dict] = []
    groups: dict[tuple[str, str], str] = {}  # (subscription, resource group) to its manager
    coverage: list[dict] = []
    # a disabled subscription still holds its resources; a deleted one does not
    unread = {s["subscriptionId"] for s in subs if s.get("state") == "Disabled"}
    refused: CloudError | None = None
    stacks: dict[str, str] = {}
    assigned: dict[str, dict] = {}
    iam: list[dict] = []
    answered = 0
    stop_at = time.monotonic() + _BUDGET_SECONDS
    for sub, label in labels.items():
        ctx.phase(f"Reading subscription {label}")
        ctx.step("resource-graph", label, "reading", None)
        row = {"service": "resource-graph", "region": label, "status": "read", "count": None,
               "action": None, "message": None}  # fmt: skip
        if time.monotonic() > stop_at:
            unread.add(sub)
            row |= {"status": "failed", "message": "Not read in time."}
            problems.append(f"Subscription {label}: {row['message']}")
            ctx.step("resource-graph", label, "failed", None)
            coverage.append(row)
            iam.append(_iam_row(label, "failed", None, row["message"]))
            continue
        try:
            mine = await _graph(ctx, sub, _QUERY)
            containers = await _graph(ctx, sub, _GROUPS)
        except CloudError as exc:
            if _lost_login(exc):
                raise
            refused = refused or exc
            unread.add(sub)
            denied = exc.status == 403
            row["status"] = "denied" if denied else "failed"
            row["action"] = "Reader" if denied else None
            row["message"] = (
                "Grant the Reader role on this subscription." if denied else exc.message
            )
            problems.append(f"Subscription {label}: {row['message']}")
            iam.append(_iam_row(label, row["status"], None, row["message"]))
        else:
            rows += mine
            for g in containers:
                if g.get("managedBy"):
                    groups[sub, g["name"].lower()] = g["managedBy"]
            row["count"] = len(mine)
            answered += 1
            try:
                if not await _may_read_all(ctx, sub):
                    row |= {"status": "denied", "action": "Reader",
                            "message": "Only part of it can be read. Grant the Reader role on "
                                       "this subscription."}  # fmt: skip
            except CloudError as exc:
                if _lost_login(exc):
                    raise
                row |= {"status": "failed", "message": f"Your role couldn't be read. {exc.message}"}
            if row["status"] != "read":  # what it didn't show this time may still be there
                unread.add(sub)
                problems.append(f"Subscription {label}: {row['message']}")
            try:
                stacks |= await _stacked(ctx, sub)
            except CloudError as exc:
                if _lost_login(exc):
                    raise
                problems.append(f"Subscription {label}: deployment stacks couldn't be read.")
            try:
                count = await _assigned(ctx, sub, assigned)
            except CloudError as exc:
                if _lost_login(exc):
                    raise
                status = "denied" if exc.status == 403 else "failed"
                message = f"Subscription {label}: role assignments couldn't be read. {exc.message}"
                problems.append(message)
                iam.append(_iam_row(label, status, None, message))
            else:  # a login that reads only part of the subscription may see only part of these
                message = None if row["status"] == "read" else row["message"]
                iam.append(_iam_row(label, row["status"], count, message))
        status = "done" if row["status"] == "read" else row["status"]
        ctx.step("resource-graph", label, status, row["count"])
        coverage.append(row)
        if row["status"] == "read":
            per_type = Counter(r["type"].lower() for r in mine)
            coverage += [row | {"service": t, "count": n} for t, n in sorted(per_type.items())]
    failed = [c for c in coverage if c["status"] == "failed"]
    if not answered and (refused or failed):  # nothing read: the account failed, say where
        if failed:  # unreachable, throttled or out of time; a refusal keeps Azure's own words
            message = f"Nothing could be read from Azure. {failed[0]['message']}"
            status, code = (refused.status, refused.code) if refused else (None, None)
            refused = CloudError(message, status=status, code=code)
        refused.coverage = coverage
        raise refused
    found = _resources(rows)
    _own(found, rows, groups, stacks)
    found += _principals(assigned, rows)
    coverage += iam
    regions = sorted({f.region for f in found if f.region and f.region != "global"})
    return Collected(
        found,
        len(subs),
        [],
        problems,
        coverage=coverage,
        regions=[{"region": r, "enabled": True} for r in regions],
        unread={("entra", None)} if any(r["status"] != "read" for r in iam) else set(),
        unread_scopes=unread,
    )


def _ids(items: Any) -> list[str]:
    """The lower-case `id` of each reference in a list."""
    return [str(i["id"]).lower() for i in items or [] if isinstance(i, dict) and i.get("id")]


def _tail(resource_id: str) -> str:
    return resource_id.rstrip("/").rsplit("/", 1)[-1]


def _props(index: dict, resource_id: str) -> dict:
    return pick(index.get(resource_id) or {}, "properties") or {}


def _state(low: str, props: dict) -> str | None:
    if low == _VM and (power := pick(props, "extended.instanceView.powerState.code")):
        return str(power).rsplit("/", 1)[-1].lower()
    if low == _AKS and pick(props, "powerState.code") == "Stopped":
        return "stopped"
    keys = ("diskState",) if low == _DISK else ("state", "status")
    for key in (*keys, "provisioningState"):
        if isinstance(props.get(key), str) and props[key]:
            return props[key].lower()
    return None


def _resources(rows: list[dict]) -> list[Found]:
    index = {r["id"].lower(): r for r in rows}
    disks = Counter(
        r["managedBy"].lower() for r in rows if r["type"].lower() == _DISK and r.get("managedBy")
    )
    used: dict[str, Counter] = defaultdict(Counter)  # security group to what it guards
    for r in rows:
        low, props = r["type"].lower(), r.get("properties") or {}
        if low == "microsoft.network/networkinterfaces":
            for nsg in _ids([props.get("networkSecurityGroup")]):
                used[nsg]["network interface"] += 1
        elif low == "microsoft.network/virtualnetworks":
            for subnet in props.get("subnets") or []:
                for nsg in _ids([pick(subnet, "properties.networkSecurityGroup")]):
                    used[nsg]["subnet"] += 1
    found = []
    for r in rows:
        low, props = r["type"].lower(), r.get("properties") or {}
        try:
            facts, cells, ips = _typed(r, low, props, index, used)
        except (AttributeError, KeyError, TypeError, ValueError):
            facts, cells, ips = {}, {}, []  # an odd shape stays a plain row, the scan goes on
        if low == _VM:
            facts["disks"] = disks.get(r["id"].lower(), 0)
        times = ("timeCreated", "creationTime", "creationDate")
        doc = ("resourceGroup", "managedBy", "sku", "kind", "zones", "properties")
        found.append(
            Found(
                r["id"],
                r["name"],
                low,
                KIND.get(low),
                r["subscriptionId"],
                r.get("location"),
                _state(low, props),
                _tags(r.get("tags")),
                parse_time(next((props[k] for k in times if props.get(k)), None)),
                ips,
                facts,
                props=_hide({k: r[k] for k in doc if r.get(k)}),
                cells=cells | {"resource_group": r.get("resourceGroup")},
            )
        )
        if low == _AKS:
            found += _pools(r, props)
    _versions([f for f in found if f.type == _AKS])
    return found


def _typed(r: dict, low: str, props: dict, index: dict, used: dict) -> tuple[dict, dict, list]:
    """What the looks read, the typed columns, and the addresses of one resource."""
    facts: dict[str, Any] = {}
    cells: dict[str, Any] = {}
    ips: list[str] = []
    sku = pick(r, "sku.name")
    zone = ", ".join(r.get("zones") or []) or None
    if low == _VM:
        private, public, guards = [], [], []
        for nic_id in _ids(pick(props, "networkProfile.networkInterfaces")):
            nic = _props(index, nic_id)
            guards += [_tail(i) for i in _ids([nic.get("networkSecurityGroup")])]
            for config in nic.get("ipConfigurations") or []:
                if address := pick(config, "properties.privateIPAddress"):
                    private.append(address)
                for pip in _ids([pick(config, "properties.publicIPAddress")]):
                    if address := _props(index, pip).get("ipAddress"):
                        public.append(address)
        ips = private + public
        os_type = str(pick(props, "storageProfile.osDisk.osType") or "").lower()
        image = pick(props, "storageProfile.imageReference") or {}
        facts["os"] = os_type if os_type in ("linux", "windows") else None
        facts["os_detail"] = (
            " ".join(str(image[k]) for k in ("offer", "sku") if image.get(k)) or None
        )
        cells = {
            "instance_type": pick(props, "hardwareProfile.vmSize"),
            "zone": zone,
            "private_ip": ", ".join(private) or None,
            "public_ip": ", ".join(public) or None,
            "security_groups": ", ".join(guards) or None,
        }
    elif low == _DISK:
        kind = pick(props, "encryption.type")
        platform = kind == "EncryptionAtRestWithPlatformKey"
        cells = {
            "size": props.get("diskSizeGB"),
            "volume_type": sku,
            "encryption": ("Platform key" if platform else "Customer key") if kind else None,
            "zone": zone,
            "attached_to": _tail(r["managedBy"]) if r.get("managedBy") else "nothing",
        }
    elif low == "microsoft.storage/storageaccounts":
        if isinstance(props.get("allowBlobPublicAccess"), bool):
            facts["public"] = cells["public"] = props["allowBlobPublicAccess"]
        if source := pick(props, "encryption.keySource"):
            cells["encryption"] = (
                "Microsoft key" if source == "Microsoft.Storage" else "Customer key"
            )
    elif low == "microsoft.network/networksecuritygroups":
        facts["open_ports"] = _open_ports(props.get("securityRules") or [])
        inbound = [row[1] for row in _nsg_rows(r) if row[0] == "In"]
        more = f"; {len(inbound) - 5} more" if len(inbound) > 5 else ""
        guards = sorted((used.get(r["id"].lower()) or {}).items())
        cells = {
            "inbound": "; ".join(inbound[:5]) + more or "none",
            "open_to_internet": ", ".join(map(str, facts["open_ports"])),
            "attached_to": ", ".join(f"{n} {what}{'' if n == 1 else 's'}" for what, n in guards)
            or "nothing",
        }
    elif low in ("microsoft.sql/servers", _SQL_DB):
        server = props
        if low == _SQL_DB:
            server = _props(index, r["id"].lower().rsplit("/databases/", 1)[0])
        access = server.get("publicNetworkAccess")
        size = props.get("maxSizeBytes")
        cells = {
            "engine": "SQL Server",
            "class": sku,
            "storage": round(size / 1024**3) if isinstance(size, int) else None,
            "endpoint": server.get("fullyQualifiedDomainName"),
            "public": access == "Enabled" if access else None,
        }
    elif low.startswith(("microsoft.dbforpostgresql/", "microsoft.dbformysql/")):
        engine = "PostgreSQL" if "postgresql" in low else "MySQL"
        mode = pick(props, "highAvailability.mode")
        access = pick(props, "network.publicNetworkAccess") or props.get("publicNetworkAccess")
        days = pick(props, "backup.backupRetentionDays")
        cells = {
            "engine": f"{engine} {props.get('version') or ''}".strip(),
            "class": sku,
            "multi_az": mode != "Disabled" if mode else None,
            "storage": pick(props, "storage.storageSizeGB"),
            "endpoint": props.get("fullyQualifiedDomainName"),
            "public": access == "Enabled" if access else None,
            "backups": f"{days} day{'' if days == 1 else 's'}" if days else None,
        }
    elif low in ("microsoft.network/loadbalancers", "microsoft.network/applicationgateways"):
        cells = _balancer(low, props, index)
    elif low == _AKS:
        private = pick(props, "apiServerAccessProfile.enablePrivateCluster")
        pools = props.get("agentPoolProfiles") or []
        cells = {
            "version": props.get("currentKubernetesVersion") or props.get("kubernetesVersion"),
            "endpoint": "private" if private else "public",
            "node_groups": "; ".join(
                f"{p.get('name')} ({p.get('vmSize') or 'size unknown'}, {p.get('count', '?')} nodes)"
                for p in pools
            )
            or "none",
            "nodes": sum(p.get("count") or 0 for p in pools),
        }
    elif KIND.get(low) == "certificate":
        if expires := props.get("expirationDate") or props.get("expirationTime"):
            facts["expires"] = expires
        cells = {"subject": props.get("subjectName") or props.get("distinguishedName")}
    return facts, cells, ips


def _balancer(low: str, props: dict, index: dict) -> dict:
    fronts = props.get("frontendIPConfigurations") or []
    public = [i for f in fronts for i in _ids([pick(f, "properties.publicIPAddress")])]
    addresses = [
        pick(_props(index, i), "dnsSettings.fqdn") or _props(index, i).get("ipAddress")
        for i in public
    ] or [pick(f, "properties.privateIPAddress") for f in fronts]
    pools = props.get("backendAddressPools") or []
    if low.endswith("loadbalancers"):
        listeners = [
            f"{pick(x, 'properties.protocol')}:{pick(x, 'properties.frontendPort')}"
            for x in props.get("loadBalancingRules") or []
        ]
        members = ("backendIPConfigurations", "loadBalancerBackendAddresses")
        targets = sum(max(len(pick(p, f"properties.{m}") or []) for m in members) for p in pools)
    else:
        ports = {
            str(i.get("id")).lower(): pick(i, "properties.port")
            for i in props.get("frontendPorts") or []
        }
        listeners = [
            f"{pick(x, 'properties.protocol')}:"
            f"{ports.get(str(pick(x, 'properties.frontendPort.id')).lower(), '?')}"
            for x in props.get("httpListeners") or []
        ]
        targets = sum(len(pick(p, "properties.backendAddresses") or []) for p in pools)
    return {
        "scheme": "internet-facing" if public else "internal",
        "dns": ", ".join(a for a in addresses if a) or None,
        "listeners": ", ".join(listeners) or "none",
        "targets": f"{targets} in backend pools" if targets else "none",
    }


def _pools(r: dict, props: dict) -> list[Found]:
    """A cluster's node pools: Resource Graph keeps them inside the cluster."""
    out = []
    for p in props.get("agentPoolProfiles") or []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        count = p.get("count")
        out.append(
            Found(
                f"{r['id']}/agentPools/{p['name']}",
                p["name"],
                _POOL,
                None,
                r["subscriptionId"],
                r.get("location"),
                str(p.get("provisioningState") or "").lower() or None,
                _tags(p.get("tags")),
                props=_hide(p),
                cells={
                    "cluster": r["name"],
                    "instance_types": p.get("vmSize"),
                    "sizes": f"{p.get('minCount', count)}, {count}, {p.get('maxCount', count)}",
                    "nodes": count,
                    "resource_group": r.get("resourceGroup"),
                },
                parent=r["id"],
            )
        )
    return out


def _versions(clusters: list[Found]) -> None:
    """Each cluster's Kubernetes version against the newest one in this login."""
    versions = [_minor(f.cells.get("version")) for f in clusters]
    newest = max((v for v in versions if v), default=None)
    for f, v in zip(clusters, versions, strict=True):
        if v and v < newest:
            gap = f"{newest[1] - v[1]} behind" if newest[0] == v[0] else "behind"
            f.cells["version"] = f"{f.cells['version']} ({gap} {newest[0]}.{newest[1]})"


def _covers(rule: dict, port: int) -> bool:
    for span in rule.get("destinationPortRanges") or [rule.get("destinationPortRange")]:
        low, _, high = str(span).partition("-")
        if span == "*" or (low.isdigit() and int(low) <= port <= int(high or low)):
            return True
    return False


def _open_ports(rules: list[dict]) -> list[int]:
    """The admin ports the internet reaches: for each, the first inbound rule by priority that
    speaks for the whole internet decides, as Azure does."""
    inbound = sorted(
        (r.get("properties") or {} for r in rules), key=lambda p: p.get("priority") or 0
    )
    out = []
    for port in ADMIN_PORTS:
        for p in inbound:
            sources = p.get("sourceAddressPrefixes") or [p.get("sourceAddressPrefix")]
            if (
                p.get("direction") != "Inbound"
                or str(p.get("protocol")).lower() not in ("tcp", "*")
                or not any(str(s).lower() in _INTERNET for s in sources)
                or not _covers(p, port)
            ):
                continue
            if p.get("access") == "Allow":
                out.append(port)
            elif p.get("destinationAddressPrefix") != "*":
                continue  # a deny for some addresses only leaves the others open
            break
    return out


# ---------------------------------------------------------------- ownership


def _own(
    found: list[Found],
    rows: list[dict],
    groups: dict[tuple[str, str], str],
    stacks: dict[str, str],
) -> None:
    ids = {f.native_id.lower(): f.native_id for f in found}
    managers = {r["id"].lower(): r["managedBy"] for r in rows if r.get("managedBy")}
    os_disks: dict[str, Found] = {}
    data_disks: dict[str, Found] = {}
    for f in found:
        if f.type == _VM:
            storage = pick(f.props, "properties.storageProfile") or {}
            for disk in _ids([pick(storage, "osDisk.managedDisk")]):
                os_disks[disk] = f
            for d in storage.get("dataDisks") or []:
                for disk in _ids([d.get("managedDisk")]):
                    data_disks[disk] = f

    def made(f: Found, reason: str, parent: str | None = None) -> None:
        f.ownership, f.reason = "cloud_made", reason
        if parent:
            f.parent = ids.get(parent.lower())

    for f in found:
        low = f.native_id.lower()
        props = (f.props or {}).get("properties") or {}
        by = managers.get(low)
        group = str(f.cells.get("resource_group") or "")
        above = groups.get((f.scope, group.lower()))
        stack = stacks.get(low) or next(
            (_tail(m) for m in (by, above) if m and _STACK in m.lower()), None
        )
        if low in data_disks:
            f.parent = data_disks[low].native_id  # service, environment and owner come with it
        elif f.type == _SQL_DB:
            f.parent = ids.get(low.rsplit("/databases/", 1)[0])
        if stack:
            f.ownership, f.reason = "elsewhere", f"Managed by Deployment Stack {stack}."
        elif f.type == "microsoft.compute/snapshots":
            made(f, "A snapshot is a point in time backup, so it is not written as code.")
        elif above:
            made(f, f"In resource group {group}, which {_tail(above)} manages.", above)
        elif low in os_disks:
            vm = os_disks[low]
            made(f, f"OS disk of virtual machine {vm.name}.", vm.native_id)
        elif f.type == _VM and (scale := pick(props, "virtualMachineScaleSet.id")):
            made(f, f"Made by scale set {_tail(scale)}.", scale)
        elif f.type == "microsoft.network/networkinterfaces" and (
            endpoint := pick(props, "privateEndpoint.id")
        ):
            made(f, f"Network card of private endpoint {_tail(endpoint)}.", endpoint)
        elif f.type == "microsoft.network/networkwatchers":
            made(f, "Network Watcher, which Azure turns on by itself.")
        elif f.type == _SQL_DB and f.name == "master":
            made(f, "The system database of its SQL server.")
        elif (
            f.type == "microsoft.operationalinsights/workspaces"
            and group.lower().startswith("defaultresourcegroup-")
            and f.name.lower().startswith("defaultworkspace-")
        ):
            made(f, "The default Log Analytics workspace Azure made.")
        elif f.type == "microsoft.alertsmanagement/smartdetectoralertrules" and (
            f.name.lower().startswith("failure anomalies - ")
        ):
            made(f, "Added by Application Insights.")
        elif by and f.type == _DISK:
            if "/virtualmachinescalesets/" in by.lower():  # otherwise only attached to a VM
                made(f, f"Disk of a scale set machine ({_tail(by)}).")
        elif by:
            f.ownership, f.reason = "elsewhere", f"Managed by {_tail(by)}."
        if f.ownership is None and (why := owned_elsewhere(f.tags)):
            f.ownership, f.reason = "elsewhere", why


# ---------------------------------------------------------------- what is never kept
#
# On top of `base.redact`, which the sync runs on every document.

# the whole value goes: scripts, startup data, free-form configuration, secret-carrying links
_WHOLE = {
    "customdata", "outputs", "settings", "protectedsettings", "script", "scriptcontent",
    "scripturi", "commandtoexecute", "arguments", "inline", "definition", "parameters",
    "securevalue", "webhookurl", "webhookuri", "serviceuri", "callbackurl",
}  # fmt: skip
# the names stay, every value goes
_PAIRS = {
    "appsettings", "env", "headers", "httpheaders", "customheaders",
    "webhookheaders",
}  # fmt: skip
_IN_TEXT = re.compile(r"(?i)((?:sig|code|key|token|secret|signature|password|pwd)=)[^&;\s\"']+")
# a URI password with a slash in it (base64 keys), which base.redact leaves alone; not a port
_URI = re.compile(r"(://[^/\s:@]+:)(?!\d+/)[^@\s\"']+@")


def _tags(tags: Any) -> dict[str, str]:
    return {
        str(k): HIDDEN
        if any(w in str(k).lower().replace("_", "") for w in _SECRET_WORDS)
        else _hide(str(v))
        for k, v in (tags or {}).items()
    }


def _hide(doc: Any) -> Any:
    if isinstance(doc, list):
        return [_hide(v) for v in doc]
    if isinstance(doc, str):
        return _URI.sub(rf"\g<1>{HIDDEN}@", _IN_TEXT.sub(lambda m: m.group(1) + HIDDEN, doc))
    if not isinstance(doc, dict):
        return doc
    out = {}
    for key, value in doc.items():
        label = str(key).lower().replace("_", "").replace("-", "")
        bare = label.rstrip("0123456789").removesuffix("s")
        secret_key = (  # primaryKey, sharedKey, key1, keys; never a public key or a pair's name
            bare.endswith("key")
            and not bare.endswith("publickey")
            and not (label == "key" and "value" in doc)
        )
        if value in (None, "", [], {}) or isinstance(value, bool):
            out[key] = value
        elif label in _WHOLE or secret_key:
            out[key] = HIDDEN
        elif label in _PAIRS and isinstance(value, dict):
            out[key] = dict.fromkeys(value, HIDDEN)
        elif label in _PAIRS and isinstance(value, list):
            out[key] = [
                {"name": v.get("name") or v.get("key"), "value": HIDDEN}
                if isinstance(v, dict)
                else HIDDEN
                for v in value
            ]
        else:
            out[key] = _hide(value)
    return out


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
        url = f"{ctx.endpoints.url('azure_arm')}{found.native_id}/blobServices/default"
        try:
            blob = await _send(ctx, "GET", f"{url}?api-version={API[low]}", f"read {found.name}")
        except CloudError:
            pass  # refused, or an account without blobs: no cell, never "off"
        else:
            on = pick(blob, "properties.isVersioningEnabled") is True
            fields.append(("Versioning", "on" if on else "off"))
    elif low == "microsoft.web/certificates" and pick(raw, "properties.expirationDate"):
        facts["expires"] = raw["properties"]["expirationDate"]
    return Detail(fields, sections, facts)
