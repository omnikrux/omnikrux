"""Google Cloud reader: Cloud Asset search per project, with each resource's whole document
(`readMask=*`), typed columns and who owns it. Direct lists when the search API is off."""

import re
from collections import Counter
from typing import Any
from urllib.parse import quote

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.aws import ADMIN_PORTS
from omnikrux.infra.providers.azure import _tags as labels_of
from omnikrux.infra.providers.azure import _versions
from omnikrux.infra.providers.base import (
    HIDDEN,
    HIDDEN_VALUES,
    Collected,
    Ctx,
    Detail,
    Found,
    Notice,
    Stored,
    backoff,
    fields_from,
    firewall_section,
    owned_elsewhere,
    parse_time,
    pick,
    rule_row,
)

C = "compute.googleapis.com/"
VM, DISK, NETWORK, SUBNET, FIREWALL = (C + t for t in ("Instance", "Disk", "Network", "Subnetwork", "Firewall"))  # fmt: skip
SQL = "sqladmin.googleapis.com/Instance"
GKE, POOL = "container.googleapis.com/Cluster", "container.googleapis.com/NodePool"
_GKE_MADE = {
    C + t
    for t in (
        "Instance",
        "Disk",
        "Firewall",
        "InstanceGroup",
        "InstanceGroupManager",
        "InstanceTemplate",
        "ForwardingRule",
        "BackendService",
        "HealthCheck",
        "Route",
    )
}  # what its names mark
ACCOUNT = "iam.googleapis.com/ServiceAccount"
OWNER = "iam.googleapis.com/ProjectOwners"  # one per project: its owners, a role binding
KIND = {
    VM: "vm",
    DISK: "disk",
    NETWORK: "network",
    FIREWALL: "firewall",
    SQL: "database",
    "storage.googleapis.com/Bucket": "bucket",
    "dns.googleapis.com/ManagedZone": "dns",
    C + "ForwardingRule": "lb",
    C + "GlobalForwardingRule": "lb",
    "certificatemanager.googleapis.com/Certificate": "certificate",
    C + "SslCertificate": "certificate",
    GKE: "kubernetes",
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
_GRANT = "Grant Viewer (or Cloud Asset Viewer) on project {}."
_ZONE = re.compile(r"[a-z]+-[a-z]+\d+-[a-z]")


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
    return "stopped" if asset_type == VM and state == "terminated" else state


def _ips(value) -> list[str]:
    return [value] if isinstance(value, str) else [str(v) for v in value or []]


def _region(location: Any) -> str | None:
    """A zone's region: a state, a column and a provider block read regions, zones stay a cell."""
    where = str(location).lower() if location else None
    return where[:-2] if where and _ZONE.fullmatch(where) else where


def _tail(link: Any) -> str | None:
    return str(link).rstrip("/").rsplit("/", 1)[-1] if link else None


def _from_asset(a: dict, p: str) -> Found:
    t, attrs = a["assetType"], a.get("additionalAttributes") or {}
    doc = next((v["resource"] for v in a.get("versionedResources") or []
                if isinstance(v, dict) and isinstance(v.get("resource"), dict)), {})  # fmt: skip
    try:
        facts, cells = _typed(t, doc)
    except (AttributeError, KeyError, TypeError, ValueError):
        facts, cells = {}, {}  # an odd shape stays a plain row, the scan goes on
    state = _state(t, a.get("state"))
    if t == DISK and doc and not doc.get("users"):
        state = "unattached"
    if a.get("location") and _ZONE.fullmatch(str(a["location"]).lower()):
        cells.setdefault("zone", str(a["location"]).lower())
    return Found(
        a["name"], a.get("displayName") or a["name"].rsplit("/", 1)[-1], t, KIND.get(t), p,
        _region(a.get("location")), state, labels_of(a.get("labels")),
        parse_time(a.get("createTime")), _ips(attrs.get("internalIPs")) + _ips(attrs.get("externalIPs")),
        facts, props=_hide(doc) if doc else None, cells=cells | {"project": p},
    )  # fmt: skip


def _typed(t: str, doc: dict) -> tuple[dict, dict]:
    """What the looks read and the typed columns of one resource, from its own document."""
    facts: dict[str, Any] = {}
    cells: dict[str, Any] = {}
    if t == VM:
        nics = doc.get("networkInterfaces") or []
        public = [
            c.get("natIP") for n in nics for c in n.get("accessConfigs") or [] if c.get("natIP")
        ]
        if "disks" in doc:
            facts["disks"] = len(doc["disks"])
        cells = {
            "instance_type": _tail(doc.get("machineType")),
            "private_ip": ", ".join(n["networkIP"] for n in nics if n.get("networkIP")) or None,
            "public_ip": ", ".join(public) or None,
            "security_groups": ", ".join(pick(doc, "tags.items") or []) or None,  # firewall tags
        }
    elif t == DISK:
        cells = {
            "size": doc.get("sizeGb"),
            "volume_type": _tail(doc.get("type")),
            "encryption": "Customer key"
            if pick(doc, "diskEncryptionKey.kmsKeyName")
            else "Google key",
            "attached_to": ", ".join(map(_tail, doc.get("users") or [])) or "nothing",
        }
    elif t == FIREWALL:
        facts["open_ports"] = _open_ports(doc)
        inbound = [row[1] for row in _fw_rows(doc) if row[0] == "In"]
        more = f"; {len(inbound) - 5} more" if len(inbound) > 5 else ""
        cells = {
            "inbound": "; ".join(inbound[:5]) + more or "none",
            "open_to_internet": ", ".join(map(str, facts["open_ports"])),
            "attached_to": ", ".join(
                doc.get("targetTags") or doc.get("targetServiceAccounts") or []
            )
            or "every VM in its network",
        }
    elif t == SQL:
        settings = doc.get("settings") or {}
        kept = pick(settings, "backupConfiguration.backupRetentionSettings.retainedBackups")
        on = pick(settings, "backupConfiguration.enabled")
        cells = {
            "engine": doc.get("databaseVersion"),
            "class": settings.get("tier"),
            "multi_az": settings.get("availabilityType") == "REGIONAL"
            if settings.get("availabilityType")
            else None,
            "storage": settings.get("dataDiskSizeGb"),
            "endpoint": pick(doc, "ipAddresses.0.ipAddress"),
            "public": pick(settings, "ipConfiguration.ipv4Enabled"),
            "backups": ("off" if on is False else f"{kept} kept" if kept else "on" if on else None),
        }
    elif t == "storage.googleapis.com/Bucket":
        if pick(doc, "iamConfiguration.publicAccessPrevention") == "enforced":
            facts["public"] = False
        if pick(doc, "iamConfiguration.uniformBucketLevelAccess.enabled"):
            facts["uniform_access"] = True  # read and dropped by collect
    elif KIND.get(t) == "lb":
        cells = {
            "scheme": doc.get("loadBalancingScheme"),
            "dns": doc.get("IPAddress"),
            "listeners": doc.get("portRange") or ", ".join(doc.get("ports") or []) or None,
            "targets": _tail(doc.get("target") or doc.get("backendService")),
        }
    elif t == GKE:
        pools = doc.get("nodePools") or []
        cells = {
            "version": doc.get("currentMasterVersion"),
            "endpoint": "private"
            if pick(doc, "privateClusterConfig.enablePrivateEndpoint")
            else "public",
            "node_groups": "; ".join(
                f"{x.get('name')} ({pick(x, 'config.machineType') or 'type unknown'})"
                for x in pools
            )
            or "none",
            "nodes": doc.get("currentNodeCount"),
        }
    elif t == POOL:
        scale = doc.get("autoscaling") or {}
        count = doc.get("initialNodeCount")
        cells = {
            "cluster": _tail(doc.get("selfLink", "").split("/nodePools/")[0]) or None,
            "instance_types": pick(doc, "config.machineType"),
            "sizes": f"{scale.get('minNodeCount', count)}, {count}, {scale.get('maxNodeCount', count)}",
            "nodes": count,
        }
    elif KIND.get(t) == "certificate":
        if expires := doc.get("expireTime"):
            facts["expires"] = expires
        names = doc.get("sanDnsnames") or doc.get("subjectAlternativeNames") or []
        cells = {"subject": ", ".join(names) or None}
    return facts, {k: v for k, v in cells.items() if v is not None}


def _covers(span: str, port: int) -> bool:
    low, _, high = str(span).partition("-")
    return low.isdigit() and int(low) <= port <= int(high or low)


def _open_ports(doc: dict) -> list[int]:
    """The admin ports an allow rule opens to the whole internet.
    shortcut: one rule alone, a deny rule of higher priority is not weighed; weigh them when a
    project's rules are read together."""
    if doc.get("disabled") or doc.get("direction", "INGRESS") != "INGRESS":
        return []
    if not {"0.0.0.0/0", "::/0"} & set(doc.get("sourceRanges") or []):
        return []
    return [
        port
        for port in ADMIN_PORTS
        if any(
            str(r.get("IPProtocol")).lower() in ("tcp", "6", "all")
            and (not r.get("ports") or any(_covers(s, port) for s in r["ports"]))
            for r in doc.get("allowed") or []
        )
    ]


async def _direct(ctx, p, out: list[Found]) -> None:
    """Lists each core type; a type whose API is off is skipped, a denied one is raised at the end
    so the others are still listed."""
    denied = None
    for t, endpoint, path, key, aggregated, host, template in _DIRECT:
        url = ctx.endpoints.url(endpoint) + path.format(p=p)
        try:
            if aggregated:
                groups, token = [], None
                while True:  # not _pages: an aggregated list holds its items by zone
                    next_url = url + (f"?pageToken={quote(token)}" if token else "")
                    page = await _get(ctx, next_url, f"read {key} in {p}")
                    zones = page.get("items") or {}
                    groups += [(scope, v.get(key) or []) for scope, v in zones.items()]
                    if not (token := page.get("nextPageToken")):
                        break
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
                try:
                    typed, cells = _typed(t, i)
                except (AttributeError, KeyError, TypeError, ValueError):
                    typed, cells = {}, {}  # an odd shape stays a plain row, the scan goes on
                name = f"//{host}.googleapis.com/" + template.format(p=p, scope=scope, **i)
                out.append(Found(
                    name, i["name"], t, KIND[t], p,
                    _region(scope.rsplit("/", 1)[-1] if aggregated
                            else i.get("location") or i.get("region")),
                    _state(t, i.get("status") or i.get("state")),
                    i.get("labels") or i.get("resourceLabels") or {},
                    parse_time(i.get("creationTimestamp") or i.get("createTime")
                               or i.get("timeCreated") or i.get("creationTime")),
                    [ip for ip in ips if ip], typed | facts, cells=cells | {"project": p},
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
    for p in projects:
        ctx.step("cloud-asset", p, "waiting", None)
    out: list[Found] = []
    owners: dict[str, set[str]] = {}  # project: its owners, only where the read worked
    notices, problems, coverage, unread = [], [], [], set()
    asset = ctx.endpoints.url("gcp_asset")
    for p in projects:
        ctx.phase(f"Reading resources in {p}")
        ctx.step("cloud-asset", p, "reading", None)
        row = {"service": "cloud-asset", "region": p, "status": "read", "count": None,
               "action": None, "message": None}  # fmt: skip
        mark, denied = len(out), False
        try:
            for a in await _pages(
                ctx,
                f"{asset}/v1/projects/{p}:searchAllResources?pageSize=500&readMask=*",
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
            owners[p] = await _owners(ctx, asset, p)
            for f in out[mark:]:
                uniform = f.facts.pop("uniform_access", False)
                # an enforced bucket stays private whatever its IAM grants (the public Fix)
                if (
                    f.kind == "bucket"
                    and f.native_id in public
                    and f.facts.get("public") is not False
                ):
                    f.facts["public"] = f.cells["public"] = True
                elif f.kind == "bucket":
                    # without uniform access a file can be public on its own: then not known
                    # None is written, not left out: an older answer must not survive the merge
                    f.facts.setdefault("public", False if uniform else None)
                    f.cells["public"] = f.facts["public"]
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
                    denied = True
            elif exc.status == 403:
                denied = True
            else:
                raise
        if denied:  # what it didn't show this time may still be there
            unread.add(p)
            row |= {"status": "denied", "action": "Viewer", "message": _GRANT.format(p)}
            problems.append(f"Project {p}: {row['message']}")
        else:
            row["count"] = len(out) - mark
        ctx.step("cloud-asset", p, "denied" if denied else "done", row["count"])
        coverage.append(row)
        if not denied:
            per_type = Counter(f.type for f in out[mark:])
            coverage += [row | {"service": t, "count": n} for t, n in sorted(per_type.items())]
    _own(out)
    await _identity(ctx, out, owners, projects, coverage)
    _versions([f for f in out if f.type == GKE])
    regions = sorted({f.region for f in out if f.region and f.region != "global"})
    return Collected(
        out,
        len(projects),
        notices,
        problems,
        coverage=coverage,
        regions=[{"region": r, "enabled": True} for r in regions],
        unread_scopes=unread,
    )


async def _owners(ctx: Ctx, asset: str, p: str) -> set[str]:
    """Who holds roles/owner on the project itself ("user:a@x", "serviceAccount:b@y"). The same
    policy search the public-bucket check uses, so it needs no new permission."""
    found = set()
    for r in await _pages(
        ctx,
        f"{asset}/v1/projects/{p}:searchAllIamPolicies?pageSize=500&query={quote('policy:roles/owner')}",
        f"read owners of {p}",
        "results",
    ):
        if not str(r.get("resource", "")).startswith(
            "//cloudresourcemanager.googleapis.com/projects/"
        ):
            continue
        for b in pick(r, "policy.bindings") or []:
            if b.get("role") == "roles/owner":
                found |= {m for m in b.get("members") or [] if ":" in m}
    return found


def _status(row: dict, status: str, message: str | None = None) -> dict:
    return row | {"status": status, "message": message}


async def _identity(ctx: Ctx, out: list[Found], owners: dict, projects: list[str], coverage: list[dict]) -> None:  # fmt: skip
    """The identity read's facts: each project's owners (one row per project) and each service
    account's user-managed keys (age only: Google tells nothing of a key's use here). Key ids
    keep their last 4 characters. Coverage rows `iam-owners` and `iam-keys` say per project
    whether it was read; a project the asset search could not read says denied."""
    iam = ctx.endpoints.url("gcp_iam")
    read = {r["region"] for r in coverage if r["service"] == "cloud-asset" and r["status"] == "read"}  # fmt: skip
    by_email = {_tail(f.native_id): f for f in out if f.type == ACCOUNT}

    def row(service: str, p: str, status: str = "read", message: str | None = None) -> dict:
        return {"service": service, "region": p, "status": status, "count": None,
                "action": "Security Reviewer" if status == "denied" else None,
                "message": message}  # fmt: skip

    for p in projects:
        if p not in read:
            why = "Not read: the project could not be searched."
            coverage += [row("iam-owners", p, "denied", why), row("iam-keys", p, "denied", why)]
            continue
        if p in owners:
            people = []
            for member in sorted(owners[p]):
                kind, _, email = member.partition(":")
                f = by_email.get(email) if kind == "serviceAccount" else None
                if f is not None:
                    f.facts.setdefault("identity", {})["owner"] = True
                elif kind in ("user", "group", "serviceAccount"):  # not deleted: or domain:
                    people.append({"kind": kind, "email": email})
            if people:  # no owner rows to keep when nobody is left to name
                out.append(Found(
                    f"//cloudresourcemanager.googleapis.com/projects/{p}#owners", f"Owners of {p}",
                    OWNER, None, p, facts={"owners": people}, ownership="elsewhere",
                    reason="The project's owners, not a resource.",
                ))  # fmt: skip
            coverage.append(row("iam-owners", p))
        else:
            coverage.append(row("iam-owners", p, "not_enabled", "The Cloud Asset API is off."))
        keys = row("iam-keys", p)
        for f in out:
            if f.scope != p or f.type != ACCOUNT or f.ownership == "cloud_made":
                continue
            email = _tail(f.native_id)
            try:
                listed = await _get(
                    ctx,
                    f"{iam}/v1/projects/-/serviceAccounts/{quote(email)}/keys?keyTypes=USER_MANAGED",
                    f"read keys of {email}",
                )
            except CloudError as exc:
                if exc.status == 401:
                    raise
                if exc.status == 404:  # deleted since the search: the rest are still read
                    continue
                keys = row("iam-keys", p, "denied" if exc.status == 403 else "failed", exc.message)
                break
            f.facts.setdefault("identity", {})["keys"] = [
                {"hint": str(k.get("name", ""))[-4:], "created": k.get("validAfterTime"),
                 "last_used": None, "active": not k.get("disabled")}
                for k in listed.get("keys") or []
            ]  # fmt: skip
        coverage.append(keys)


# ---------------------------------------------------------------- ownership


def _path(link: Any) -> str | None:
    """`projects/...` of a self link or an asset name, so the two can be matched."""
    at = str(link or "").find("projects/")
    return str(link)[at:] if at >= 0 else None


def _own(found: list[Found]) -> None:
    by_path = {_path(f.native_id): f for f in found if _path(f.native_id)}
    clusters = {(f.scope, f.name): f for f in found if f.type == GKE}
    boot: dict[str, Found] = {}
    attached: dict[str, Found] = {}
    for f in found:
        for d in (f.props or {}).get("disks") or [] if f.type == VM else []:
            if disk := by_path.get(_path(d.get("source"))):
                (boot if d.get("boot") else attached)[disk.native_id] = f
    auto = {_path(f.native_id) for f in found
            if f.type == NETWORK and (f.props or {}).get("autoCreateSubnetworks")}  # fmt: skip

    def made(f: Found, reason: str, parent: Found | None = None) -> None:
        f.ownership, f.reason = "cloud_made", reason
        if parent is not None:
            f.parent = parent.native_id

    for f in found:
        labels = {str(k).lower(): str(v) for k, v in f.tags.items()}
        doc = f.props or {}
        name = labels.get("goog-k8s-cluster-name")
        if name is None and f.name.startswith("gke-") and f.type in _GKE_MADE:
            # GKE names what it makes gke-<cluster>-...: the longest cluster name that fits
            fits = [n for (s, n) in clusters if s == f.scope and f.name.startswith(f"gke-{n}-")]
            name = max(fits, key=len, default=None)
        cluster = clusters.get((f.scope, name)) if name else None
        meta = {i.get("key"): i.get("value") for i in pick(doc, "metadata.items") or []
                if isinstance(i, dict)}  # fmt: skip
        if f.native_id in attached:
            f.parent = attached[
                f.native_id
            ].native_id  # service, environment and owner come with it
        if f.type == POOL and (owner := by_path.get(_path(f.native_id).split("/nodePools/")[0])):
            f.parent = owner.native_id
        if dm := labels.get("goog-dm"):
            f.ownership, f.reason = "elsewhere", f"Managed by Deployment Manager deployment {dm}."
        elif "managed-by-cnrm" in labels:
            f.ownership, f.reason = "elsewhere", "Managed by Config Connector."
        elif f.type not in (GKE, POOL) and (cluster or "goog-gke-node" in labels):
            made(f, f"Made by GKE cluster {name}." if name else "Made by GKE.", cluster)
        elif f.native_id in boot:
            vm = boot[f.native_id]
            made(f, f"Boot disk of VM {vm.name}.", vm)
        elif f.type == VM and "/instanceGroupManagers/" in str(meta.get("created-by")):
            group = str(meta["created-by"])
            made(f, f"Made by managed instance group {_tail(group)}.", by_path.get(_path(group)))
        elif f.type == SUBNET and _path(doc.get("network")) in auto:
            network = by_path[_path(doc["network"])]
            made(f, f"Made by auto mode network {network.name}.", network)
        elif f.type == ACCOUNT and re.fullmatch(
            r"\d+-compute@developer\.gserviceaccount\.com|[\w-]+@appspot\.gserviceaccount\.com",
            str(doc.get("email") or f.name),
        ):
            made(f, "A default service account Google made.")
        elif f.type == C + "Snapshot":
            made(f, "A snapshot is a point in time backup, so it is not written as code.")
        if f.ownership is None and (why := owned_elsewhere(f.tags)):
            f.ownership, f.reason = "elsewhere", why


# ---------------------------------------------------------------- what is never kept
#
# On top of `base.redact`, which the sync runs on every document: metadata values (startup
# scripts and whatever else a VM is handed), container environment values, client keys.

_PLAIN = {
    "created-by",
    "instance-template",
    "enable-oslogin",
    "block-project-ssh-keys",
    "serial-port-enable",
}
_ENV = {"env", "envvariables"}
_KEYS = {"clientkey", "clientcertificate"}


def _hide(doc: Any, parent: str = "") -> Any:
    if isinstance(doc, list):
        return [_hide(v, parent) for v in doc]
    if not isinstance(doc, dict):
        return doc
    out = {}
    for key, value in doc.items():
        label = str(key).lower().replace("_", "")
        if label == "metadata" and isinstance(value, dict) and isinstance(value.get("items"), list):
            value = value | {"items": [
                i | {"value": HIDDEN} if isinstance(i, dict) and "value" in i
                and i.get("key") not in _PLAIN else i for i in value["items"]
            ]}  # fmt: skip
        elif label == "metadata" and parent in ("config", "nodeconfig") and isinstance(value, dict):
            value = {k: v if k in _PLAIN else HIDDEN for k, v in value.items()}
        elif label in _ENV and isinstance(value, dict):
            value = dict.fromkeys(value, HIDDEN)
        elif label in _ENV and isinstance(value, list):
            value = [{"name": v.get("name"), "value": HIDDEN} if isinstance(v, dict) else HIDDEN
                     for v in value]  # fmt: skip
        elif label in _KEYS and value or label in HIDDEN_VALUES:  # a script, at any depth
            value = HIDDEN
        else:
            value = _hide(value, label)
        out[key] = value
    return out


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
                if members & {"allUsers", "allAuthenticatedUsers"}:
                    facts["public"] = True
                else:
                    uniform = pick(raw, "iamConfiguration.uniformBucketLevelAccess.enabled")
                    facts["public"] = False if uniform else None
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
