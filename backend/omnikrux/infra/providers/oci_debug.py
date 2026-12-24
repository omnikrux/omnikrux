"""Oracle Cloud debug reads (L2). Path check: security lists, NSGs and route tables. What changed:
the Audit service. Health: lifecycle states and load balancer health. Access: IAM policy
statements. All free describe, list and audit reads; no paid or analysis service is called."""

import asyncio
import ipaddress
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from omnikrux.cloud.http import CloudError
from omnikrux.infra.net import ALLOW, DENY, UNSURE, End, Layer, Route, Rule, public_ipv6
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
    backoff,
    can_text,
    parse_time,
    pick,
    plain_action,
    redact,
)
from omnikrux.infra.providers.oci import _CLOUD, _DENIED, _send
from omnikrux.infra.providers.oci import _hide as oci_hide

WINDOW = "90 days"
# Audit keeps 365 days by default; reading 90 keeps the walk through a busy compartment bounded.
DAYS = 90
AUDIT_PAGES = 10  # shortcut: reads at most 10 Audit pages per call, then hands back a cursor; raise if users ask for long gaps
WANT = 50
NO_PATH = "A path check covers compute instances, databases and load balancers."
NET, COMPUTE, LBS = "virtual-network-family", "instance-family", "load-balancers"
_TENANCY = "ocid1.tenancy."


def _grant(family: str, comp: str, verb: str = "read") -> str:
    where = "tenancy" if comp.startswith(_TENANCY) else f"compartment {comp}"
    return f"Grant '{verb} {family}' in {where}."


def _refused(exc: CloudError, grant: str) -> CloudError:
    if exc.status in _DENIED:  # OCI answers 404 NotAuthorizedOrNotFound when a policy is missing
        return CloudError(grant, status=403, code="no_permission")
    return exc


async def _get(ctx: Ctx, url: str, grant: str) -> dict:
    try:
        return await _send(ctx, "GET", url, "read the debug details")
    except CloudError as exc:
        raise _refused(exc, grant) from None


async def _page(ctx: Ctx, url: str, grant: str) -> tuple[list[dict], str | None]:
    """One page of an OCI list (a JSON array) and the opc-next-page token."""

    async def go():
        headers = await ctx.sign("GET", url, b"")
        return await ctx.http.array_page(
            "GET", url, cloud=_CLOUD, action="list the debug details", headers=headers
        )

    try:
        return await backoff(ctx, go)
    except CloudError as exc:
        raise _refused(exc, grant) from None


def _next(base: str, token: str) -> str:
    return f"{base}{'&' if '?' in base else '?'}page={quote(token, safe='')}"


async def _all(ctx: Ctx, url: str, grant: str) -> list[dict]:
    rows, seen, base = [], set(), url
    while True:
        got, token = await _page(ctx, url, grant)
        rows += got
        if not token or token in seen:
            return rows
        seen.add(token)
        url = _next(base, token)


async def _region(ctx: Ctx, found: Stored) -> tuple[str, dict]:
    creds = await ctx.creds()
    return found.region or creds["regions"][0], creds


# ---------------------------------------------------------------- network model

_PROTO = {"all": "all", "6": "tcp", "17": "udp", "1": "icmp", "58": "icmp"}
_ENTITY = {"internetgateway": "internet", "natgateway": "nat", "servicegateway": "other",
           "drg": "gateway", "localpeeringgateway": "peering", "privateip": "appliance"}  # fmt: skip
_GATEWAY = {"internetgateway": "Internet gateway", "natgateway": "NAT gateway",
            "servicegateway": "Service gateway", "drg": "DRG",
            "localpeeringgateway": "Local peering gateway", "privateip": "Private IP"}  # fmt: skip


def _rule(r: dict, name: str, out: bool) -> Rule:
    opts = r.get("tcpOptions") or r.get("udpOptions") or {}
    span = opts.get("destinationPortRange")
    peer = r.get("destination" if out else "source") or "?an address OmniKrux can't read"
    kind = r.get("destinationType" if out else "sourceType") or "CIDR_BLOCK"
    if kind == "NETWORK_SECURITY_GROUP":
        peer = f"nsg:{peer}"
    elif kind == "SERVICE_CIDR_BLOCK":
        peer = f"?the service {peer}"
    if opts.get("sourcePortRange"):
        # The neutral model has no source ports; a limit on them makes the rule unsure, not allowed.
        peer = f"?{peer.lstrip('?')} with a source port limit"
    ports = (span["min"], span["max"]) if span else None
    return Rule(name, ALLOW, _PROTO.get(str(r.get("protocol")).lower(), str(r.get("protocol"))),
                ports, [peer], stateless=bool(r.get("isStateless")))  # fmt: skip


def _layer(lists: list[dict], nsgs: list[tuple[dict, list[dict]]]) -> Layer:
    # OCI checks a VNIC's security lists and NSGs as a union: traffic passes when any rule in any
    # of them allows it. So they are one any-allow layer, not two layers that must both pass.
    ingress, egress, names = [], [], []
    for sl in lists:
        name = f"security list {sl.get('displayName') or sl['id']}"
        names.append(name)
        ingress += [_rule(r, name, False) for r in sl.get("ingressSecurityRules") or []]
        egress += [_rule(r, name, True) for r in sl.get("egressSecurityRules") or []]
    for nsg, rules in nsgs:
        name = f"NSG {nsg.get('displayName') or nsg['id']}"
        names.append(name)
        for r in rules:
            out = r.get("direction") == "EGRESS"
            (egress if out else ingress).append(_rule(r, name, out))
    first = nsgs[0][0]["id"] if nsgs else lists[0]["id"] if lists else None
    # Stateful rules first: when one of them matches, replies need no rule of their own.
    return Layer(", ".join(names) or "no security list or NSG", first, False,
                 sorted(ingress, key=lambda r: r.stateless),
                 sorted(egress, key=lambda r: r.stateless))  # fmt: skip


def _entity(ocid: str) -> str:
    return ocid.split(".")[1] if ocid.count(".") >= 2 else ""


def _routes(vcn: dict, table: dict) -> list[Route]:
    # OCI route tables hold no route for the VCN itself; traffic inside it is always local.
    out = [Route(c, vcn.get("displayName") or vcn.get("id") or "the VCN", "local")
           for c in vcn.get("cidrBlocks") or [vcn.get("cidrBlock")] if c]  # fmt: skip
    for r in table.get("routeRules") or []:
        cidr = r.get("destination") or r.get("cidrBlock")
        if not cidr or r.get("destinationType", "CIDR_BLOCK") != "CIDR_BLOCK":
            continue  # service gateway rules name an Oracle service, not an address range
        target = r.get("networkEntityId") or "unknown"
        out.append(Route(cidr, target, _ENTITY.get(_entity(target), "other")))
    return out


class _Vcn:
    """The network reads behind an End, each read once."""

    def __init__(self, ctx: Ctx, region: str, comp: str, tenancy: str):
        self.ctx, self.comp, self.tenancy = ctx, comp, tenancy
        self.base = ctx.endpoints.url("oci_iaas", region)
        self.memo: dict[str, dict] = {}

    async def get(self, path: str, family: str = NET) -> dict:
        if path not in self.memo:
            self.memo[path] = await _get(ctx=self.ctx, url=self.base + path,
                                         grant=_grant(family, self.comp))  # fmt: skip
        return self.memo[path]

    async def _nsg(self, nid: str) -> tuple[dict, list[dict]]:
        path = f"/20160918/networkSecurityGroups/{nid}"
        return await asyncio.gather(
            self.get(path),
            _all(self.ctx, f"{self.base}{path}/securityRules", _grant(NET, self.comp)),
        )

    async def end(self, name: str, kind: str, native_id: str, subnet_id: str, addrs: list[str] | None,
                  nsg_ids: list[str], public: bool | None, why: str) -> End:  # fmt: skip
        subnet = await self.get(f"/20160918/subnets/{subnet_id}")
        vcn, table, lists, nsgs = await asyncio.gather(
            self.get(f"/20160918/vcns/{subnet['vcnId']}"),
            self.get(f"/20160918/routeTables/{subnet['routeTableId']}"),
            asyncio.gather(*(self.get(f"/20160918/securityLists/{i}")
                             for i in subnet.get("securityListIds") or [])),
            asyncio.gather(*(self._nsg(i) for i in nsg_ids)),
        )  # fmt: skip
        layer = _layer(list(lists), list(nsgs))
        routes = _routes(vcn, table)
        to_igw = any(r.kind == "internet" and ipaddress.ip_network(r.cidr, strict=False).prefixlen == 0
                     for r in routes)  # fmt: skip
        if public is None and subnet.get("prohibitPublicIpOnVnic"):
            public, why = False, f"{name} is in a private subnet."
        if public is None:
            internet = UNSURE
        elif not public:
            internet = DENY
        elif not to_igw:
            internet, why = DENY, f"The subnet of {name} has no route to an internet gateway."
        else:
            internet, why = ALLOW, ""
        return End(name, kind, self.tenancy, native_id, subnet["vcnId"],
                   addrs or [subnet.get("cidrBlock") or "0.0.0.0/0"], {f"nsg:{i}" for i in nsg_ids},
                   [layer], [layer], routes, internet, why)  # fmt: skip


async def endpoint(ctx: Ctx, found: Stored) -> list[End]:
    region, creds = await _region(ctx, found)
    v = _Vcn(ctx, region, found.scope, creds["tenancy"])
    rid, t, name = found.native_id, found.type, found.name
    if t == "Instance":
        atts = await _all(ctx, f"{v.base}/20160918/vnicAttachments?compartmentId={found.scope}"
                               f"&instanceId={rid}", _grant(COMPUTE, found.scope))  # fmt: skip
        vnics = await asyncio.gather(*(v.get(f"/20160918/vnics/{a['vnicId']}") for a in atts
                                       if a.get("lifecycleState") == "ATTACHED"))  # fmt: skip
        if not vnics:
            raise Unsupported("This instance has no attached network card (VNIC).")
        why, ends = f"{name} has no public address.", []
        ids = [a["vnicId"] for a in atts if a.get("lifecycleState") == "ATTACHED"]
        for vnic, n in zip(ids, vnics, strict=True):
            addrs = [f"{n['privateIp']}/32"] if n.get("privateIp") else []
            end = await v.end(name, "vm", rid, n["subnetId"], addrs, n.get("nsgIds") or [],
                              bool(n.get("publicIp")), why)  # fmt: skip
            subnet = await v.get(f"/20160918/subnets/{n['subnetId']}")
            v6 = subnet.get("ipv6CidrBlocks") or subnet.get("ipv6CidrBlock")
            if v6 and not n.get("publicIp"):
                rows = await _all(ctx, f"{v.base}/20160918/ipv6?vnicId={vnic}",
                                  _grant(NET, v.comp))  # fmt: skip
                public_ipv6(end, [r.get("ipAddress") for r in rows])
            ends.append(end)
        return ends
    if t == "LoadBalancer":
        b = await v.get(f"/20170115/loadBalancers/{rid}", LBS)
        why = f"{name} is a private load balancer."
        return [await v.end(name, "lb", rid, s, None, b.get("networkSecurityGroupIds") or [],
                            not b.get("isPrivate"), why) for s in b.get("subnetIds") or []]  # fmt: skip
    db = ctx.endpoints.url("oci_database", region)
    if t == "DbSystem":
        d = await _get(
            ctx, f"{db}/20160918/dbSystems/{rid}", _grant("database-family", found.scope)
        )
        why = f"OmniKrux doesn't read the public addresses of {name}'s nodes."
        return [await v.end(name, "database", rid, d["subnetId"], None, d.get("nsgIds") or [],
                            None, why)]  # fmt: skip
    if t == "AutonomousDatabase":
        d = await _get(ctx, f"{db}/20160918/autonomousDatabases/{rid}",
                       _grant("autonomous-database-family", found.scope))  # fmt: skip
        if not d.get("subnetId"):
            raise Unsupported("This Autonomous Database has a public endpoint; its access control "
                              "list decides who reaches it, and the path check doesn't read it.")  # fmt: skip
        ip = d.get("privateEndpointIp")
        return [await v.end(name, "database", rid, d["subnetId"], [f"{ip}/32"] if ip else None,
                            d.get("nsgIds") or [], False, f"{name} has only a private endpoint.")]  # fmt: skip
    if t == "MysqlDbSystem":
        d = await _get(ctx, f"{ctx.endpoints.url('oci_mysql', region)}/20190415/dbSystems/{rid}",
                       _grant("mysql-family", found.scope))  # fmt: skip
        ip = d.get("ipAddress")
        return [await v.end(name, "database", rid, d["subnetId"], [f"{ip}/32"] if ip else None,
                            d.get("nsgIds") or [], False, "MySQL DB systems have only private addresses.")]  # fmt: skip
    raise Unsupported(NO_PATH)


# ---------------------------------------------------------------- what changed


def _event(e: dict) -> Event:
    raw = redact(oci_hide(e))
    for side in ("request", "response"):  # headers carry the signed Authorization header
        (pick(raw, f"data.{side}") or {}).pop("headers", None)
    status = str(pick(e, "data.response.status") or "")
    return Event(parse_time(e.get("eventTime")) or datetime.now(UTC),
                 pick(e, "data.identity.principalName"),
                 plain_action(pick(e, "data.eventName") or e.get("eventType") or ""),
                 pick(e, "data.identity.ipAddress"), raw,
                 status.isdigit() and int(status) >= 400)  # fmt: skip


async def history(ctx: Ctx, found: Stored, cursor: str | None) -> History:
    region, _ = await _region(ctx, found)
    end, token = datetime.now(UTC), None
    if (
        cursor
    ):  # "<end of the window, unix seconds>:<opc-next-page>", so later pages ask the same window
        stamp, _, token = cursor.partition(":")
        if not stamp.isdigit() or not token:
            raise CloudError(
                "This history link is out of date. Open the history again.", status=400
            )
        end = datetime.fromtimestamp(int(stamp), UTC)
    span = (f"&startTime={end - timedelta(days=DAYS):%Y-%m-%dT%H:%M:%SZ}"
            f"&endTime={end:%Y-%m-%dT%H:%M:%SZ}")  # fmt: skip
    base = (f"{ctx.endpoints.url('oci_audit', region)}/20190901/auditEvents"
            f"?compartmentId={found.scope}{span}")  # fmt: skip
    grant = _grant("audit-events", found.scope)
    events: list[Event] = []
    # Audit filters by compartment only, so the events of this resource are picked out here.
    for _ in range(AUDIT_PAGES):
        rows, token = await _page(ctx, _next(base, token) if token else base, grant)
        events += [_event(e) for e in rows if pick(e, "data.resourceId") == found.native_id]
        if not token or len(events) >= WANT:
            break
    nxt = f"{int(end.timestamp())}:{token}" if token else None
    # shortcut: newest first within the pages read; Audit pages run in its own order, so a later
    # page can hold newer events; walk time windows backwards if users find that confusing
    return History(sorted(events, key=lambda e: e.at, reverse=True), nxt, WINDOW)


async def writes(
    ctx: Ctx, places: list[tuple[str, str]], since: datetime, until: datetime
) -> tuple[list[tuple[datetime, list[str]]], bool]:
    """The drift watcher's read (L29c): the successful write events of each (region, compartment)
    from Audit, as (when, [resourceId]), and whether a place had more than AUDIT_PAGES pages."""
    found, cut = [], False
    for region, comp in places:
        base = (f"{ctx.endpoints.url('oci_audit', region)}/20190901/auditEvents?compartmentId={comp}"
                f"&startTime={since:%Y-%m-%dT%H:%M:%SZ}&endTime={until:%Y-%m-%dT%H:%M:%SZ}")  # fmt: skip
        url, grant = base, _grant("audit-events", comp)
        for _ in range(AUDIT_PAGES):
            rows, token = await _page(ctx, url, grant)
            for e in rows:
                at, rid = parse_time(e.get("eventTime")), pick(e, "data.resourceId")
                status = str(pick(e, "data.response.status") or "")
                action = str(pick(e, "data.request.action") or "").upper()
                if at and rid and action not in ("GET", "HEAD") and not (status.isdigit() and int(status) >= 400):  # fmt: skip
                    # a bucket's state id is n/<namespace>/b/<name>, so its name is sent as well
                    name = pick(e, "data.resourceName") if rid.startswith("ocid1.bucket") else None
                    found.append((at, [rid, name] if name else [rid]))
            if not token:
                break
            url = _next(base, token)
        else:
            cut = True
    return found, cut


def _audit(e: dict, region: str) -> dict | None:
    at, action = parse_time(e.get("eventTime")), str(pick(e, "data.eventName") or "")
    verb = str(pick(e, "data.request.action") or "").upper()
    if not at or not action or verb in ("GET", "HEAD"):
        return None
    pid = str(pick(e, "data.identity.principalId") or "")
    kind = "user" if pid.startswith("ocid1.user.") else "service" if pid.startswith("ocid1.") else "unknown"  # fmt: skip
    status = str(pick(e, "data.response.status") or "")
    request = {"parameters": pick(e, "data.request.parameters"),
               "details": pick(e, "data.additionalDetails")}  # fmt: skip
    return audit_row(e.get("eventID"), at, pick(e, "data.identity.principalName") or pid or None,
                     kind, action, pick(e, "data.resourceName") or pick(e, "data.resourceId"),
                     pick(e, "data.identity.ipAddress"), status.isdigit() and int(status) >= 400,
                     region, e.get("source"), request)  # fmt: skip


async def audit(
    ctx: Ctx, places: list[tuple[str, str]], since: datetime, until: datetime, cap: int
) -> tuple[list[dict], bool]:
    """Security's read: the write events of each (region, compartment) from Audit, newest first,
    and whether more were left than `cap`. The tenancy compartment holds IAM changes."""
    found, seen = [], set()
    for region, comp in places:
        base = (f"{ctx.endpoints.url('oci_audit', region)}/20190901/auditEvents?compartmentId={comp}"
                f"&startTime={since:%Y-%m-%dT%H:%M:%SZ}&endTime={until:%Y-%m-%dT%H:%M:%SZ}")  # fmt: skip
        url, grant = base, _grant("audit-events", comp)
        for _ in range(AUDIT_MAX_PAGES):
            rows, token = await _page(ctx, url, grant)
            for e in rows:
                row = _audit(e, region)
                if row and row["id"] not in seen:
                    seen.add(row["id"])
                    found.append(row)
            if len(found) >= cap:
                return found[:cap], len(found) > cap or bool(token)
            if not token:
                break
            url = _next(base, token)
        else:  # too many pages that held nothing to keep: the rest was not read
            return found, True
    return found, False


# ---------------------------------------------------------------- health

_OK = {"RUNNING", "AVAILABLE", "ACTIVE", "OK"}
_BAD = {"FAILED", "TERMINATED", "DELETED", "INACCESSIBLE", "UNAVAILABLE", "CRITICAL", "WARNING",
        "NEEDS_ATTENTION"}  # fmt: skip
_IDLE = {"STOPPED", "INACTIVE", "UNKNOWN"}


def _tone(state: str | None) -> str:
    s = (state or "UNKNOWN").upper()
    return "ok" if s in _OK else "bad" if s in _BAD else "unknown" if s in _IDLE else "wait"


def _words(state: str | None) -> str:
    return (state or "unknown").replace("_", " ").capitalize()


async def health(ctx: Ctx, found: Stored) -> Health:
    region, _ = await _region(ctx, found)
    rid, t = found.native_id, found.type
    if t == "Instance":
        i = await _get(ctx, f"{ctx.endpoints.url('oci_iaas', region)}/20160918/instances/{rid}",
                       _grant(COMPUTE, found.scope))  # fmt: skip
        s = i.get("lifecycleState")
        return Health((s or "").lower() or None, [Check("Instance state", _tone(s), _words(s))])
    dbs = {"DbSystem": ("oci_database", "/20160918/dbSystems/", "database-family"),
           "AutonomousDatabase": ("oci_database", "/20160918/autonomousDatabases/",
                                  "autonomous-database-family"),
           "MysqlDbSystem": ("oci_mysql", "/20190415/dbSystems/", "mysql-family")}  # fmt: skip
    if t in dbs:
        where, path, family = dbs[t]
        d = await _get(ctx, f"{ctx.endpoints.url(where, region)}{path}{rid}",
                       _grant(family, found.scope))  # fmt: skip
        s, more = d.get("lifecycleState"), d.get("lifecycleDetails")
        words = f"{_words(s)}: {more}" if more else _words(s)
        return Health((s or "").lower() or None, [Check("Database state", _tone(s), words)])
    if t == "LoadBalancer":
        base = f"{ctx.endpoints.url('oci_iaas', region)}/20170115/loadBalancers/{rid}"
        grant = _grant(LBS, found.scope)
        b, overall = await asyncio.gather(
            _get(ctx, base, grant), _get(ctx, f"{base}/health", grant)
        )
        s = overall.get("status")
        checks = [Check("Load balancer health", _tone(s), _words(s))]
        for name in b.get("backendSets") or {}:
            h = await _get(ctx, f"{base}/backendSets/{quote(name, safe='')}/health", grant)
            total = h.get("totalBackendCount") or 0
            bad = len(h.get("criticalStateBackendNames") or []) + len(
                h.get("warningStateBackendNames") or [])  # fmt: skip
            unknown = len(h.get("unknownStateBackendNames") or [])
            words = f"{total - bad - unknown} healthy, {bad} unhealthy" + (
                f", {unknown} unknown" if unknown else "")  # fmt: skip
            checks.append(Check(f"Backends in {name}", _tone(h.get("status")),
                                words if total else "No backends"))  # fmt: skip
        return Health((b.get("lifecycleState") or "").lower() or None, checks)
    raise Unsupported("Oracle Cloud has no health checks for this kind of resource.")


# ---------------------------------------------------------------- access

# Resource type in a policy statement -> the OCI types it covers (families and single types).
_FAMILY = {
    "Instance": {"instance-family", "instances"},
    "Volume": {"volume-family", "volumes"},
    "BootVolume": {"volume-family", "boot-volumes"},
    "Vcn": {"virtual-network-family", "vcns"},
    "SecurityList": {"virtual-network-family", "security-lists"},
    "NetworkSecurityGroup": {"virtual-network-family", "network-security-groups"},
    "DbSystem": {"database-family", "db-systems"},
    "AutonomousDatabase": {"autonomous-database-family", "autonomous-databases"},
    "MysqlDbSystem": {"mysql-family", "mysql-instances"},
    "Bucket": {"object-family", "buckets"},
    "CustomerDnsZone": {"dns", "dns-zones"},
    "LoadBalancer": {"load-balancers"},
    "NetworkLoadBalancer": {"network-load-balancers"},
    "Certificate": {"certificate-authority-family", "leaf-certificate-family", "certificates"},
    "ClustersCluster": {"cluster-family", "clusters"},
}
_VERBS = {"manage": {"all"}, "use": {"use", "change", "read"}, "read": {"read"}, "inspect": set()}
_STATEMENT = re.compile(
    r"^\s*allow\s+(?P<kind>group|dynamic-group|any-user|any-group|service)(?P<who>.*?)\s+to\s+"
    r"(?P<verb>inspect|read|use|manage)\s+(?P<what>[\w-]+)\s+in\s+"
    r"(?P<where>tenancy|compartment\s+id\s+\S+|compartment\s+\S+)(?:\s+where\s+(?P<cond>.+?))?\s*$",
    re.IGNORECASE,
)
_WHO = {"group": "Group", "dynamic-group": "Dynamic group", "service": "Service"}
_ANY = {"any-user": "Any user or service in the tenancy", "any-group": "Any group in the tenancy"}
UNREAD = "OmniKrux couldn't read this statement"


async def _chain(ctx: Ctx, base: str, comp: str, tenancy: str) -> list[tuple[str, str | None]]:
    """The resource's compartment and every parent up to the tenancy: (id, name)."""
    chain, cid = [], comp
    while cid and len(chain) < 8:  # OCI nests compartments six deep at most
        if cid.startswith(_TENANCY):
            chain.append((cid, None))
            break
        c = await _get(ctx, f"{base}/20160918/compartments/{cid}",
                       _grant("compartments", tenancy, "inspect"))  # fmt: skip
        chain.append((cid, c.get("name")))
        cid = c.get("compartmentId")
    return chain


def _applies(where: str, chain: list, level: int) -> bool:
    """Does a statement's location, in a policy attached at chain[level], reach the resource?"""
    where = where.strip()
    if where.lower() == "tenancy":
        return True
    target = where.split(None, 1)[1].strip()
    if target.lower().startswith("id "):
        return target[3:].strip() in {cid for cid, _ in chain[: level + 1]}
    # A path "A:B" walks down from the policy's compartment towards the resource's.
    down = [name for _, name in reversed(chain[:level])]
    path = target.split(":")
    return path == down[: len(path)] or target == chain[level][1]  # its own name


def _grants(statement: str, policy: dict, kind_types: set[str], chain, level) -> list[Grant]:
    via, pid = f"the policy {policy.get('name') or policy.get('id')}", policy.get("id")
    m = _STATEMENT.match(statement)
    if not m:
        return [Grant("Someone OmniKrux can't name", "has some rights on it", via, pid,
                      f'{UNREAD}: "{statement.strip()}"')]  # fmt: skip
    what = m["what"].lower()
    if (what != "all-resources" and what not in kind_types) or not _applies(
        m["where"], chain, level
    ):
        return []
    can = can_text(_VERBS[m["verb"].lower()])
    unsure = f"a condition applies: {m['cond']}" if m["cond"] else None
    kind = m["kind"].lower()
    if kind in _ANY:
        return [Grant(_ANY[kind], can, via, pid, unsure)]
    names = [n.strip() for n in m["who"].split(",") if n.strip()] or ["(unnamed)"]
    return [Grant(f"{_WHO[kind]} {n}", can, via, pid, unsure) for n in names]


async def access(ctx: Ctx, found: Stored) -> Access:
    region, creds = await _region(ctx, found)
    base = ctx.endpoints.url("oci_identity", region)
    chain = await _chain(ctx, base, found.scope, creds["tenancy"])
    grant = _grant("policies", creds["tenancy"], "inspect")
    lists = await asyncio.gather(*(_all(ctx, f"{base}/20160918/policies?compartmentId={cid}", grant)
                                   for cid, _ in chain))  # fmt: skip
    types = _FAMILY.get(found.type, set())
    grants = [g for level, policies in enumerate(lists) for p in policies
              for s in p.get("statements") or [] for g in _grants(s, p, types, chain, level)]  # fmt: skip
    notes = ["Conditions (tag-based ones too) are shown as written, not checked.",
             "Group names from identity domains are shown as written; members are not read."]  # fmt: skip
    if not types:
        notes.append("Only statements on all-resources are matched for this kind of resource.")
    return Access(grants, notes)


# ---------------------------------------------------------------- canvas


async def canvas(ctx: Ctx, network: Stored) -> Canvas:
    if network.type != "Vcn":
        raise Unsupported("The canvas draws a VCN.")
    region, _ = await _region(ctx, network)
    comp, vid = network.scope, network.native_id
    iaas, grant = ctx.endpoints.url("oci_iaas", region), _grant(NET, network.scope)
    db, in_vcn = ctx.endpoints.url("oci_database", region), f"compartmentId={comp}&vcnId={vid}"
    # shortcut: reads what sits in the VCN's own compartment; read other compartments when a
    # canvas misses resources placed elsewhere
    subnets, tables, lpgs, atts, instances, lbs, dbsys, adbs = await asyncio.gather(
        _all(ctx, f"{iaas}/20160918/subnets?{in_vcn}", grant),
        _all(ctx, f"{iaas}/20160918/routeTables?{in_vcn}", grant),
        _all(ctx, f"{iaas}/20160918/localPeeringGateways?{in_vcn}", grant),
        _all(ctx, f"{iaas}/20160918/vnicAttachments?compartmentId={comp}", _grant(COMPUTE, comp)),
        _all(ctx, f"{iaas}/20160918/instances?compartmentId={comp}", _grant(COMPUTE, comp)),
        _all(ctx, f"{iaas}/20170115/loadBalancers?compartmentId={comp}", _grant(LBS, comp)),
        _all(ctx, f"{db}/20160918/dbSystems?compartmentId={comp}", _grant("database-family", comp)),
        _all(ctx, f"{db}/20160918/autonomousDatabases?compartmentId={comp}",
             _grant("autonomous-database-family", comp)),
    )  # fmt: skip
    ips = await asyncio.gather(*(_all(ctx, f"{iaas}/20160918/privateIps?subnetId={s['id']}", grant)
                                 for s in subnets))  # fmt: skip
    blocks = [Block(vid, network.name, "network")]
    lines: list[Line] = []
    ids = {s["id"] for s in subnets}
    tables_by = {t["id"]: t for t in tables}
    lpg_ids = {g["id"] for g in lpgs}
    for s in subnets:
        blocks.append(Block(s["id"], s.get("displayName") or s["id"], "subnet", vid))
        for r in (tables_by.get(s.get("routeTableId")) or {}).get("routeRules") or []:
            target = r.get("networkEntityId") or ""
            if not target:
                continue
            if all(b.id != target for b in blocks):
                kind = (
                    "peer"
                    if target in lpg_ids or _entity(target) == "localpeeringgateway"
                    else "gateway"
                )
                blocks.append(Block(target, _GATEWAY.get(_entity(target), "Gateway"), kind, vid))
            lines.append(
                Line(s["id"], target, "route", r.get("destination") or r.get("cidrBlock") or "")
            )
    for g in lpgs:
        if all(b.id != g["id"] for b in blocks):
            blocks.append(
                Block(g["id"], g.get("displayName") or "Local peering gateway", "peer", vid)
            )
        if g.get("peeringStatus") == "PEERED":
            lines.append(Line(vid, g["id"], "peering", g.get("peerAdvertisedCidr") or ""))
    names = {i["id"]: i.get("displayName") or i["id"] for i in instances
             if i.get("lifecycleState") != "TERMINATED"}  # fmt: skip
    by_vnic = {a["vnicId"]: a["instanceId"] for a in atts
               if a.get("subnetId") in ids and a.get("lifecycleState") == "ATTACHED"}  # fmt: skip
    by_ip = {p["ipAddress"]: by_vnic[p["vnicId"]] for group in ips for p in group
             if p.get("vnicId") in by_vnic}  # fmt: skip
    for a in atts:
        if (
            a.get("vnicId") in by_vnic
            and a["instanceId"] in names
            and all(b.id != a["instanceId"] for b in blocks)
        ):
            blocks.append(Block(a["instanceId"], names[a["instanceId"]], "vm", a["subnetId"]))
    for b in (b for b in lbs if set(b.get("subnetIds") or []) & ids):
        blocks.append(Block(b["id"], b.get("displayName") or b["id"], "lb", vid))
        for backend_set in (b.get("backendSets") or {}).values():
            for be in backend_set.get("backends") or []:
                if target := by_ip.get(be.get("ipAddress")):
                    lines.append(Line(b["id"], target, "target", str(be.get("port", ""))))
    for d in (d for d in [*dbsys, *adbs] if d.get("subnetId") in ids):
        blocks.append(Block(d["id"], d.get("displayName") or d["id"], "database", d["subnetId"]))
    # shortcut: NSG rule lines and MySQL DB systems are not drawn; read VNIC NSGs and the MySQL
    # list when users ask for them
    return Canvas(blocks, lines, ["Rules between NSGs and MySQL DB systems are not drawn yet."])
