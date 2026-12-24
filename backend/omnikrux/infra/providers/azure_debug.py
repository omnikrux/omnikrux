"""Azure debug reads (L2). Path check: network security groups (subnet and NIC, with Azure's
default rules), route tables and peerings. What changed: the Activity Log. Health: Resource
Health and the VM instance view. Access: role and deny assignments. All free ARM reads."""

import asyncio
import ipaddress
import re
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from urllib.parse import quote, urlsplit

from omnikrux.cloud.endpoints import same_origin
from omnikrux.cloud.http import CloudError
from omnikrux.infra.net import (
    ALLOW,
    DENY,
    INTERNET,
    UNSURE,
    End,
    Layer,
    Route,
    Rule,
    public_over_ipv6_only,
)
from omnikrux.infra.providers import azure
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

NET_API = "2023-09-01"
AUTH_API = "2022-04-01"
API = {"microsoft.sql/servers": "2021-11-01"}  # what azure.API does not list
VM = "microsoft.compute/virtualmachines"
VNET = "microsoft.network/virtualnetworks"
WINDOW = "90 days"
PAGE = 50
WRITE_PAGES = 10  # Activity Log pages the watcher reads per subscription and round
NO_PATH = ("A path check covers virtual machines, databases, load balancers and application "
           "gateways.")  # fmt: skip
LB_CLIENT = ("An Azure load balancer passes the client's address on, so its backends see the "
             "client, not the load balancer.")  # fmt: skip
NAMES = ("People and apps are shown by type and id: their names live in Microsoft Graph, which "
         "OmniKrux doesn't read.")  # fmt: skip
EVERYONE = "00000000-0000-0000-0000-000000000000"
# Azure's default rules, in every NSG: (name, priority, access, peer). The inbound default
# AllowAzureLoadBalancerInBound (65001) is left out: it admits only Azure's health probe address
# (168.63.129.16), never a path a user checks, and would make every internet check unsure.
_DEFAULTS = {
    "Inbound": [("AllowVnetInBound", 65000, "Allow", "VirtualNetwork"),
                ("DenyAllInBound", 65500, "Deny", "*")],
    "Outbound": [("AllowVnetOutBound", 65000, "Allow", "VirtualNetwork"),
                 ("AllowInternetOutBound", 65001, "Allow", "Internet"),
                 ("DenyAllOutBound", 65500, "Deny", "*")],
}  # fmt: skip
_HOP = {"virtualappliance": "appliance", "none": "blackhole", "internet": "internet",
        "vnetlocal": "local", "virtualnetworkgateway": "gateway"}  # fmt: skip
_WHO = {"ServicePrincipal": "Service principal", "ForeignGroup": "Foreign group"}


# ---------------------------------------------------------------- reads


def _arm(ctx: Ctx) -> str:
    return ctx.endpoints.url("azure_arm")


def _sub(rid: str) -> str:
    parts = rid.split("/")
    return parts[2] if len(parts) > 2 and parts[1].lower() == "subscriptions" else rid


def _last(rid: str) -> str:
    return rid.rstrip("/").rsplit("/", 1)[-1]


def _type(rid: str) -> str:
    """ "/subscriptions/s/.../providers/Microsoft.Sql/servers/a/databases/b" -> "Microsoft.Sql/
    servers/databases"."""
    parts = rid.rsplit("/providers/", 1)[-1].split("/")
    return "/".join([parts[0], *parts[1::2]])


async def _call(ctx: Ctx, url: str, what: str, sub: str, need: str, provider: str | None = None):
    """One ARM read; a refusal becomes the exact grant, an unregistered provider the fix."""
    try:
        return await azure._send(ctx, "GET", url, what)
    except CloudError as exc:
        if exc.status == 403 or exc.code == "AuthorizationFailed":
            raise CloudError(f"Grant Reader on subscription {sub} (it includes {need}).",
                             status=403, code="no_permission") from None  # fmt: skip
        if exc.status == 409 and provider:  # MissingSubscriptionRegistration
            raise CloudError(f"Register the {provider} provider on subscription {sub}.",
                             status=409) from None  # fmt: skip
        raise


async def _get(ctx: Ctx, rid: str) -> dict:
    t = _type(rid)
    api = azure.API.get(t.lower()) or API.get(t.lower(), NET_API)
    url = f"{_arm(ctx)}{rid}?api-version={api}"
    return await _call(ctx, url, f"read {_last(rid)}", _sub(rid), f"{t}/read")


async def _maybe(ctx: Ctx, rid: str | None) -> dict | None:
    return await _get(ctx, rid) if rid else None


async def _pages(ctx: Ctx, url: str, what: str, sub: str, need: str) -> list[dict]:
    arm, items = _arm(ctx), []
    while url:
        page = await _call(ctx, url, what, sub, need)
        items += page.get("value") or []
        nxt = page.get("nextLink")
        url = nxt if isinstance(nxt, str) and same_origin(nxt, arm) else None  # never off-origin
    return items


# ---------------------------------------------------------------- network model


def _net(text: str):
    try:
        return ipaddress.ip_network(text, strict=False)
    except ValueError:
        return None


def _proto(value) -> str:
    return "all" if value in (None, "*") else str(value).lower()


def _asg(rid: str) -> str:
    parts = rid.lower().split("/")  # rule peers and End groups: "asg:<group>/<name>"
    return f"asg:{parts[4]}/{parts[-1]}"


def _asgs(p: dict, side: str) -> list[str]:
    return [_asg(a["id"]) for a in p.get(f"{side}ApplicationSecurityGroups") or [] if a.get("id")]


def _prefixes(p: dict, side: str) -> list[str]:
    return [x for x in p.get(f"{side}AddressPrefixes") or [p.get(f"{side}AddressPrefix")] if x]


def _tag(prefix: str, space: list[str]) -> list[str]:
    """One NSG address as path check peers: a CIDR, "*", the internet, or an unreadable tag."""
    low = prefix.lower()
    if prefix == "*" or _net(prefix):
        return [prefix]
    if low == "internet":
        return [INTERNET]
    if low == "virtualnetwork" and space:
        # shortcut: VirtualNetwork is the VNet and its connected peerings; on-premises spaces a
        # VPN gateway adds are left out, read the gateway's connections if users need them
        return list(space)
    return [f"?the service tag {prefix}"]


def _applies(p: dict, side: str, mine: list[str], groups: set[str]) -> str:
    """Does the rule's own side (destination inbound, source outbound) cover this end: yes,
    part or no."""
    asgs = _asgs(p, side)
    if asgs:
        return "yes" if groups & set(asgs) else "no"
    got, nets = "no", [_net(m) for m in mine]
    for x in _prefixes(p, side) or ["*"]:
        if x.lower() in ("*", "virtualnetwork"):
            return "yes"
        rule = _net(x)
        if x.lower() == "internet" or (rule and not nets):
            continue
        if rule is None:
            got = "part"
        elif all(m and m.version == rule.version and m.subnet_of(rule) for m in nets):
            return "yes"
        elif any(m and m.version == rule.version and m.overlaps(rule) for m in nets):
            got = "part"
    return got


def _ports(p: dict) -> list[tuple[int, int] | None]:
    out: list[tuple[int, int] | None] = []
    for x in p.get("destinationPortRanges") or [p.get("destinationPortRange") or "*"]:
        if x == "*":
            return [None]
        lo, _, hi = str(x).partition("-")
        out.append((int(lo), int(hi or lo)))
    return out


def _default(name: str, priority: int, access: str, peer: str, direction: str) -> dict:
    side = "source" if direction == "Inbound" else "destination"
    return {"name": name, "properties": {"priority": priority, "access": access,
            "direction": direction, "protocol": "*", f"{side}AddressPrefix": peer}}  # fmt: skip


def _rules(nsg: dict, out: bool, mine: list[str], groups: set[str], space: list[str]) -> list[Rule]:
    direction = "Outbound" if out else "Inbound"
    peer_side, own_side = ("destination", "source") if out else ("source", "destination")
    name = nsg.get("name") or _last(nsg["id"])
    raws = (pick(nsg, "properties.securityRules") or []) + [
        _default(*d, direction) for d in _DEFAULTS[direction]
    ]
    rules = []
    for r in raws:
        p = r.get("properties") or {}
        if p.get("direction") != direction:
            continue
        label = f"{name} rule {r.get('name')}"
        own = _applies(p, own_side, mine, groups)
        if own == "no":
            continue
        peers = [t for x in _prefixes(p, peer_side) for t in _tag(x, space)] + _asgs(p, peer_side)
        if own == "part":
            peers = [f"?{label}, which covers only some of this end's addresses"]
        if p.get("sourcePortRange") not in (None, "*") or p.get("sourcePortRanges") not in (
            None,
            [],
            ["*"],
        ):  # the neutral model has no source ports; a limit on them makes the rule unsure
            peers = [f"?{label} limits source ports"]
        action = ALLOW if p.get("access") == "Allow" else DENY
        for ports in _ports(p):
            rules.append(Rule(label, action, _proto(p.get("protocol")), ports, peers or ["*"],
                              p.get("priority", 0)))  # fmt: skip
    return rules


def _layer(nsg: dict, mine: list[str], groups: set[str], space: list[str]) -> Layer:
    name = nsg.get("name") or _last(nsg["id"])
    return Layer(f"network security group {name}", nsg.get("id"), True,
                 _rules(nsg, False, mine, groups, space), _rules(nsg, True, mine, groups, space))  # fmt: skip


def _udrs(table: dict | None) -> list[Route]:
    out = []
    for r in pick(table, "properties.routes") or []:
        p = r.get("properties") or {}
        # shortcut: routes to a service tag are left out; the longest CIDR match still holds
        if _net(p.get("addressPrefix") or ""):
            kind = _HOP.get(str(p.get("nextHopType")).lower(), "other")
            out.append(Route(p["addressPrefix"], p.get("nextHopIpAddress") or r.get("name") or kind,
                             kind))  # fmt: skip
    return out


def _cidrs(subnet: dict) -> list[str]:
    p = subnet.get("properties") or {}
    return p.get("addressPrefixes") or [x for x in [p.get("addressPrefix")] if x]


async def _end(ctx: Ctx, found: Stored, kind: str, subnet_id: str | None,
               addrs: list[str] | None = None, *, nic_nsg: str | None = None,
               groups: set[str] | None = None, internet: str = DENY, why: str = "",
               unsure: tuple[str, ...] = (), nsg: bool = True, private: bool = False) -> End:  # fmt: skip
    """One end in one subnet: its NSGs (Azure order), its routes, and whether the internet
    reaches it."""
    sub, groups = _sub(found.native_id), groups or set()
    if not subnet_id:
        caveat = f"{found.name} has no address in a virtual network that OmniKrux can read."
        return End(found.name, kind, sub, found.native_id, None, addrs or [], groups,
                   internet=internet, internet_why=why, unsure=[*unsure, caveat])  # fmt: skip
    vnet_id = subnet_id[: subnet_id.lower().index("/subnets/")]
    vnet = await _get(ctx, vnet_id)
    subnet = next((s for s in pick(vnet, "properties.subnets") or []
                   if str(s.get("id")).lower() == subnet_id.lower()), {})  # fmt: skip
    local = pick(vnet, "properties.addressSpace.addressPrefixes") or []
    peers = [(p.get("name") or "peering", pick(p, "properties.remoteAddressSpace.addressPrefixes") or [])
             for p in pick(vnet, "properties.virtualNetworkPeerings") or []
             if pick(p, "properties.peeringState") == "Connected"]  # fmt: skip
    space = local + [c for _, cs in peers for c in cs]
    addrs = addrs or _cidrs(subnet)
    policies = pick(subnet, "properties.privateEndpointNetworkPolicies")
    if private and policies not in ("Enabled", "NetworkSecurityGroupEnabled"):
        nsg = False  # NSGs skip private endpoints unless the subnet turns network policies on
    sub_nsg, nic, table = await asyncio.gather(
        _maybe(ctx, nsg and pick(subnet, "properties.networkSecurityGroup.id") or None),
        _maybe(ctx, nic_nsg),
        _maybe(ctx, pick(subnet, "properties.routeTable.id")),
    )
    ingress = [_layer(x, addrs, groups, space) for x in (sub_nsg, nic) if x]
    egress = [_layer(x, addrs, groups, space) for x in (nic, sub_nsg) if x]
    if kind == "vm" and internet == ALLOW and not ingress:
        internet = DENY
        why = "Azure closes a public address to inbound traffic when no network security group allows it."
    # a route table's own routes win over the system routes of the same length, so they go first
    routes = (_udrs(table) + [Route(c, _last(vnet_id), "local") for c in local]
              + [Route(c, name, "peering") for name, cs in peers for c in cs]
              + [Route("0.0.0.0/0", "the internet (Azure's default route)", "internet")])  # fmt: skip
    return End(found.name, kind, sub, found.native_id, vnet_id.lower(), addrs, groups, egress,
               ingress, routes, internet, why, list(unsure))  # fmt: skip


async def _vm_ends(ctx: Ctx, found: Stored) -> list[End]:
    vm = await _get(ctx, found.native_id)
    ends = []
    for ref in pick(vm, "properties.networkProfile.networkInterfaces") or []:
        nic = await _get(ctx, ref["id"])
        configs = pick(nic, "properties.ipConfigurations") or []
        if not configs:
            continue
        addrs = [f"{ip}/32" for c in configs if (ip := pick(c, "properties.privateIPAddress"))]
        groups = {_asg(a["id"]) for c in configs
                  for a in pick(c, "properties.applicationSecurityGroups") or []}  # fmt: skip
        publics = [c for c in configs if pick(c, "properties.publicIPAddress.id")]
        public = bool(publics)
        ends.append(await _end(
            ctx, found, "vm", pick(configs, "0.properties.subnet.id"), addrs,
            nic_nsg=pick(nic, "properties.networkSecurityGroup.id"), groups=groups,
            internet=ALLOW if public else DENY,
            why="" if public else f"{found.name} has no public address."))  # fmt: skip
        if public and all(pick(c, "properties.privateIPAddressVersion") == "IPv6" for c in publics):
            public_over_ipv6_only(ends[-1])
    if not ends:
        raise Unsupported(f"{found.name} has no network interface OmniKrux can read.")
    return ends


async def _lb_ends(ctx: Ctx, found: Stored, gateway: bool) -> list[End]:
    raw = await _get(ctx, found.native_id)
    fronts = pick(raw, "properties.frontendIPConfigurations") or []
    public = any(pick(f, "properties.publicIPAddress.id") for f in fronts)
    what = "application gateway" if gateway else "load balancer"
    internet, why = (ALLOW, "") if public else (DENY, f"{found.name} is an internal {what}.")
    if gateway:  # a proxy: it sends from its own subnet, which its NSG guards
        subnet = pick(raw, "properties.gatewayIPConfigurations.0.properties.subnet.id")
        return [await _end(ctx, found, "lb", subnet, internet=internet, why=why)]
    inside = [f for f in fronts if pick(f, "properties.subnet.id")]
    return [await _end(ctx, found, "lb", pick(f, "properties.subnet.id"),
                       [f"{ip}/32"] if (ip := pick(f, "properties.privateIPAddress")) else None,
                       internet=internet, why=why, unsure=(LB_CLIENT,), nsg=False)
            for f in inside] or [
        await _end(ctx, found, "lb", None, internet=internet, why=why, unsure=(LB_CLIENT,))
    ]  # fmt: skip


async def _db_ends(ctx: Ctx, found: Stored) -> list[End]:
    rid, low = found.native_id, found.native_id.lower()
    server = (
        rid[: low.index("/databases/")] if found.type.lower().startswith("microsoft.sql/") else rid
    )
    raw = await _get(ctx, server)
    access = pick(raw, "properties.publicNetworkAccess") or pick(
        raw, "properties.network.publicNetworkAccess")  # fmt: skip
    public = access != "Disabled"
    delegated = pick(raw, "properties.network.delegatedSubnetResourceId")
    if delegated:
        return [await _end(ctx, found, "database", delegated,
                           why=f"{found.name} is reached only inside its virtual network.")]  # fmt: skip
    firewall = (f"{found.name} has a public endpoint guarded by its own firewall rules, which "
                "OmniKrux doesn't read.")  # fmt: skip
    # shortcut: the server's own firewall rules (an IP allow list) are not read; read them when
    # users check paths to public databases
    internet, why = (UNSURE, firewall) if public else (
        DENY, f"{found.name} is reached only through private endpoints.")  # fmt: skip
    ends = []
    for c in pick(raw, "properties.privateEndpointConnections") or []:
        pe_id = pick(c, "properties.privateEndpoint.id")
        if (
            not pe_id
            or pick(c, "properties.privateLinkServiceConnectionState.status") != "Approved"
        ):
            continue
        pe = await _get(ctx, pe_id)
        ips = [f"{ip}/32" for d in pick(pe, "properties.customDnsConfigs") or []
               for ip in d.get("ipAddresses") or []]  # fmt: skip
        ends.append(await _end(ctx, found, "database", pick(pe, "properties.subnet.id"),
                               ips or None, internet=internet, why=why, private=True))  # fmt: skip
    if ends:
        return ends
    if not public:
        raise Unsupported(f"{found.name} has public access off and no approved private endpoint, "
                          "so no network path reaches it.")  # fmt: skip
    return [End(found.name, "database", _sub(rid), rid, internet=UNSURE, internet_why=firewall,
                unsure=[firewall])]  # fmt: skip


async def endpoint(ctx: Ctx, found: Stored) -> list[End]:
    low = found.type.lower()
    if low == VM:
        return await _vm_ends(ctx, found)
    if low in ("microsoft.network/loadbalancers", "microsoft.network/applicationgateways"):
        return await _lb_ends(ctx, found, low.endswith("applicationgateways"))
    if azure.KIND.get(low) == "database":
        return await _db_ends(ctx, found)
    raise Unsupported(NO_PATH)


# ---------------------------------------------------------------- what changed


def _bodiless(props: dict | None) -> dict:
    """Without the request and the answer: they are one long text no helper can look into."""
    return {k: v for k, v in (props or {}).items()
            if k.lower() not in ("requestbody", "responsebody")}  # fmt: skip


def _event(e: dict) -> Event:
    op = e.get("operationName") or {}
    words = op.get("localizedValue") or ""
    if not words or "/" in words:
        parts = [p for p in str(op.get("value") or "").split("/") if p.lower() != "action"]
        words = plain_action(".".join(["az", *parts[-2:]]) if len(parts) > 1 else "".join(parts))
    return Event(parse_time(e.get("eventTimestamp")) or datetime.now(UTC), e.get("caller"), words,
                 pick(e, "httpRequest.clientIpAddress"),
                 redact(azure._hide(e | {"properties": _bodiless(e.get("properties"))})),
                 pick(e, "status.value") == "Failed")  # fmt: skip


async def history(ctx: Ctx, found: Stored, cursor: str | None) -> History:
    """The Activity Log, 50 a page. The cursor is "<skip> <url>": Azure's pages are bigger, so a
    page is read again to give its next 50."""
    arm, sub = _arm(ctx), _sub(found.native_id)
    if cursor:
        skip_text, _, url = cursor.partition(" ")
        want = f"/subscriptions/{sub.lower()}/providers/microsoft.insights/eventtypes/management/values"
        if (
            not skip_text.isdigit()
            or not same_origin(url, arm)
            or urlsplit(url).path.lower() != want
        ):
            raise CloudError("This page of the history isn't from Azure. Open the history again.",
                             status=400)  # fmt: skip
        skip = int(skip_text)
    else:
        since = (datetime.now(UTC) - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ")
        query = f"eventTimestamp ge '{since}' and resourceUri eq '{found.native_id}'"
        url = (f"{arm}/subscriptions/{sub}/providers/Microsoft.Insights/eventtypes/management/"
               f"values?api-version=2015-04-01&$filter={quote(query)}")  # fmt: skip
        skip = 0
    page = await _call(ctx, url, "read the Activity Log", sub,
                       "Microsoft.Insights/eventtypes/values/read", "Microsoft.Insights")  # fmt: skip
    events = sorted(map(_event, page.get("value") or []), key=lambda e: e.at, reverse=True)
    nxt = page.get("nextLink")
    if len(events) > skip + PAGE:
        cursor = f"{skip + PAGE} {url}"
    else:
        cursor = f"0 {nxt}" if isinstance(nxt, str) and same_origin(nxt, arm) else None
    return History(events[skip : skip + PAGE], cursor, WINDOW)


async def writes(
    ctx: Ctx, subscriptions: list[str], since: datetime, until: datetime
) -> tuple[list[tuple[datetime, list[str]]], bool]:
    """The drift watcher's read (L26): the successful administrative writes in the subscriptions,
    as (when, [resource id]), and whether a subscription had more than WRITE_PAGES pages."""
    arm, found, cut = _arm(ctx), [], False
    query = (f"eventTimestamp ge '{since:%Y-%m-%dT%H:%M:%SZ}' and "
             f"eventTimestamp le '{until:%Y-%m-%dT%H:%M:%SZ}'")  # fmt: skip
    for sub in subscriptions:
        url = (f"{arm}/subscriptions/{quote(sub, safe='')}/providers/Microsoft.Insights/eventtypes/"
               f"management/values?api-version=2015-04-01&$filter={quote(query)}")  # fmt: skip
        for _ in range(WRITE_PAGES):
            page = await _call(ctx, url, "read the Activity Log", sub,
                               "Microsoft.Insights/eventtypes/values/read", "Microsoft.Insights")  # fmt: skip
            for e in page.get("value") or []:
                at = parse_time(e.get("eventTimestamp"))
                operation = str(pick(e, "operationName.value") or "").lower()
                # a refresh lists keys and credentials (listKeys/action): a read, not a change
                if (at and e.get("resourceId") and pick(e, "category.value") == "Administrative"
                        and pick(e, "status.value") != "Failed" and not operation.endswith("/read")
                        and not (operation.endswith("/action") and "/list" in operation)):  # fmt: skip
                    found.append((at, [e["resourceId"]]))
            nxt = page.get("nextLink")
            if not (isinstance(nxt, str) and same_origin(nxt, arm)):  # never off-origin
                break
            url = nxt
        else:
            cut = True
    return found, cut


_GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _audit(e: dict) -> dict | None:
    at = parse_time(e.get("eventTimestamp"))
    operation = str(pick(e, "operationName.value") or "")
    status = pick(e, "status.value")
    low = operation.lower()
    # Started and Accepted come before the end of the same call: one event, not three
    if (not at or not operation or pick(e, "category.value") != "Administrative"
            or status not in ("Succeeded", "Failed") or low.endswith("/read")
            or (low.endswith("/action") and "/list" in low)):  # fmt: skip
        return None
    caller = e.get("caller")
    kind = "user" if caller and "@" in caller else "service" if caller and _GUID.fullmatch(caller) else "unknown"  # fmt: skip
    return audit_row(e.get("eventDataId") or e.get("id"), at, caller, kind, operation,
                     e.get("resourceId"), pick(e, "httpRequest.clientIpAddress"),
                     status == "Failed", e.get("resourceLocation"), pick(e, "resourceProviderName.value"),
                     _bodiless(e.get("properties")))  # fmt: skip


async def audit(
    ctx: Ctx, subscriptions: list[str], since: datetime, until: datetime, cap: int
) -> tuple[list[dict], bool]:
    """Security's read: the administrative Activity Log entries of each subscription (role
    assignments, firewall and storage changes, diagnostic settings), newest first, and whether
    more were left than `cap`. Entra sign-ins are not in this log and need a paid licence."""
    arm, found, seen = _arm(ctx), [], set()
    query = (f"eventTimestamp ge '{since:%Y-%m-%dT%H:%M:%SZ}' and "
             f"eventTimestamp le '{until:%Y-%m-%dT%H:%M:%SZ}'")  # fmt: skip
    for sub in subscriptions:
        url = (f"{arm}/subscriptions/{quote(sub, safe='')}/providers/Microsoft.Insights/eventtypes/"
               f"management/values?api-version=2015-04-01&$filter={quote(query)}")  # fmt: skip
        for _ in range(AUDIT_MAX_PAGES):
            page = await _call(ctx, url, "read the Activity Log", sub,
                               "Microsoft.Insights/eventtypes/values/read", "Microsoft.Insights")  # fmt: skip
            for e in page.get("value") or []:
                row = _audit(e)
                if row and row["id"] not in seen:
                    seen.add(row["id"])
                    found.append(row)
            nxt = page.get("nextLink")
            more = isinstance(nxt, str) and same_origin(nxt, arm)  # never off-origin
            if len(found) >= cap:
                return found[:cap], len(found) > cap or more
            if not more:
                break
            url = nxt
        else:  # too many pages that held nothing to keep: the rest was not read
            return found, True
    return found, False


# ---------------------------------------------------------------- health

_AVAILABLE = {"Available": "ok", "Unavailable": "bad", "Degraded": "bad"}


async def health(ctx: Ctx, found: Stored) -> Health:
    low, rid = found.type.lower(), found.native_id
    if azure.KIND.get(low) not in ("vm", "database", "lb", "bucket", "kubernetes"):
        raise Unsupported("Azure has no health checks for this kind of resource.")
    arm, sub = _arm(ctx), _sub(rid)
    reads = [_call(ctx, f"{arm}{rid}/providers/Microsoft.ResourceHealth/availabilityStatuses/"
                        "current?api-version=2022-10-01", "read its health", sub,
                   "Microsoft.ResourceHealth/availabilityStatuses/read",
                   "Microsoft.ResourceHealth")]  # fmt: skip
    if low == VM:
        reads.append(_call(ctx, f"{arm}{rid}/instanceView?api-version={azure.API[VM]}",
                           f"read {found.name}", sub,
                           "Microsoft.Compute/virtualMachines/instanceView/read"))  # fmt: skip
    got = await asyncio.gather(*reads)
    status = pick(got[0], "properties.availabilityState") or "Unknown"
    checks = [Check("Resource health", _AVAILABLE.get(status, "unknown"),
                    pick(got[0], "properties.summary") or status)]  # fmt: skip
    state = status.lower()
    if low == VM:
        view = got[1]
        codes = [str(s.get("code")) for s in view.get("statuses") or []]
        power = next((c.split("/", 1)[1] for c in codes if c.startswith("PowerState/")), None)
        state = power or state
        agent = pick(view, "vmAgent.statuses.0.displayStatus")
        idle = "Not reported while it's stopped" if power in ("stopped", "deallocated") else None
        checks.append(Check("VM agent", "ok" if agent == "Ready" else "bad" if agent else "unknown",
                            agent or idle or "Not reported"))  # fmt: skip
        for s in view.get("statuses") or []:
            if str(s.get("code")).startswith("ProvisioningState/failed"):
                checks.append(Check("Provisioning", "bad", s.get("displayStatus") or "Failed"))
    return Health(state, checks)


# ---------------------------------------------------------------- access


def _hits(action: str, type_: str) -> bool:
    """Does a role action ("*/read", "Microsoft.Compute/*", ".../virtualMachines/start/action")
    reach a resource of this type?"""
    a = action.lower()
    return a.startswith(f"{type_}/") or any(
        fnmatchcase(f"{type_}/{op}", a) for op in ("read", "write", "delete", "x/action")
    )


def _role(role: dict, type_: str) -> tuple[set[str], str | None]:
    verbs, unsure = set(), None
    for perm in pick(role, "properties.permissions") or []:
        given = (perm.get("actions") or []) + (perm.get("dataActions") or [])
        verbs |= {verb_of(x) for x in given if _hits(x, type_)}
        taken = [x for x in (perm.get("notActions") or []) + (perm.get("notDataActions") or [])
                 if _hits(x, type_)]  # fmt: skip
        if taken and not unsure:
            unsure = f"the role takes some actions back ({', '.join(taken[:3])})"
    return verbs, unsure


def _who(kind: str | None, pid: str | None) -> str:
    if pid == EVERYONE:
        return "Everyone"
    return f"{_WHO.get(kind or '', kind or 'Someone')} {pid or ''}".strip()


def _scope(scope: str | None, rid: str) -> str:
    s = (scope or "").rstrip("/")
    parts = s.split("/")
    if not s:
        return "the root of the tenant"
    if s.lower() == rid.lower():
        return "this resource"
    if "/managementgroups/" in s.lower():
        return f"management group {parts[-1]}"
    if len(parts) == 3:
        return f"subscription {parts[2]}"
    if len(parts) == 5 and parts[3].lower() == "resourcegroups":
        return f"resource group {parts[4]}"
    return parts[-1]


async def access(ctx: Ctx, found: Stored) -> Access:
    rid, type_ = found.native_id, found.type.lower()
    arm, sub = _arm(ctx), _sub(rid)
    at = f"?api-version={AUTH_API}&$filter=atScope()"  # this resource and every scope above it
    assigned, denied = await asyncio.gather(
        _pages(ctx, f"{arm}{rid}/providers/Microsoft.Authorization/roleAssignments{at}",
               "read role assignments", sub, "Microsoft.Authorization/roleAssignments/read"),
        _pages(ctx, f"{arm}{rid}/providers/Microsoft.Authorization/denyAssignments{at}",
               "read deny assignments", sub, "Microsoft.Authorization/denyAssignments/read"),
    )  # fmt: skip
    role_ids = sorted({r for a in assigned if (r := pick(a, "properties.roleDefinitionId"))})
    roles = dict(zip(role_ids, await asyncio.gather(*(
        _call(ctx, f"{arm}{r}?api-version={AUTH_API}", "read a role", sub,
              "Microsoft.Authorization/roleDefinitions/read") for r in role_ids)), strict=True))  # fmt: skip
    grants = []
    for a in assigned:
        p = a.get("properties") or {}
        role = roles.get(p.get("roleDefinitionId")) or {}
        verbs, unsure = _role(role, type_)
        if not verbs:
            continue
        if p.get("condition"):
            unsure = "a condition limits this assignment, which OmniKrux doesn't evaluate"
        name = pick(role, "properties.roleName") or _last(p.get("roleDefinitionId") or "")
        grants.append(Grant(_who(p.get("principalType"), p.get("principalId")), can_text(verbs),
                            f"role {name} at {_scope(p.get('scope'), rid)}", a.get("id"), unsure))  # fmt: skip
    for d in denied:
        p = d.get("properties") or {}
        verbs = {verb_of(x) for perm in p.get("permissions") or []
                 for x in (perm.get("actions") or []) + (perm.get("dataActions") or [])
                 if _hits(x, type_)}  # fmt: skip
        if not verbs:
            continue
        why = "some people or apps are excluded from it" if p.get("excludePrincipals") else None
        name = p.get("denyAssignmentName") or _last(d.get("id") or "")
        via = f"deny assignment {name} at {_scope(p.get('scope'), rid)}"
        for who in p.get("principals") or [{}]:
            grants.append(Grant(_who(who.get("type"), who.get("id")), can_text(verbs), via,
                                d.get("id"), why, deny=True))  # fmt: skip
    return Access(grants, [NAMES])


# ---------------------------------------------------------------- canvas


async def canvas(ctx: Ctx, network: Stored) -> Canvas:
    if network.type.lower() != VNET:
        raise Unsupported("The canvas draws a virtual network.")
    vid, sub, arm = network.native_id, _sub(network.native_id), _arm(ctx)
    listed = f"{arm}/subscriptions/{sub}/providers/Microsoft.Network"
    vnet, nics, lbs = await asyncio.gather(
        _get(ctx, vid),
        _pages(ctx, f"{listed}/networkInterfaces?api-version={NET_API}", "list network interfaces",
               sub, "Microsoft.Network/networkInterfaces/read"),
        _pages(ctx, f"{listed}/loadBalancers?api-version={NET_API}", "list load balancers", sub,
               "Microsoft.Network/loadBalancers/read"),
    )  # fmt: skip
    blocks = {vid: Block(vid, network.name, "network")}
    lines: list[Line] = []
    subnets = {str(s.get("id")).lower(): s for s in pick(vnet, "properties.subnets") or []}
    table_ids = sorted({t for s in subnets.values() if (t := pick(s, "properties.routeTable.id"))})
    tables = dict(zip(table_ids, await asyncio.gather(*(_get(ctx, t) for t in table_ids)),
                      strict=True))  # fmt: skip
    for s in subnets.values():
        blocks[s["id"]] = Block(s["id"], s.get("name") or _last(s["id"]), "subnet", vid)
        for route in _udrs(tables.get(pick(s, "properties.routeTable.id") or "")):
            if route.kind in ("local", "blackhole", "peering"):
                continue
            gid = f"{vid}/nexthop/{route.target}"
            name = {"appliance": f"Appliance {route.target}", "internet": "Internet"}.get(
                route.kind, f"Next hop {route.target}")  # fmt: skip
            blocks.setdefault(gid, Block(gid, name, "gateway", vid))
            lines.append(Line(s["id"], gid, "route", route.cidr))
        for c in pick(s, "properties.ipConfigurations") or []:
            if "/applicationgateways/" in str(c.get("id")).lower():
                gw = "/".join(c["id"].split("/")[:9])
                blocks.setdefault(gw, Block(gw, _last(gw), "lb", s["id"]))
    for p in pick(vnet, "properties.virtualNetworkPeerings") or []:
        remote = pick(p, "properties.remoteVirtualNetwork.id")
        if remote:
            blocks.setdefault(remote, Block(remote, _last(remote), "peer", vid))
            lines.append(Line(vid, remote, "peering", pick(p, "properties.peeringState") or ""))
    by_config: dict[str, str] = {}  # NIC IP configuration id -> its VM
    members: dict[str, set[str]] = {}  # application security group -> its VMs
    nsg_ids = {t for s in subnets.values() if (t := pick(s, "properties.networkSecurityGroup.id"))}
    for nic in nics:
        configs = pick(nic, "properties.ipConfigurations") or []
        subnet = subnets.get(str(pick(configs, "0.properties.subnet.id")).lower())
        vm = pick(nic, "properties.virtualMachine.id")
        if not subnet or not vm:
            continue
        blocks.setdefault(vm, Block(vm, _last(vm), "vm", subnet["id"]))
        if pick(nic, "properties.networkSecurityGroup.id"):
            nsg_ids.add(nic["properties"]["networkSecurityGroup"]["id"])
        for c in configs:
            by_config[str(c.get("id")).lower()] = vm
            for a in pick(c, "properties.applicationSecurityGroups") or []:
                members.setdefault(_asg(a["id"]), set()).add(vm)
    for lb in lbs:
        fronts = [str(pick(f, "properties.subnet.id")).lower()
                  for f in pick(lb, "properties.frontendIPConfigurations") or []]  # fmt: skip
        targets = sorted({by_config[k] for pool in pick(lb, "properties.backendAddressPools") or []
                          for c in pick(pool, "properties.backendIPConfigurations") or []
                          if (k := str(c.get("id")).lower()) in by_config})  # fmt: skip
        if not targets and not any(f in subnets for f in fronts):
            continue
        parent = next((subnets[f]["id"] for f in fronts if f in subnets), vid)
        blocks.setdefault(
            lb["id"], Block(lb["id"], lb.get("name") or _last(lb["id"]), "lb", parent)
        )
        port = str(pick(lb, "properties.loadBalancingRules.0.properties.backendPort") or "")
        lines += [Line(lb["id"], vm, "target", port) for vm in targets]
    for nsg in await asyncio.gather(*(_get(ctx, n) for n in sorted(nsg_ids))):
        for r in pick(nsg, "properties.securityRules") or []:
            p = r.get("properties") or {}
            if p.get("direction") != "Inbound" or p.get("access") != "Allow":
                continue
            ports = ",".join(x for x in p.get("destinationPortRanges") or
                             [p.get("destinationPortRange") or "*"]).replace("*", "all")  # fmt: skip
            label = f"{_proto(p.get('protocol')).upper()} {ports}"
            for src in _asgs(p, "source"):
                for dst in _asgs(p, "destination"):
                    lines += [Line(a, b, "rule", label) for a in sorted(members.get(src, ()))
                              for b in sorted(members.get(dst, ())) if a != b]  # fmt: skip
    # shortcut: application gateway backends, private endpoints and databases in delegated
    # subnets are not drawn; add them when users ask for them on the canvas
    note = "Application gateway backends, private endpoints and delegated subnets aren't drawn."
    return Canvas(list(blocks.values()), lines, [note])
