"""Google Cloud debug reads (L2). Path check: VPC firewall rules and routes. What changed: Cloud
Logging Admin Activity audit logs. Health: instance status, Cloud SQL state, backend health.
Access: IAM policies of the bucket or VM and of its project. All free reads: never metrics,
never a connectivity or policy analyzer."""

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from omnikrux.cloud.http import CloudError
from omnikrux.infra.net import ALLOW, DENY, UNSURE, End, Layer, Route, Rule, public_ipv6
from omnikrux.infra.providers import gcp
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

WINDOW = "400 days"  # Admin Activity audit logs are kept 400 days
WRITE_PAGES = 10  # Admin Activity pages of 100 the watcher reads per project and round
READS = ("get", "list", "aggregatedlist", "testiampermissions")  # rare in Admin Activity
GOOGLE_RANGES = ["35.191.0.0/16", "130.211.0.0/22"]  # Google's proxies and health checks
NO_PATH = "A path check covers Compute Engine VMs, Cloud SQL databases and load balancers."
# (role to grant, API to enable) for each read
COMPUTE = ("Compute Viewer (roles/compute.viewer)", "Compute Engine API")
SQL = ("Cloud SQL Viewer (roles/cloudsql.viewer)", "Cloud SQL Admin API")
LOGS = ("Logs Viewer (roles/logging.viewer)", "Cloud Logging API")
IAM_CRM = ("Security Reviewer (roles/iam.securityReviewer)", "Cloud Resource Manager API")
IAM_STORAGE = ("Security Reviewer (roles/iam.securityReviewer)", "Cloud Storage API")
IAM_COMPUTE = ("Security Reviewer (roles/iam.securityReviewer)", "Compute Engine API")
PASSTHROUGH = ("This passthrough load balancer passes the client's address on, so its backends "
               "see the client, not the load balancer. Health checks come from 35.191.0.0/16 and "
               "130.211.0.0/22, so the backends' firewall must allow those too.")  # fmt: skip
# shortcut: a regional proxy sends from its region's proxy-only subnet, which is not read; read
# the REGIONAL_MANAGED_PROXY subnetwork when users check regional load balancers often
REGIONAL_PROXY = ("A regional proxy load balancer sends from the proxy-only subnet of its region, "
                  "which OmniKrux doesn't read; it checked Google's ranges 35.191.0.0/16 and "
                  "130.211.0.0/22 (its health checks) instead.")  # fmt: skip
CUSTOM = "OmniKrux doesn't read custom role permissions"
NOT_READ = (
    "Folder and organization policies, deny policies and custom role permissions are not read."
)


async def _read(ctx: Ctx, url: str, need: tuple[str, str], p: str, body=None, key=None):
    """One read (POST when `body` is given, every page when `key` is); a refusal names the fix."""
    try:
        if body is not None:
            token = (await ctx.creds())["token"]
            return await backoff(ctx, lambda: ctx.http.json(
                "POST", url, cloud=gcp._CLOUD, action=f"read from the {need[1]} in {p}",
                headers={"Authorization": f"Bearer {token}"}, json_body=body))  # fmt: skip
        if key:
            return await gcp._pages(ctx, url, f"read {key} in {p}", key)
        return await gcp._get(ctx, url, f"read from the {need[1]} in {p}")
    except CloudError as exc:
        if exc.status != 403:
            raise
        fix = (f"Enable the {need[1]} in project {p}." if exc.code == "SERVICE_DISABLED"
               else f"Grant {need[0]} on project {p}.")  # fmt: skip
        raise CloudError(fix, status=403, code="no_permission") from None


def _path(link: str) -> str:
    """A selfLink, native id or relative name as "projects/p/...": one form to compare."""
    return "projects/" + link.split("projects/", 1)[-1]


def _nid(link: str) -> str:
    return "//compute.googleapis.com/" + _path(link)


def _c(ctx: Ctx, link: str) -> str:
    return f"{ctx.endpoints.url('gcp_compute')}/compute/v1/{_path(link)}"


def _proj(link: str) -> str:
    return _path(link).split("/")[1]


def _last(link: str) -> str:
    return link.rstrip("/").rsplit("/", 1)[-1]


def _api(ctx: Ctx, native_id: str) -> str:
    host, _, path = native_id.removeprefix("//").partition("/")
    endpoint, prefix = gcp._BASE[host]
    return ctx.endpoints.url(endpoint) + prefix + path


def _groups(i: dict) -> set[str]:
    return {f"tag:{t}" for t in pick(i, "tags.items") or []} | {
        f"sa:{s['email']}" for s in i.get("serviceAccounts") or [] if s.get("email")
    }


# ---------------------------------------------------------------- network model

_PROTO = {"6": "tcp", "17": "udp", "1": "icmp"}
POLICY = ("A firewall policy from the organization or network also applies, and OmniKrux doesn't "
          "read it.")  # fmt: skip
IMPLIED_IN = Rule(
    "the implied deny ingress rule", DENY, "all", None, ["0.0.0.0/0", "::/0"], 65535 * 2
)
IMPLIED_OUT = Rule("the implied allow egress rule", ALLOW, "all", None, ["0.0.0.0/0", "::/0"],
                   65535 * 2 + 1)  # fmt: skip


def _rules(f: dict) -> list[Rule]:
    """One firewall rule as neutral rules. Priority is doubled so a deny wins a tie with an allow."""
    if f.get("direction") == "EGRESS":
        peers = f.get("destinationRanges") or ["0.0.0.0/0"]
    else:
        peers = ((f.get("sourceRanges") or []) + [f"tag:{t}" for t in f.get("sourceTags") or []]
                 + [f"sa:{s}" for s in f.get("sourceServiceAccounts") or []]) or ["0.0.0.0/0"]  # fmt: skip
    rules = []
    for key, action in (("allowed", ALLOW), ("denied", DENY)):
        for entry in f.get(key) or []:
            proto = str(entry.get("IPProtocol", "all")).lower()
            spans = [
                tuple(int(x) for x in (p.split("-") * 2)[:2]) for p in entry.get("ports") or []
            ]
            rules += [Rule(f.get("name", "a firewall rule"), action, _PROTO.get(proto, proto), span,
                           peers, f.get("priority", 1000) * 2 + (action == ALLOW))
                      for span in spans or [None]]  # fmt: skip
    return rules


def _applies(f: dict, groups: set[str]) -> bool:
    targets = {f"tag:{t}" for t in f.get("targetTags") or []} | {
        f"sa:{s}" for s in f.get("targetServiceAccounts") or []
    }
    return not f.get("disabled") and (not targets or bool(targets & groups))


_HOPS = (("nextHopNetwork", "local"), ("nextHopPeering", "peering"), ("nextHopInstance", "appliance"),
         ("nextHopIlb", "appliance"), ("nextHopIp", "appliance"), ("nextHopVpnTunnel", "other"),
         ("nextHopHub", "other"), ("nextHopGateway", "other"))  # fmt: skip


def _hop(r: dict) -> tuple[str, str, str]:
    """(next hop link or address, its name, route kind)."""
    if str(r.get("nextHopGateway", "")).endswith("/default-internet-gateway"):
        return r["nextHopGateway"], "default-internet-gateway", "internet"
    for key, kind in _HOPS:
        if r.get(key):
            return r[key], _last(r[key]), kind
    return "", "an unknown next hop", "other"


@dataclass
class _Vpc:
    id: str  # the network's native id
    raw: dict
    firewalls: list[dict]
    routes: list[dict]
    psa: list[Route]  # private services access ranges (Cloud SQL private IP), through peering
    policy: bool = False  # a firewall policy also applies, which OmniKrux doesn't read

    def layer(self, groups: set[str]) -> Layer:
        ingress, egress = [IMPLIED_IN], [IMPLIED_OUT]
        for f in self.firewalls:
            if _applies(f, groups):
                (egress if f.get("direction") == "EGRESS" else ingress).extend(_rules(f))
        return Layer(f"firewall rules of network {self.raw.get('name')}", self.id, True, ingress,
                     egress)  # fmt: skip

    def routes_for(self, groups: set[str]) -> list[Route]:
        out = []
        for r in sorted(self.routes, key=lambda r: r.get("priority", 1000)):
            tags = {f"tag:{t}" for t in r.get("tags") or []}
            if r.get("destRange") and (not tags or tags & groups):
                _, name, kind = _hop(r)
                out.append(Route(r["destRange"], name, kind))
        for peer in self.raw.get("peerings") or []:  # what a peer exports is not read
            if peer.get("state") == "ACTIVE" and "servicenetworking" not in str(
                peer.get("network")
            ):
                out.append(Route(f"?routes imported through peering {peer.get('name')}", "peering",
                                 "peering"))  # fmt: skip
        return out + self.psa


async def _vpc(ctx: Ctx, link: str) -> _Vpc:
    path, p = _path(link), _proj(link)
    base = f"{ctx.endpoints.url('gcp_compute')}/compute/v1/projects/{p}/global"
    # shortcut: lists every route and address of the project and keeps this network's;
    # add a filter= query if a project holds thousands of them
    raw, effective, routes, addresses = await asyncio.gather(
        _read(ctx, _c(ctx, link), COMPUTE, p),
        _read(ctx, f"{base}/networks/{_last(link)}/getEffectiveFirewalls", COMPUTE, p),
        _read(ctx, f"{base}/routes", COMPUTE, p, key="items"),
        _read(ctx, f"{base}/addresses", COMPUTE, p, key="items"),
    )

    def mine(x: dict) -> bool:
        return _path(x.get("network") or "") == path

    peering = next((x.get("name") for x in raw.get("peerings") or []
                    if "servicenetworking" in str(x.get("network"))), "private services access")  # fmt: skip
    psa = [Route(f"{a['address']}/{a['prefixLength']}", peering, "peering") for a in addresses
           if a.get("purpose") == "VPC_PEERING" and mine(a) and a.get("address")]  # fmt: skip
    return _Vpc(_nid(link), raw, effective.get("firewalls") or [], [r for r in routes if mine(r)],
                psa, bool(effective.get("firewallPolicys")))  # fmt: skip


def _end(found: Stored, kind: str, vpc: _Vpc | None, addrs: list[str], groups: set[str],
         layers: list[Layer], public: bool, private_why: str, unsure=None) -> End:  # fmt: skip
    routes = vpc.routes_for(groups) if vpc else None
    if not public:
        internet, why = DENY, private_why
    elif (
        kind != "lb"
        and routes is not None
        and not any(r.kind == "internet" and r.cidr.endswith("/0") for r in routes)
    ):
        internet, why = DENY, f"The network of {found.name} has no route to the internet gateway."
    else:
        internet, why = ALLOW, ""
    caveats = list(unsure or []) + ([POLICY] if vpc and vpc.policy else [])
    return End(found.name, kind, found.scope, found.native_id, vpc.id if vpc else None, addrs,
               groups, layers, layers, routes, internet, why, caveats)  # fmt: skip


async def _services(ctx: Ctx, fr: dict, p: str) -> list[dict]:
    """The backend services behind a forwarding rule, through its proxy and URL map."""
    if fr.get("backendService"):
        links = [fr["backendService"]]
    elif "Proxies/" in str(fr.get("target")):
        proxy = await _read(ctx, _c(ctx, fr["target"]), COMPUTE, p)
        links = [proxy.get("service")]
        if proxy.get("urlMap"):
            m = await _read(ctx, _c(ctx, proxy["urlMap"]), COMPUTE, p)
            matchers = m.get("pathMatchers") or []
            links = [m.get("defaultService")] + [x.get("defaultService") for x in matchers] + [
                r.get("service") for x in matchers for r in x.get("pathRules") or []]  # fmt: skip
    else:  # shortcut: target pools and target instances (legacy) are not followed
        return []
    links = list(dict.fromkeys(x for x in links if x and "/backendServices/" in x))
    return [await _read(ctx, _c(ctx, x), COMPUTE, p) for x in links]


def _backend_groups(services: list[dict]) -> list[str]:
    return [b["group"] for s in services for b in s.get("backends") or [] if b.get("group")]


async def endpoint(ctx: Ctx, found: Stored) -> list[End]:
    p = found.scope
    if found.kind == "vm":
        i = await _read(ctx, _api(ctx, found.native_id), COMPUTE, p)
        groups, ends = _groups(i), []
        for nic in i.get("networkInterfaces") or []:
            vpc = await _vpc(ctx, nic["network"])
            public = any(c.get("natIP") for c in nic.get("accessConfigs") or [])
            addrs = [f"{nic['networkIP']}/32"] if nic.get("networkIP") else []
            end = _end(found, "vm", vpc, addrs, groups, [vpc.layer(groups)], public,
                       f"{found.name} has no external IP address.")  # fmt: skip
            if not public:
                v6 = [c.get("externalIpv6") for c in nic.get("ipv6AccessConfigs") or []]
                public_ipv6(end, v6)
            ends.append(end)
        return ends
    if found.kind == "database":
        d = await _read(ctx, _api(ctx, found.native_id), SQL, p)
        ip = {a.get("type"): a.get("ipAddress") for a in d.get("ipAddresses") or []}
        cfg = pick(d, "settings.ipConfiguration") or {}
        nets = [n["value"] for n in cfg.get("authorizedNetworks") or [] if n.get("value")]
        if ip.get("PRIVATE") and cfg.get("privateNetwork"):
            vpc = await _vpc(ctx, cfg["privateNetwork"])
            end = _end(found, "database", vpc, [f"{ip['PRIVATE']}/32"], set(), [], False,
                       f"{found.name} has no public IP address.")  # fmt: skip
            # The VPC firewall doesn't guard Cloud SQL; its public IP is guarded by authorized
            # networks, which don't apply to the private IP checked here.
            if ip.get("PRIMARY") and any(n.endswith("/0") for n in nets):
                end.internet, end.internet_why = ALLOW, ""
            elif ip.get("PRIMARY") and nets:
                end.internet = UNSURE
                end.internet_why = (f"{found.name} also has a public IP address, open only to its "
                                    f"authorized networks {', '.join(nets)}.")  # fmt: skip
            elif ip.get("PRIMARY"):
                end.internet_why = (f"{found.name} has a public IP address but no authorized "
                                    "networks, so only the Cloud SQL Auth Proxy reaches it there.")  # fmt: skip
            return [end]
        if ip.get("PRIMARY"):
            rules = [Rule(n.get("name") or "authorized network", ALLOW, "tcp", None, [n["value"]])
                     for n in cfg.get("authorizedNetworks") or [] if n.get("value")]  # fmt: skip
            layer = Layer(f"authorized networks of {found.name}", found.native_id, False, rules)
            end = _end(found, "database", None, [f"{ip['PRIMARY']}/32"], set(), [], True, "")
            end.ingress = [layer]
            return [end]
        raise Unsupported(f"{found.name} has no IP address OmniKrux can check.")
    if found.kind == "lb" and found.native_id.startswith("//compute."):
        fr = await _read(ctx, _api(ctx, found.native_id), COMPUTE, p)
        services = await _services(ctx, fr, p)
        network = fr.get("network")
        groups = _backend_groups(services)
        if not network and groups:
            network = (await _read(ctx, _c(ctx, groups[0]), COMPUTE, p)).get("network")
        vpc = await _vpc(ctx, network) if network else None
        if "Proxies/" in str(fr.get("target")):
            regional = (
                "/regions/" in found.native_id
                or fr.get("loadBalancingScheme") == "INTERNAL_MANAGED"
            )
            addrs, unsure = GOOGLE_RANGES, [REGIONAL_PROXY] if regional else []
        else:
            addrs, unsure = [f"{fr.get('IPAddress')}/32"], [PASSTHROUGH]
        external = str(fr.get("loadBalancingScheme", "")).startswith("EXTERNAL")
        return [_end(found, "lb", vpc, list(addrs), set(), [], external,
                     f"{found.name} is an internal load balancer.", unsure)]  # fmt: skip
    raise Unsupported(NO_PATH)


# ---------------------------------------------------------------- what changed


def _short(found: Stored) -> str:
    """The resource as audit logs name it: "projects/p/zones/z/instances/web"."""
    host, _, path = found.native_id.removeprefix("//").partition("/")
    return f"projects/_/buckets/{path}" if host == "storage.googleapis.com" else path


def _event(e: dict) -> Event:
    pp = e.get("protoPayload") or {}
    return Event(parse_time(e.get("timestamp")) or datetime.now(UTC),
                 pick(pp, "authenticationInfo.principalEmail"), plain_action(pp.get("methodName") or ""),
                 pick(pp, "requestMetadata.callerIp"), redact(gcp._hide(e)), bool(pick(pp, "status.code")))  # fmt: skip


async def history(ctx: Ctx, found: Stored, cursor: str | None) -> History:
    p = found.scope
    since = (datetime.now(UTC) - timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
    log = f"projects/{p}/logs/cloudaudit.googleapis.com%2Factivity"
    name = _short(found)  # ":" is "contains": alone, web would also match web-2
    body = {
        "resourceNames": [f"projects/{p}"],
        "filter": f'logName="{log}" AND (protoPayload.resourceName="{name}" '
        f'OR protoPayload.resourceName:"{name}/") '
        f'AND timestamp>="{since}"',
        "orderBy": "timestamp desc",
        "pageSize": 50,
    }
    if cursor:
        body["pageToken"] = cursor
    url = f"{ctx.endpoints.url('gcp_logging')}/v2/entries:list"
    reply = await _read(ctx, url, LOGS, p, body=body)
    events = sorted(
        (_event(e) for e in reply.get("entries") or []), key=lambda e: e.at, reverse=True
    )
    return History(events, reply.get("nextPageToken"), WINDOW)


async def writes(
    ctx: Ctx, projects: list[str], since: datetime, until: datetime
) -> tuple[list[tuple[datetime, list[str]]], bool]:
    """The drift watcher's read (L29c): the successful Admin Activity entries of the projects, as
    (when, [resourceName]), and whether a project had more than WRITE_PAGES pages."""
    url, found, cut = f"{ctx.endpoints.url('gcp_logging')}/v2/entries:list", [], False
    for p in projects:
        body = {
            "resourceNames": [f"projects/{p}"],
            "filter": f'logName="projects/{p}/logs/cloudaudit.googleapis.com%2Factivity" '
            f'AND timestamp>="{since:%Y-%m-%dT%H:%M:%SZ}" AND timestamp<="{until:%Y-%m-%dT%H:%M:%SZ}"',
            "pageSize": 100,
        }
        for _ in range(WRITE_PAGES):
            reply = await _read(ctx, url, LOGS, p, body=body)
            for e in reply.get("entries") or []:
                pp, at = e.get("protoPayload") or {}, parse_time(e.get("timestamp"))
                method = str(pp.get("methodName") or "").rsplit(".", 1)[-1].lower()
                if at and pp.get("resourceName") and not pick(pp, "status.code") and not method.startswith(READS):  # fmt: skip
                    found.append((at, [pp["resourceName"]]))
            if not reply.get("nextPageToken"):
                break
            body["pageToken"] = reply["nextPageToken"]
        else:
            cut = True
    return found, cut


def _audit(e: dict) -> dict | None:
    pp, at = e.get("protoPayload") or {}, parse_time(e.get("timestamp"))
    method = str(pp.get("methodName") or "")
    if not at or not method or method.rsplit(".", 1)[-1].lower().startswith(READS):
        return None
    who = pick(pp, "authenticationInfo.principalEmail")
    kind = ("service" if who and who.endswith(".gserviceaccount.com")
            else "user" if who and "@" in who else "unknown")  # fmt: skip
    return audit_row(e.get("insertId"), at, who, kind, method, pp.get("resourceName") or None,
                     pick(pp, "requestMetadata.callerIp"), bool(pick(pp, "status.code")), None,
                     pp.get("serviceName"), pp.get("request"))  # fmt: skip


async def audit(
    ctx: Ctx, projects: list[str], since: datetime, until: datetime, cap: int
) -> tuple[list[dict], bool]:
    """Security's read: the Admin Activity entries of each project (IAM, firewall and bucket
    changes, log sinks), newest first, and whether more were left than `cap`. Free reads only."""
    url, found, seen = f"{ctx.endpoints.url('gcp_logging')}/v2/entries:list", [], set()
    for p in projects:
        body = {
            "resourceNames": [f"projects/{p}"],
            "filter": f'logName="projects/{p}/logs/cloudaudit.googleapis.com%2Factivity" '
            f'AND timestamp>="{since:%Y-%m-%dT%H:%M:%SZ}" AND timestamp<="{until:%Y-%m-%dT%H:%M:%SZ}"',
            "orderBy": "timestamp desc",
            "pageSize": 100,
        }
        for _ in range(AUDIT_MAX_PAGES):
            reply = await _read(ctx, url, LOGS, p, body=body)
            for e in reply.get("entries") or []:
                row = _audit(e)
                if row and row["id"] not in seen:
                    seen.add(row["id"])
                    found.append(row)
            more = bool(reply.get("nextPageToken"))
            if len(found) >= cap:
                return found[:cap], len(found) > cap or more
            if not more:
                break
            body["pageToken"] = reply["nextPageToken"]
        else:  # too many pages that held nothing to keep: the rest was not read
            return found, True
    return found, False


# ---------------------------------------------------------------- health

_VM = {"running": "ok", "provisioning": "wait", "staging": "wait", "stopping": "wait",
       "suspending": "wait", "repairing": "bad"}  # fmt: skip
_SQL = {"runnable": "ok", "pending_create": "wait", "maintenance": "wait", "suspended": "bad",
        "failed": "bad"}  # fmt: skip
_POLICY = {"ALWAYS": "Always on", "NEVER": "Stopped", "ON_DEMAND": "Starts on demand"}


def _words(value: str) -> str:
    return value.replace("_", " ").capitalize()


async def health(ctx: Ctx, found: Stored) -> Health:
    p = found.scope
    if found.kind == "vm":
        i = await _read(ctx, _api(ctx, found.native_id), COMPUTE, p)
        s = str(i.get("status") or "unknown").lower()
        checks = [Check("Instance status", _VM.get(s, "unknown"), _words(s))]
        m = pick(i, "resourceStatus.upcomingMaintenance")
        if m:
            when = m.get("windowStartTime") or pick(m, "startTimeWindow.earliest")
            checks.append(Check("Scheduled maintenance", "wait",
                                f"{_words(m.get('type') or 'maintenance')} from {when}"))  # fmt: skip
        return Health(gcp._state(gcp.C + "Instance", s), checks)
    if found.kind == "database":
        d = await _read(ctx, _api(ctx, found.native_id), SQL, p)
        s = str(d.get("state") or "unknown").lower()
        policy = pick(d, "settings.activationPolicy")
        stopped = policy == "NEVER"
        checks = [Check("Database state", "unknown" if stopped else _SQL.get(s, "unknown"),
                        "Stopped" if stopped else _words(s))]  # fmt: skip
        if policy:
            checks.append(Check("Activation policy", "unknown" if stopped else "ok",
                                _POLICY.get(policy, _words(policy))))  # fmt: skip
        start = pick(d, "scheduledMaintenance.startTime")
        if start:
            checks.append(Check("Scheduled maintenance", "wait", f"From {start}"))
        return Health("stopped" if stopped else s, checks)
    if found.kind == "lb" and found.native_id.startswith("//compute."):
        fr = await _read(ctx, _api(ctx, found.native_id), COMPUTE, p)
        checks = []
        for s in await _services(ctx, fr, p):
            for group in _backend_groups([s]):
                reply = await _read(ctx, _c(ctx, s["selfLink"]) + "/getHealth", COMPUTE, p,
                                    body={"group": group})  # fmt: skip
                states = [h.get("healthState") for h in reply.get("healthStatus") or []]
                good, bad = states.count("HEALTHY"), states.count("UNHEALTHY")
                tone = ("unknown" if not states else "bad" if bad else
                        "ok" if good == len(states) else "wait")  # fmt: skip
                words = f"{good} healthy, {bad} unhealthy" if states else "No backends"
                checks.append(Check(f"Backends of {s.get('name')} in {_last(group)}", tone, words))
        if not checks:
            checks.append(Check("Backends", "unknown", "No backend service OmniKrux can read"))
        return Health(None, checks)
    raise Unsupported("Google Cloud has no status checks for this kind of resource.")


# ---------------------------------------------------------------- access

_ALL, _EDIT, _READ, _USE = {"all"}, {"delete", "change", "use", "read"}, {"read"}, {"use"}
ROLES = {
    "roles/owner": _ALL, "roles/editor": _EDIT, "roles/viewer": _READ,
    "roles/storage.admin": _ALL, "roles/storage.objectAdmin": {"delete", "change", "read"},
    "roles/storage.objectUser": {"delete", "change", "read"}, "roles/storage.objectCreator": {"change"},
    "roles/storage.objectViewer": _READ, "roles/storage.legacyBucketOwner": _EDIT,
    "roles/storage.legacyBucketWriter": {"change", "read"}, "roles/storage.legacyBucketReader": _READ,
    "roles/storage.legacyObjectOwner": {"change", "read"}, "roles/storage.legacyObjectReader": _READ,
    "roles/compute.admin": _ALL, "roles/compute.instanceAdmin.v1": _EDIT,
    "roles/compute.instanceAdmin": _EDIT, "roles/compute.viewer": _READ,
    "roles/compute.osLogin": _USE, "roles/compute.osAdminLogin": _USE,
    "roles/compute.loadBalancerAdmin": _EDIT, "roles/compute.networkViewer": _READ,
    "roles/cloudsql.admin": _ALL, "roles/cloudsql.editor": {"change", "use", "read"},
    "roles/cloudsql.viewer": _READ, "roles/cloudsql.client": _USE, "roles/cloudsql.instanceUser": _USE,
}  # fmt: skip
_MEMBER = {"user": "User", "group": "Group", "serviceAccount": "Service account",
           "domain": "Everyone in", "projectOwner": "Owners of project",
           "projectEditor": "Editors of project", "projectViewer": "Viewers of project"}  # fmt: skip


def _member(m: str) -> str:
    if m == "allUsers":
        return "Anyone"
    if m == "allAuthenticatedUsers":
        return "Anyone with a Google account"
    kind, _, rest = m.partition(":")
    if kind == "deleted":
        return f"Deleted {rest.split('?', 1)[0]}"
    return f"{_MEMBER[kind]} {rest}" if kind in _MEMBER else m


def _role(role: str, service: str) -> tuple[set[str] | None, str | None]:
    """The verbs a role gives on a `service` resource and why unsure; None: not about it."""
    if role in ROLES and ("." not in role or role.startswith(f"roles/{service}.")):
        return ROLES[role], None
    if role.startswith(("projects/", "organizations/", f"roles/{service}.")):
        return set(), CUSTOM
    return None, None


async def access(ctx: Ctx, found: Stored) -> Access:
    p = found.scope
    host, _, path = found.native_id.removeprefix("//").partition("/")
    service = {"sqladmin": "cloudsql"}.get(host.split(".")[0], host.split(".")[0])
    policies = []
    if host == "storage.googleapis.com":
        url = f"{ctx.endpoints.url('gcp_storage')}/storage/v1/b/{path}/iam?optionsRequestedPolicyVersion=3"
        policies.append(("the bucket's IAM policy", await _read(ctx, url, IAM_STORAGE, p)))
    elif found.kind == "vm":
        url = _api(ctx, found.native_id) + "/getIamPolicy?optionsRequestedPolicyVersion=3"
        policies.append(("the VM's IAM policy", await _read(ctx, url, IAM_COMPUTE, p)))
    url = f"{ctx.endpoints.url('gcp_crm')}/v1/projects/{p}:getIamPolicy"
    project = await _read(ctx, url, IAM_CRM, p, body={"options": {"requestedPolicyVersion": 3}})
    policies.append((f"the IAM policy of project {p}", project))
    grants = []
    for where, policy in policies:
        for b in policy.get("bindings") or []:
            role = b.get("role") or ""
            verbs, unsure = _role(role, service)
            if verbs is None:
                continue
            cond = b.get("condition")
            if cond:
                why = f"a condition applies ({cond.get('title') or cond.get('expression')})"
                unsure = f"{why}; {unsure}" if unsure else why
            can = can_text(verbs) if verbs else f"has the role {role}"
            grants += [Grant(_member(m), can, f"{role} in {where}", role, unsure)
                       for m in b.get("members") or []]  # fmt: skip
    return Access(grants, [NOT_READ])


# ---------------------------------------------------------------- canvas


async def _targets(ctx: Ctx, fr: dict, p: str) -> list[str]:
    """The VMs behind a load balancer, from its instance groups (zonal ones; NEGs not read)."""
    out = []
    for group in _backend_groups(await _services(ctx, fr, p)):
        if "/instanceGroups/" in group:
            # shortcut: the first page of each group (500 VMs); page on if groups grow past that
            reply = await _read(ctx, _c(ctx, group) + "/listInstances", COMPUTE, p,
                                body={"instanceState": "ALL"})  # fmt: skip
            out += [_nid(x["instance"]) for x in reply.get("items") or [] if x.get("instance")]
    return out


async def canvas(ctx: Ctx, network: Stored) -> Canvas:
    if network.kind != "network":
        raise Unsupported("The canvas draws one VPC network.")
    path, p = _path(network.native_id), _proj(network.native_id)
    vpc = await _vpc(ctx, network.native_id)
    me, notes = vpc.id, []
    base = f"{ctx.endpoints.url('gcp_compute')}/compute/v1/projects/{p}"
    # shortcut: the first page of the aggregated lists, and only this project's VMs and load
    # balancers (Shared VPC service projects are not read); page on and read them when asked
    vms, frs = await asyncio.gather(
        _read(ctx, f"{base}/aggregated/instances", COMPUTE, p),
        _read(ctx, f"{base}/aggregated/forwardingRules", COMPUTE, p),
    )
    try:
        dbs = await _read(ctx, f"{ctx.endpoints.url('gcp_sql')}/v1/projects/{p}/instances", SQL, p,
                          key="items")  # fmt: skip
    except CloudError as exc:
        if exc.status != 403:
            raise
        dbs, notes = [], [f"Cloud SQL databases are not drawn. {exc.message}"]
    blocks: dict[str, Block] = {me: Block(me, network.name, "network")}

    def add(block: Block) -> None:
        blocks.setdefault(block.id, block)

    lines: list[Line] = []
    for s in vpc.raw.get("subnetworks") or []:
        add(Block(_nid(s), _last(s), "subnet", me))
    members: dict[str, set[str]] = {}  # VM block id -> its tags and service accounts
    for scope, v in (vms.get("items") or {}).items():
        for i in v.get("instances") or []:
            nic = next((n for n in i.get("networkInterfaces") or []
                        if _path(n.get("network") or "") == path), None)  # fmt: skip
            if nic is None:
                continue
            iid = f"//compute.googleapis.com/projects/{p}/{scope}/instances/{i['name']}"
            add(
                Block(
                    iid, i["name"], "vm", _nid(nic["subnetwork"]) if nic.get("subnetwork") else me
                )
            )
            members[iid] = _groups(i)
    for d in dbs:
        if _path(pick(d, "settings.ipConfiguration.privateNetwork") or "") == path:
            add(Block(f"//cloudsql.googleapis.com/projects/{p}/instances/{d['name']}", d["name"],
                      "database", me))  # fmt: skip
    for scope, v in (frs.get("items") or {}).items():
        for fr in v.get("forwardingRules") or []:
            targets = [t for t in await _targets(ctx, fr, p) if t in members]
            if _path(fr.get("network") or "") != path and not targets:
                continue
            fid = f"//compute.googleapis.com/projects/{p}/{scope}/forwardingRules/{fr['name']}"
            add(
                Block(fid, fr["name"], "lb", _nid(fr["subnetwork"]) if fr.get("subnetwork") else me)
            )
            lines += [Line(fid, t, "target", fr.get("portRange") or "") for t in targets]
    for r in vpc.routes:
        link, name, kind = _hop(r)
        if kind in ("local", "peering"):  # local stays inside; peerings are drawn below
            continue
        hop = _nid(link) if "projects/" in link else f"{me}/nextHop/{name}"
        if hop not in blocks:
            add(Block(hop, name, "gateway", me))
        lines.append(Line(me, hop, "route", r.get("destRange", "")))
    for peer in vpc.raw.get("peerings") or []:
        if peer.get("state") == "ACTIVE" and peer.get("network"):
            pid = _nid(peer["network"])
            add(Block(pid, _last(peer["network"]), "peer", me))
            lines.append(Line(me, pid, "peering", peer.get("name", "")))
    for f in vpc.firewalls:
        if f.get("disabled") or f.get("direction") == "EGRESS" or not f.get("allowed"):
            continue
        sources = {f"tag:{t}" for t in f.get("sourceTags") or []} | {
            f"sa:{s}" for s in f.get("sourceServiceAccounts") or []}  # fmt: skip
        first = f["allowed"][0]
        label = f"{str(first.get('IPProtocol', 'all')).upper()} {','.join(first.get('ports') or ['all'])}"
        for a, mine in members.items():
            if mine & sources:
                lines += [Line(a, b, "rule", label) for b, theirs in members.items()
                          if a != b and _applies(f, theirs)]  # fmt: skip
    return Canvas(list(blocks.values()), lines, notes)
