"""Oracle Cloud reader: Resource Search per region finds everything; a list per compartment
reads the whole document of the common types, for typed columns and who owns what. Every request
is signed by the hub."""

import json
import re
from collections import Counter
from typing import Any
from urllib.parse import quote

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.aws import ADMIN_PORTS
from omnikrux.infra.providers.azure import _tags as _safe_tags
from omnikrux.infra.providers.azure import _versions
from omnikrux.infra.providers.base import (
    HIDDEN,
    HIDDEN_VALUES,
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
    "Instance": "vm",
    "Volume": "disk",
    "BootVolume": "disk",
    "Vcn": "network",
    "Subnet": "network",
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
# type -> (endpoint, list path): read per region and compartment for the whole documents
_LISTS = {
    "Instance": ("oci_iaas", "/20160918/instances"),
    "Volume": ("oci_iaas", "/20160918/volumes"),
    "Vcn": ("oci_iaas", "/20160918/vcns"),
    "Subnet": ("oci_iaas", "/20160918/subnets"),
    "SecurityList": ("oci_iaas", "/20160918/securityLists"),
    "NetworkSecurityGroup": ("oci_iaas", "/20160918/networkSecurityGroups"),
    "DbSystem": ("oci_database", "/20160918/dbSystems"),
    "AutonomousDatabase": ("oci_database", "/20160918/autonomousDatabases"),
    "MysqlDbSystem": ("oci_mysql", "/20190415/dbSystems"),
    "CustomerDnsZone": ("oci_dns", "/20180115/zones"),
    "ClustersCluster": ("oci_containerengine", "/20180222/clusters"),
    "LoadBalancer": ("oci_iaas", "/20170115/loadBalancers"),
}
# Identity lives in the home region, and Resource Search may list it from every region: kept once.
_IDENTITY = {"Compartment", "User", "Group", "Policy", "DynamicGroup", "TagNamespace"}
_BACKUPS = {"VolumeBackup", "BootVolumeBackup", "DbBackup", "AutonomousDatabaseBackup"}
_GRANT = "Grant 'read all-resources' in compartment {} to this login's group."
_TIERS = {0: "Lower cost", 10: "Balanced", 20: "Higher performance"}
_ATTACHED = ("ATTACHING", "ATTACHED")
_PRINCIPALS = (("User", "users"), ("Group", "groups"), ("DynamicGroup", "dynamicGroups"))
# the same three in an identity domain's own API: type, list, the field that names one
_SCIM = (("User", "Users", "userName"), ("Group", "Groups", "displayName"),
         ("DynamicGroup", "DynamicResourceGroups", "displayName"))  # fmt: skip
_SUBJECT = re.compile(
    r"^\s*allow\s+(group|dynamic-group|any-user|any-group)\b(.*?)\s+to\s", re.IGNORECASE
)
_QUOTES = " '\""
_DOMAIN_CAP = 50_000
_SHOWN = 3  # statements in the table cell; the properties hold them all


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
    return _safe_tags(tags)  # a secret-sounding tag keeps its key, never its value


async def _list(ctx, url: str, action: str) -> list[dict]:
    """Every page of an OCI list: a JSON array, the next page's token in a header."""
    out, page = [], None
    while True:
        here = url if page is None else f"{url}&page={quote(page, safe='')}"

        async def go(here=here):
            headers = await ctx.sign("GET", here, b"")
            return await ctx.http.array_page(
                "GET", here, cloud=_CLOUD, action=action, headers=headers
            )

        items, page = await backoff(ctx, go)
        out += items
        if not page:
            return out


async def _search(ctx, region: str, body: bytes, keep) -> None:
    base = f"{ctx.endpoints.url('oci_query', region)}/20180409/resources?limit=1000"
    url = base
    while True:
        reply, page = await _page(ctx, "POST", url, f"search resources in {region}", body)
        for i in reply.get("items") or []:
            keep(i)
        if not page:
            return
        url = f"{base}&page={quote(page, safe='')}"


def _found(i: dict, region: str | None, tenancy: str) -> Found:
    t = i.get("resourceType") or ""
    return Found(
        i["identifier"], i.get("displayName") or i["identifier"], t, KIND.get(t),
        i.get("compartmentId") or tenancy, None if t in _IDENTITY else region,
        (i.get("lifecycleState") or "").lower() or None, _tags(i),
        parse_time(i.get("timeCreated")),
    )  # fmt: skip


async def collect(ctx: Ctx) -> Collected:
    creds = await ctx.creds()
    tenancy, regions = creds["tenancy"], creds["regions"]
    body = json.dumps(
        {"type": "Structured", "query": "query all resources", "matchingContextType": "NONE"}
    ).encode()
    seen: dict[str, Found] = {}
    problems: list[str] = []
    coverage: list[dict] = []
    denied: CloudError | None = None
    refused_regions: set[str] = set()
    for region in regions:
        ctx.phase(f"Reading resources in {region}")
        ctx.step("resource-search", region, "reading", None)
        row = {"service": "resource-search", "region": region, "status": "read", "count": 0,
               "action": None, "message": None}  # fmt: skip

        def keep(i, region=region, row=row):
            row["count"] += 1
            seen.setdefault(i["identifier"], _found(i, region, tenancy))

        try:
            await _search(ctx, region, body, keep)
        except CloudError as exc:
            if exc.status not in _DENIED:
                raise
            denied = exc
            refused_regions.add(region)
            message = f"Grant read access to this tenancy in {region}."
            row |= {"status": "denied", "action": "read all-resources", "message": message}
            problems.append(f"Region {region}: grant read access to this tenancy in {region}.")
        ctx.step("resource-search", region, "done" if row["status"] == "read" else "denied",
                 row["count"])  # fmt: skip
        coverage.append(row)
    if denied and len(refused_regions) == len(regions):
        raise denied
    out = list(seen.values())
    names = {tenancy: "root"} | _compartments(out)
    iam = await _identity(ctx, regions[0], tenancy, names, seen)
    out = list(seen.values())
    for f in out:
        f.cells["compartment"] = names.get(f.scope, f.scope)
    refused: dict[tuple[str, str], str] = {}  # (type, region) to the compartment that refused it
    docs, attachments, known = await _documents(ctx, out, names, refused)
    for f in out:
        if doc := docs.get(f.native_id):
            facts, cells = _typed(f.type, doc)
            f.facts |= facts
            f.cells |= cells
            f.props = _hide(doc)
    _own(out, docs, attachments, known)
    _versions([f for f in out if f.type == "ClustersCluster" and f.cells.get("version")])
    for (t, region), name in sorted(refused.items()):
        problems.append(f"{t} in {region}: OmniKrux could not read it in full. "
                        f"{_GRANT.format(name)}")  # fmt: skip
    for (t, region), n in sorted(Counter((f.type, f.region or "global") for f in out).items()):
        row = {"service": t, "region": region, "status": "read", "count": n, "action": None,
               "message": None}  # fmt: skip
        if (t, region) in refused:
            row |= {"status": "denied", "action": "read all-resources",
                    "message": _GRANT.format(refused[(t, region)])}  # fmt: skip
        coverage.append(row)
    unread = set()
    if iam["status"] != "read":
        problems.append(iam["message"])
        unread = {(t, None) for t, _ in _PRINCIPALS}
    coverage.append(iam)
    return Collected(
        out,
        len({f.scope for f in out}),
        [],
        problems,
        coverage=coverage,
        unread=unread,
        unread_regions=refused_regions,
    )


def _bare(name: str) -> str:
    """A group as a policy names it, as `domain/group` (a bare `Admins` is in the Default domain),
    or the OCID of `id ocid1...`."""
    name = name.strip()
    if name.lower().startswith("id "):
        return name[3:].strip(_QUOTES).casefold()
    domain, slash, last = name.rpartition("/")
    domain = domain.strip(_QUOTES) if slash else "Default"
    return f"{domain}/{last.strip(_QUOTES)}".casefold()


def _grants(
    policies: list[dict], principals: list[Found], domain_of: dict[str, str]
) -> dict[str, list[str]]:
    """Principal OCID to the policy statements that grant it something."""
    out: dict[str, list[str]] = {}
    for p in policies:
        for statement in p.get("statements") or []:
            if not (m := _SUBJECT.match(statement)):
                continue
            kind = m[1].lower()
            if kind.startswith("any-"):
                hit = [f for f in principals if kind == "any-user" or f.type == "Group"]
            else:
                who = {_bare(n) for n in m[2].split(",")}
                wanted = "Group" if kind == "group" else "DynamicGroup"
                hit = [f for f in principals if f.type == wanted
                       and {f"{domain_of[f.native_id]}/{f.name}".casefold(),
                            f.native_id.casefold()} & who]  # fmt: skip
            for f in hit:
                out.setdefault(f.native_id, []).append(statement.strip())
    return out


async def _scim(ctx, url: str, action: str) -> list[dict]:
    """Every page of an identity domain's SCIM list.
    shortcut: a domain past 50,000 entries (a customer-facing one) is reported as not read; read
    it by filter when a customer needs one that large."""
    out: list[dict] = []
    start, first = 1, None
    while True:
        page = await _send(ctx, "GET", f"{url}&startIndex={start}", action)
        got = page.get("Resources", []) if isinstance(page, dict) else None
        total = page.get("totalResults") if isinstance(page, dict) else None
        if not isinstance(got, list) or not isinstance(total, int):
            raise CloudError(f"{_CLOUD} sent an unreadable reply while trying to {action}.")
        if total > _DOMAIN_CAP:
            raise CloudError(f"It holds more than {_DOMAIN_CAP:,} entries.")
        # shortcut: a delete and an add between two pages can still hide one entry, read by a
        # sorted cursor when a domain needs it.
        first = total if first is None else first
        if total != first:
            raise CloudError(
                f"{_CLOUD} changed the list while it was read; the next scan reads it again."
            )
        out += [r for r in got if isinstance(r, dict)]
        start += len(got)
        if start > total:
            return out
        if not got:  # a list that stops short was not read in full
            raise CloudError(f"{_CLOUD} stopped after {start - 1} of {total} entries.")


async def _domain(ctx, domain: dict, label: str, tenancy: str, seen: dict[str, Found]) -> list:
    """A non-Default identity domain's users, groups and dynamic groups, through its own API
    (the classic IAM lists answer for the Default domain only)."""
    url = domain.get("url")
    if not isinstance(url, str) or not url:
        raise CloudError("Oracle Cloud gave no address for it.")
    found, done = [], set()
    for type_, path, field in _SCIM:
        asked = "ocid,userName,displayName,active,emails" if type_ == "User" else "ocid,displayName"
        for r in await _scim(ctx, f"{url.rstrip('/')}/admin/v1/{path}?count=500&attributes={asked}",
                             f"read {path} in {label}"):  # fmt: skip
            if not isinstance(ocid := r.get("ocid") or r.get("id"), str) or ocid in done:
                continue
            done.add(ocid)
            name = r.get(field) or r.get("displayName") or ocid
            f = seen.setdefault(ocid, _found({"identifier": ocid, "resourceType": type_,
                                              "displayName": name}, None, tenancy))  # fmt: skip
            f.name, f.state = name, "inactive" if r.get("active") is False else "active"
            f.props = _hide(r) | {"domain": label}
            if type_ == "User":  # only a verified address, as for the Default domain
                f.facts["email"] = next((e.get("value") for e in r.get("emails") or []
                                         if isinstance(e, dict) and e.get("primary")
                                         and e.get("verified")), None)  # fmt: skip
            found.append(f)
    return found


async def _identity(ctx, region: str, tenancy: str, names: dict, seen: dict[str, Found]) -> dict:
    """The tenancy's users, groups and dynamic groups in every identity domain, with the
    statements that grant them, added to `seen`; answers the coverage row that says whether all
    of it was read. A domain that could not be read makes the row not read in full."""
    base = f"{ctx.endpoints.url('oci_identity', region)}/20160918"
    row = {"service": "iam", "region": "global", "status": "read", "count": 0, "action": None,
           "message": None}  # fmt: skip

    async def every(path: str) -> list[dict]:
        return [d for c in names
                for d in await _list(ctx, f"{base}/{path}?compartmentId={quote(c, safe='')}",
                                     f"read {path}")]  # fmt: skip

    principals: list[Found] = []
    domain_of: dict[str, str] = {}
    unread: list[str] = []
    try:
        for type_, path in _PRINCIPALS:
            url = f"{base}/{path}?compartmentId={quote(tenancy, safe='')}"
            for d in await _list(ctx, url, f"read {path}"):
                if d.get("lifecycleState") == "DELETED":
                    continue
                f = seen.setdefault(
                    d["id"],
                    _found(d | {"identifier": d["id"], "resourceType": type_}, None, tenancy),
                )
                f.name = d.get("name") or f.name
                f.state = (d.get("lifecycleState") or "").lower() or None
                f.props = _hide(d)
                if type_ == "User":
                    # an unverified address could be anyone's, and Access matches people by it
                    f.facts["email"] = d.get("email") if d.get("emailVerified") else None
                principals.append(f)
                domain_of[f.native_id] = "Default"
        for d in await every("domains"):
            if d.get("type") == "DEFAULT" or d.get("lifecycleState") in ("DELETING", "DELETED"):
                continue
            label = str(d.get("displayName") or d.get("id"))
            try:
                mine = await _domain(ctx, d, label, tenancy, seen)
            except CloudError as exc:  # the other domains are still read
                unread.append(f"{label} ({exc.message.rstrip('.')})")
                continue
            principals += mine
            domain_of |= dict.fromkeys((f.native_id for f in mine), label)
        for f_id, statements in _grants(await every("policies"), principals, domain_of).items():
            f = seen[f_id]
            more = f"; {len(statements) - _SHOWN} more" if len(statements) > _SHOWN else ""
            f.props["grants"] = statements
            f.cells["grants"] = "; ".join(statements[:_SHOWN]) + more
    except CloudError as exc:  # IAM is an extra read: it never fails the whole scan
        if exc.status in _DENIED:
            row |= {"status": "denied", "action": "read all-resources",
                    "message": "IAM could not be read in full. Grant 'read all-resources' in "
                               "tenancy to this login's group."}  # fmt: skip
        else:
            row |= {"status": "failed", "message": f"IAM could not be read. {exc.message}"}
    else:
        if unread:
            row |= {"status": "failed",
                    "message": f"IAM was not read in full: identity domain {'; '.join(unread)} "
                               "could not be read."}  # fmt: skip
    row["count"] = len(principals)
    return row


async def _documents(ctx, out: list[Found], names: dict, refused: dict) -> tuple[dict, list, bool]:
    """The whole document of each listed type by OCID, the volume attachments and whether all of
    them were read. A list the login may not read is noted in `refused` and the scan goes on
    with what the search gave."""
    docs: dict[str, dict] = {}
    for region, comp, t in sorted({(f.region, f.scope, f.type) for f in out
                                   if f.type in _LISTS and f.region}):  # fmt: skip
        endpoint, path = _LISTS[t]
        url = f"{ctx.endpoints.url(endpoint, region)}{path}?compartmentId={quote(comp, safe='')}"
        try:
            for d in await _list(ctx, url, f"read {t} in {names.get(comp, comp)}"):
                docs[d.get("id")] = d
        except CloudError as exc:
            if exc.status not in _DENIED:
                raise
            refused.setdefault((t, region), names.get(comp, comp))
    attachments: list[dict] = []
    known = True
    for region, comp in sorted({(f.region, f.scope) for f in out if f.type == "Instance"
                                and f.region}):  # fmt: skip
        base = f"{ctx.endpoints.url('oci_iaas', region)}/20160918/"
        where = f"compartmentId={quote(comp, safe='')}"
        zones = sorted({docs[f.native_id].get("availabilityDomain") or "" for f in out
                        if f.type == "Instance" and f.native_id in docs
                        and (f.region, f.scope) == (region, comp)} - {""})  # fmt: skip
        try:
            attachments += await _list(ctx, f"{base}volumeAttachments?{where}",
                                       "read volume attachments")  # fmt: skip
            for zone in zones:
                attachments += await _list(
                    ctx, f"{base}bootVolumeAttachments?availabilityDomain={quote(zone, safe='')}"
                    f"&{where}", "read boot volume attachments")  # fmt: skip
        except CloudError as exc:
            if exc.status not in _DENIED:
                raise
            known = False
            refused.setdefault(("Volume", region), names.get(comp, comp))
    for region in sorted({f.region for f in out if f.type == "Bucket" and f.region}):
        base = ctx.endpoints.url("oci_objectstorage", region)
        buckets = [b for b in out if b.type == "Bucket" and b.region == region]
        try:
            ns = await _send(ctx, "GET", f"{base}/n/", "read the Object Storage namespace")
        except CloudError as exc:
            if exc.status not in _DENIED:
                raise
            refused.setdefault(("Bucket", region), names.get(buckets[0].scope, buckets[0].scope))
            continue
        for b in buckets:  # one bucket it may not read hides only that one
            url = f"{base}/n/{quote(str(ns), safe='')}/b/{quote(b.name, safe='')}"
            try:
                doc = await _send(ctx, "GET", url, f"read bucket {b.name}")
            except CloudError as exc:
                if exc.status not in _DENIED:
                    raise
                refused.setdefault(("Bucket", region), names.get(b.scope, b.scope))
                continue
            docs[b.native_id] = {"namespace": ns} | doc
    return docs, attachments, known


def _compartments(out: list[Found]) -> dict[str, str]:
    """Compartment OCID to its name; a name two compartments share gets its path, such as
    shop/dev, since a name is unique only among siblings."""
    plain = {f.native_id: (f.name, f.scope) for f in out if f.type == "Compartment"}
    taken = Counter(name for name, _ in plain.values())

    def path(ocid: str, depth: int = 0) -> str:
        name, parent = plain[ocid]
        return name if parent not in plain or depth > 6 else f"{path(parent, depth + 1)}/{name}"

    return {c: path(c) if taken[name] > 1 else name for c, (name, _) in plain.items()}


def _typed(t: str, doc: dict) -> tuple[dict, dict]:
    """What the looks read and the typed columns of one resource, from its whole document."""
    facts: dict[str, Any] = {}
    cells: dict[str, Any] = {}
    if t == "Instance":
        cells = {"instance_type": doc.get("shape"), "zone": doc.get("availabilityDomain")}
    elif t in ("Volume", "BootVolume"):
        vpus = doc.get("vpusPerGB")
        cells = {
            "size": doc.get("sizeInGBs"),
            "volume_type": None if vpus is None else _TIERS.get(vpus, f"{vpus} VPUs per GB"),
            "encryption": "Customer key" if doc.get("kmsKeyId") else "Oracle key",
            "zone": doc.get("availabilityDomain"),
        }
    elif t == "SecurityList":
        facts["open_ports"] = _open_ports(doc)
        inbound = [row[1] for row in _rules(doc) if row[0] == "In"]
        more = f"; {len(inbound) - 5} more" if len(inbound) > 5 else ""
        cells = {"inbound": "; ".join(inbound[:5]) + more or "none",
                 "open_to_internet": ", ".join(map(str, facts["open_ports"]))}  # fmt: skip
    elif t == "Bucket":
        public = doc.get("publicAccessType", "NoPublicAccess") != "NoPublicAccess"
        facts["public"] = public
        # how the oci provider imports a bucket: by namespace and name, not by its OCID
        cells = {"public": public, "path": f"n/{doc.get('namespace')}/b/{doc.get('name')}"}
    elif t == "AutonomousDatabase":
        gb = doc.get("dataStorageSizeInGBs") or (doc.get("dataStorageSizeInTBs") or 0) * 1024
        cores = doc.get("computeCount") or doc.get("cpuCoreCount")
        cells = {
            "engine": " ".join(
                filter(None, ("Autonomous", doc.get("dbWorkload"), doc.get("dbVersion")))
            ),
            "class": f"{cores} {doc.get('computeModel') or 'OCPU'}" if cores else None,
            "storage": gb or None,
            "endpoint": doc.get("privateEndpoint"),
            "public": not doc.get("privateEndpoint") and not doc.get("subnetId"),
        }
    elif t == "MysqlDbSystem":
        policy = doc.get("backupPolicy") or {}
        days = policy.get("retentionInDays")
        cells = {
            "engine": f"MySQL {doc['mysqlVersion']}" if doc.get("mysqlVersion") else None,
            "class": doc.get("shapeName"),
            "multi_az": doc.get("isHighlyAvailable"),
            "storage": doc.get("dataStorageSizeInGBs"),
            "endpoint": pick(doc, "endpoints.0.ipAddress"),
            "public": False,  # a MySQL DB system has only a private endpoint in its subnet
            "backups": "off"
            if policy.get("isEnabled") is False
            else f"{days} days"
            if days
            else None,
        }
    elif t == "DbSystem":
        cells = {
            "engine": " ".join(
                filter(None, ("Oracle", doc.get("version"), doc.get("databaseEdition")))
            ),
            "class": doc.get("shape"),
            "multi_az": (doc.get("nodeCount") or 1) > 1,
            "storage": doc.get("dataStorageSizeInGBs"),
        }
    elif t == "ClustersCluster":
        cells = {
            "version": doc.get("kubernetesVersion"),
            "endpoint": "public" if pick(doc, "endpoints.publicEndpoint") else "private",
        }
    elif t == "LoadBalancer":
        cells = {
            "scheme": "internal" if doc.get("isPrivate") else "internet-facing",
            "dns": ", ".join(
                a["ipAddress"] for a in doc.get("ipAddresses") or [] if a.get("ipAddress")
            )
            or None,
            "listeners": ", ".join(
                f"{v.get('protocol')} {v.get('port')}"
                for v in (doc.get("listeners") or {}).values()
            )
            or None,
        }
    return facts, {k: v for k, v in cells.items() if v is not None}


def _open_ports(doc: dict) -> list[int]:
    """The admin ports an ingress rule opens to the whole internet. A stateless rule counts too.
    shortcut: a security list alone, the subnet's other lists and NSGs are not weighed together;
    weigh them when the path check's layers are shared with the scan."""
    rules = [
        r for r in doc.get("ingressSecurityRules") or []
        if r.get("source") in ("0.0.0.0/0", "::/0") and str(r.get("protocol")) in ("6", "all")
    ]  # fmt: skip

    def covers(r: dict, port: int) -> bool:
        span = (r.get("tcpOptions") or {}).get("destinationPortRange")
        return not span or span.get("min", 0) <= port <= span.get("max", 65535)

    return [p for p in ADMIN_PORTS if any(covers(r, p) for r in rules)]


# ---------------------------------------------------------------- ownership


def _own(found: list[Found], docs: dict, attachments: list[dict], known: bool) -> None:
    """Who owns each resource. `known`: every volume attachment was read, so a volume that is in
    none is attached to nothing."""
    by_id = {f.native_id: f for f in found}
    boot = {a.get("bootVolumeId"): a.get("instanceId") for a in attachments
            if a.get("bootVolumeId") and a.get("lifecycleState") in _ATTACHED}  # fmt: skip
    volumes = {a.get("volumeId"): a.get("instanceId") for a in attachments
               if a.get("volumeId") and a.get("lifecycleState") in _ATTACHED}  # fmt: skip
    clusters = {f.native_id: f for f in found if f.type == "ClustersCluster"}
    used_by: dict[str, list[str]] = {}
    for f in found:
        if f.type == "Subnet":
            for sl in (docs.get(f.native_id) or {}).get("securityListIds") or []:
                used_by.setdefault(sl, []).append(f.name)

    def made(f: Found, reason: str, parent: Found | None = None) -> None:
        f.ownership, f.reason = "cloud_made", reason
        if parent is not None:
            f.parent = parent.native_id

    defaults = {}
    for f in found:
        doc = docs.get(f.native_id) or {}
        if f.type == "Vcn":
            for key, what in (("defaultSecurityListId", "default security list"),
                              ("defaultRouteTableId", "default route table"),
                              ("defaultDhcpOptionsId", "default DHCP options")):  # fmt: skip
                if doc.get(key):
                    defaults[doc[key]] = (f"The {what} OCI made with VCN {f.name}.", f)
    for f in found:
        doc = docs.get(f.native_id) or {}
        meta = doc.get("metadata") or {}
        if f.type == "SecurityList":
            f.cells["attached_to"] = ", ".join(used_by.get(f.native_id, [])) or "nothing"
        if f.native_id in volumes and (vm := by_id.get(volumes[f.native_id])):
            f.parent = vm.native_id  # service, environment and owner come with it
            f.cells["attached_to"] = vm.name
        elif f.type == "Volume" and known and f.native_id not in volumes:
            f.state, f.cells["attached_to"] = "unattached", "nothing"
        if f.native_id in defaults:
            made(f, *defaults[f.native_id])
        elif f.native_id in boot and (vm := by_id.get(boot[f.native_id])):
            f.cells["attached_to"] = vm.name
            made(f, f"Boot volume of instance {vm.name}.", vm)
        elif f.type == "BootVolume" and known and f.native_id not in boot:
            f.state, f.cells["attached_to"] = "unattached", "nothing"
        elif f.type == "Instance" and meta.get("oke-cluster-id"):
            # shortcut: OKE marks its nodes with `oke-cluster-id` metadata, not yet checked
            # against a real tenancy; check when a live OCI test runs
            cluster = clusters.get(meta["oke-cluster-id"])
            made(f, f"Node of OKE cluster {cluster.name}." if cluster else "Node of an OKE "
                 "cluster.", cluster)  # fmt: skip
        elif f.type in _BACKUPS:
            made(f, "A backup is a point in time copy, so it is not written as code.")
        if f.ownership is None and (why := owned_elsewhere(f.tags)):
            f.ownership, f.reason = "elsewhere", why


# ---------------------------------------------------------------- what is never kept
#
# On top of `base.redact`, which the sync runs on every document (it already hides `user_data`
# and password keys): every other instance metadata value, extended metadata and a function's
# configuration values.

_PLAIN = {"ssh_authorized_keys"}  # a public key


def _hide(doc: Any) -> Any:
    if isinstance(doc, list):
        return [_hide(v) for v in doc]
    if not isinstance(doc, dict):
        return doc
    out = {}
    for key, value in doc.items():
        label = str(key).lower().replace("_", "")
        if label == "metadata" and isinstance(value, dict):
            value = {k: v if k in _PLAIN or str(k).startswith("oke-") else HIDDEN
                     for k, v in value.items()}  # fmt: skip
        elif label in ("extendedmetadata", "config") and isinstance(value, dict):
            value = dict.fromkeys(value, HIDDEN)
        elif label in HIDDEN_VALUES:
            value = HIDDEN
        else:
            value = _hide(value)
        out[key] = value
    return out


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
