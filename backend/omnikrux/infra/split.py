"""How one account splits into states. AWS: tags first, then the links between resources, then
region. Azure: resource group first, then tags, then links, then region. Google Cloud: project
first, then labels, then links, then region. Oracle Cloud: compartment first, then tags, then
links, then region. What many states use goes to a foundation state. Pure: no I/O. An account is one provider, so a run never mixes two.

A home is a tuple: ("service", service, env, region), ("foundation", family, region),
("env", environment id) for what an environment already holds, ("left_out",) or ("no_home",)."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from omnikrux.infra import catalog

LEFT_OUT = ("left_out",)
NO_HOME = ("no_home",)
CAP = 300  # a state above this is offered a split by type
SPLITTABLE = {
    "aws",
    "azure",
    "cloudflare",
    "digitalocean",
    "gcp",
    "hetzner",
    "oci",
    "proxmox",
    "vsphere",
}  # the providers step 2 can split

# the parts of one VPC that stay together
_PLUMBING = {
    "ec2:vpc", "ec2:subnet", "ec2:internet-gateway", "ec2:route-table", "ec2:natgateway",
    "ec2:vpc-endpoint", "ec2:transit-gateway", "ec2:transit-gateway-attachment",
}  # fmt: skip
_SHARED = {t: "network" for t in _PLUMBING | {"ec2:security-group", "ec2:elastic-ip"}} | {
    "kms:key": "identity",
    "acm:certificate": "dns",
}
_GLOBAL = {"iam": "identity", "route53": "dns", "cloudfront": "dns"}
# Azure foundations: shared networking, DNS zones, shared Key Vaults and user-assigned identities
_AZ_SHARED = {
    "microsoft.network/virtualnetworks": "network",
    "microsoft.network/networksecuritygroups": "network",
    "microsoft.network/routetables": "network",
    "microsoft.network/natgateways": "network",
    "microsoft.network/dnszones": "dns",
    "microsoft.network/privatednszones": "dns",
    "microsoft.keyvault/vaults": "identity",
    "microsoft.managedidentity/userassignedidentities": "identity",
}
# Azure plumbing: tied to one resource, follows its network
_AZ_PLUMBING = {
    "microsoft.network/virtualnetworks", "microsoft.network/networksecuritygroups",
    "microsoft.network/routetables", "microsoft.network/natgateways",
    "microsoft.network/networkinterfaces", "microsoft.network/publicipaddresses",
    "microsoft.compute/disks",
}  # fmt: skip
# Google Cloud foundations: shared VPC networks and their parts, DNS zones, service accounts
_GCP_SHARED = {
    "compute.googleapis.com/Network": "network",
    "compute.googleapis.com/Subnetwork": "network",
    "compute.googleapis.com/Firewall": "network",
    "compute.googleapis.com/Router": "network",
    "dns.googleapis.com/ManagedZone": "dns",
    "iam.googleapis.com/ServiceAccount": "identity",
}
# Oracle Cloud foundations: shared VCNs and their parts, DNS zones, identity grants
_OCI_SHARED = {
    "Vcn": "network",
    "Subnet": "network",
    "SecurityList": "network",
    "NetworkSecurityGroup": "network",
    "RouteTable": "network",
    "InternetGateway": "network",
    "NatGateway": "network",
    "ServiceGateway": "network",
    "Drg": "network",
    "CustomerDnsZone": "dns",
    "DynamicGroup": "identity",
    "Policy": "identity",
}
# Hetzner foundations: what several services of one project share
_HCLOUD_SHARED = {
    "hcloud:network": "network",
    "hcloud:subnet": "network",
    "hcloud:firewall": "network",
    "hcloud:ssh_key": "identity",
    "hcloud:certificate": "dns",
}
_PVE_SHARED = {
    t: "network"
    for t in ("pve:vnet", "pve:subnet", "pve:bridge", "pve:security_group", "pve:cluster_firewall")
}
_VSPHERE_SHARED = {t: "network" for t in ("vsphere:switch", "vsphere:portgroup", "vsphere:network")}
# DigitalOcean foundations, the same way
_DO_SHARED = {
    "do:vpc": "network",
    "do:firewall": "network",
    "do:ssh_key": "identity",
    "do:certificate": "dns",
    "do:domain": "dns",
    "do:record": "dns",
}
# Cloudflare: a zone, its records and its certificates stay together
_CF_SHARED = {"cf:zone": "dns", "cf:record": "dns", "cf:certificate": "dns", "r2:bucket": "storage"}
_GCP_REGION = re.compile(r"[a-z]+-[a-z]+\d+")  # us-central1; not global, us, eu or nam4
_CLOUD_ID = re.compile(r"[a-z]+(?:-[a-z]+)?-[0-9a-f]{8,17}")  # vpc-0ab..., tgw-attach-0ab...


@dataclass
class Item:
    id: str
    native_id: str
    name: str
    type: str
    region: str | None
    service: str | None  # from tags, as the scan read them
    environment: str | None
    resource_group: str | None = (
        None  # Azure's group, Google's project, Oracle's compartment, vSphere's VM folder
    )


@dataclass
class Placed:
    home: tuple
    why: str
    sure: bool = True
    refs: tuple = ()  # the homes the why names, so the final state names can fill `form`
    form: str = ""

    def said(self, name_of) -> str:
        return self.form.format(*map(name_of, self.refs)) if self.refs else self.why


def _naming(home: tuple, form: str, refs, names: dict[str, str], sure: bool = True) -> Placed:
    """A why that names states: `form` has one {} per home in `refs`."""
    refs = tuple(refs)
    return Placed(home, form.format(*(label(h, names) for h in refs)), sure, refs, form)


def family(type_: str) -> str | None:
    """The foundation a resource of this type goes to when many states use it. AWS and Azure type
    strings never collide (`service:type`, `hcloud:type`, `microsoft.*/type`, `*.googleapis.com/Type`, bare
    `Type` for Oracle), so one lookup covers them all."""
    return (
        _GLOBAL.get(type_.split(":")[0])
        or _SHARED.get(type_)
        or _AZ_SHARED.get(type_)
        or _GCP_SHARED.get(type_)
        or _OCI_SHARED.get(type_)
        or _HCLOUD_SHARED.get(type_)
        or _DO_SHARED.get(type_)
        or _CF_SHARED.get(type_)
        or _PVE_SHARED.get(type_)
        or _VSPHERE_SHARED.get(type_)
    )


def _google(type_: str) -> bool:
    return ".googleapis.com/" in type_


def _gcp_path(text: str) -> str | None:
    """`projects/...` of a Google self link or asset name: both name the same resource."""
    at = text.find("projects/")
    return text[at:] if at >= 0 and ("googleapis.com/" in text or at == 0) else None


def links(items: list[Item], docs: dict[str, Any]) -> dict[str, set[str]]:
    """Resource id to the ids it names in its own properties: ARNs, ids like subnet-0ab and
    Google self links."""
    index: dict[str, str] = {}
    for item in items:
        index[item.native_id] = item.id
        if item.native_id.startswith("/subscriptions/"):  # Azure ids ignore capitals
            index[item.native_id.lower()] = item.id
        short = item.native_id.rsplit("/", 1)[-1]
        if _CLOUD_ID.fullmatch(short):
            index[short] = item.id
        if _google(item.type) and (path := _gcp_path(item.native_id)):
            index[path] = item.id

    def walk(value: Any, found: set[str]) -> None:
        if isinstance(value, dict):
            for v in value.values():
                walk(v, found)
        elif isinstance(value, list):
            for v in value:
                walk(v, found)
        elif isinstance(value, str):
            for part in value.split(","):  # VPCZoneIdentifier lists subnets in one string
                if part[:15].lower() == "/subscriptions/":
                    part = part.lower()
                if part in index:
                    found.add(index[part])
                elif (path := _gcp_path(part)) in index:
                    found.add(index[path])

    out: dict[str, set[str]] = {}
    for item in items:
        found: set[str] = set()
        walk(docs.get(item.id), found)
        out[item.id] = found - {item.id}
    return out


def label(home: tuple, names: dict[str, str]) -> str:
    """A home in a sentence. `names` gives each environment's name."""
    if home[0] == "service":
        return "-".join(x for x in home[1:3] if x)
    if home[0] == "env":
        return names.get(home[1], "an environment")
    return f"foundation-{home[1]}"


def propose(
    items: list[Item],
    uses: dict[str, set[str]],
    fixed: dict[str, tuple],
    names: dict[str, str] | None = None,
    foundations: set[str] = frozenset(),
    yours: set[str] = frozenset(),
) -> dict[str, Placed]:
    """Where each resource goes. `fixed` (already in an environment, or placed by the user) never
    moves. `foundations` are the ("env", key) homes that are foundations; `yours` the keys of
    states the user changed and has not accepted, which take new resources like any proposal."""
    names = names or {}
    by_id = {i.id: i for i in items}
    items = sorted(items, key=lambda i: (i.name, i.id))
    used_by: dict[str, set[str]] = defaultdict(set)
    for user, targets in uses.items():
        for target in targets:
            used_by[target].add(user)
    out = {i: Placed(h, "Already there") for i, h in fixed.items() if i in by_id}

    def homes(ids) -> list[tuple]:
        """The states (never a foundation or a bucket) these resources sit in."""
        found = {out[i].home for i in ids if i in out}
        return sorted(
            (h for h in found if h[0] == "service" or (h[0] == "env" and h[1] not in foundations)),
            key=repr,
        )

    def shared(item: Item, among: list[tuple]) -> Placed:
        more = f" and {len(among) - 3} more" if len(among) > 3 else ""
        fam = family(item.type)
        region = item.region if fam == "network" and not _google(item.type) else None
        who = " and ".join(["{}"] * len(among[:3]))
        return _naming(("foundation", fam, region), f"Shared by {who}{more}", among[:3], names)

    # 1. the first signal homes a resource. AWS: its tags. Azure: its resource group (then tags).
    #    A global AWS resource with no service tag belongs to a foundation.
    for item in items:
        if item.id in out:
            continue
        if item.resource_group and _google(item.type):
            # Google: the project is the grouping, service/env labels refine it when present.
            # A global or multi-region one joins its state's region in step 8.
            region = item.region if _GCP_REGION.fullmatch(item.region or "") else None
            home = ("service", item.service or item.resource_group, item.environment, region)
            why = f"Project {item.resource_group}"
            why += f", label service={item.service}" if item.service else ""
            out[item.id] = Placed(home, why)
        elif item.resource_group and item.native_id.startswith("ocid1."):
            # Oracle: the compartment is the grouping, service/env tags refine it when present
            home = ("service", item.service or item.resource_group, item.environment, item.region)
            why = f"Compartment {item.resource_group}"
            why += f", tag service={item.service}" if item.service else ""
            out[item.id] = Placed(home, why)
        elif item.resource_group and item.type == "vsphere:vm":
            home = ("service", item.resource_group, item.environment, item.region)
            out[item.id] = Placed(home, f"Folder {item.resource_group}")
        elif item.resource_group and item.type not in _AZ_PLUMBING:
            # Azure: the resource group is the grouping, service/env tags refine it when present
            home = ("service", item.service or item.resource_group, item.environment, item.region)
            why = f"Resource group {item.resource_group}"
            why += f", tag service={item.service}" if item.service else ""
            out[item.id] = Placed(home, why)
        elif item.service:
            tags = f"service={item.service}"
            tags += f", env={item.environment}" if item.environment else ""
            home = ("service", item.service, item.environment, item.region)
            out[item.id] = Placed(home, f"Tag {tags}")
        elif fam := _GLOBAL.get(item.type.split(":")[0]):
            out[item.id] = Placed(("foundation", fam, None), "Global, no service tag")

    # 2. each VPC and its plumbing: one state's own, or a foundation
    parts: dict[str, list[Item]] = defaultdict(list)
    for item in items:
        if item.type == "ec2:vpc":
            parts[item.id].append(item)
        elif item.type in _PLUMBING:
            vpc = next((t for t in sorted(uses.get(item.id, ()))
                        if by_id[t].type == "ec2:vpc"), None)  # fmt: skip
            if vpc:
                parts[vpc].append(item)
    for vpc_id, members in parts.items():
        ids = {m.id for m in members}
        users = {u for i in ids for u in used_by[i]} - ids
        using = homes(users)
        vpc = by_id[vpc_id]
        own = out[vpc_id].home if vpc_id in out else None
        if own and own[0] != "service":  # in an environment or left out: its parts follow it
            bucket = own in (LEFT_OUT, NO_HOME)
            decided = None if bucket else Placed(own, f"Part of network {vpc.name}")
        else:
            others = [h for h in using if own is None or h[1:3] != own[1:3]]
            if len(using) > 1 or (own and others):
                everyone = sorted(set(using) | ({own} if own else set()), key=repr)
                decided = shared(vpc, everyone)
            elif own:
                decided = Placed(own, f"Part of network {vpc.name}")
            elif using:
                decided = _naming(using[0], "Only {} uses this network", using[:1], names)
            else:
                home = ("foundation", "network", vpc.region)
                decided = Placed(home, "A network no tagged resource uses", sure=False)
        if decided is None:
            continue
        for member in members:
            # a part's own tag wins; the VPC itself moves when others use it
            if member.id in fixed or (member.service and member.id != vpc_id):
                continue
            out[member.id] = decided

    # 3. the rest follows what it cannot live without, else what uses it
    waiting = [i for i in items if i.id not in out]
    while True:
        later = []
        for item in waiting:
            needs = homes(uses.get(item.id, ()))
            found = needs or homes(used_by[item.id])
            if not found:
                later.append(item)
            elif len(found) == 1:
                verb = "Needs a resource of" if needs else "Used only by"
                out[item.id] = _naming(found[0], verb + " {}", found[:1], names)
            elif family(item.type):
                out[item.id] = shared(item, found)
            else:
                # likelier first: the home most of its links go to (ties keep their order)
                linked = uses.get(item.id, ()) if needs else used_by[item.id]
                weight = Counter(out[i].home for i in linked if i in out)
                found.sort(key=lambda h: -weight[h])
                most = weight[found[0]] > weight[found[1]]
                form = "Fits " + " and ".join(["{}"] * len(found[:3]))
                form += "; most links go to {}" if most else ""
                refs = found[:3] + found[:1] if most else found[:3]
                out[item.id] = _naming(NO_HOME, form, refs, names, sure=False)
        if len(later) == len(waiting):
            break
        waiting = later

    # 4. network, identity and DNS that other states use too move to their foundation
    for item in items:
        placed = out.get(item.id)
        if item.id in fixed or not placed or placed.home[0] != "service" or not family(item.type):
            continue
        using = homes(used_by[item.id])
        if len(using) > 1 and any(h[1:3] != placed.home[1:3] for h in using):
            out[item.id] = shared(item, using)

    # 5. two states that use each other: what they share moves to a foundation
    edges: dict[tuple, set[str]] = defaultdict(set)
    for user, targets in uses.items():
        for target in targets:
            if user not in out or target not in out:
                continue
            a, b = out[user].home, out[target].home
            if a != b and a[0] == b[0] == "service":
                edges[a, b].add(target)
    for (a, b), targets in edges.items():
        if (b, a) not in edges:
            continue
        for target in targets:
            if family(by_id[target].type) and target not in fixed:
                out[target] = shared(by_id[target], sorted((a, b), key=repr))

    # 6. nothing links the rest
    for item in items:
        if item.id in out:
            continue
        if fam := family(item.type):
            region = item.region if fam == "network" and not _google(item.type) else None
            home = ("foundation", fam, region)
            out[item.id] = Placed(home, "Not linked to one service", sure=False)
        else:
            out[item.id] = Placed(NO_HOME, "No tag, and nothing links it to a service", sure=False)

    # 7. an environment takes nothing new on its own: what leads there waits for the user
    for item in items:
        home = out[item.id].home
        if home[0] == "env" and home[1] not in yours and item.id not in fixed:
            why = "Linked to {}, which is already an environment"
            out[item.id] = _naming(NO_HOME, why, [home], names, sure=False)

    # 8. a state prefers one region: global members join their service's biggest one
    sizes = Counter(p.home for p in out.values() if p.home[0] == "service" and p.home[3])
    for placed in out.values():
        if placed.home[0] == "service" and placed.home[3] is None:
            same = [h for h in sizes if h[1:3] == placed.home[1:3]]
            if same:
                placed.home = max(same, key=lambda h: (sizes[h], h[3]))
    return out


PARTS = {
    "Networking": "network",
    "Databases": "data",
    "Storage": "data",
    "Compute": "compute",
    "Containers": "compute",
    "Serverless": "compute",
}


def part(type_: str) -> str:
    """Which side of a split by type a resource goes to."""
    return PARTS.get(catalog.category(type_), "other")
