"""Proxmox VE: neutral definitions as bpg/proxmox resources. The server's address and the API token
reach the provider as PROXMOX_VE_ENDPOINT and PROXMOX_VE_API_TOKEN, so no block ever names them.
A definition's region is the node. Build only creates: what exists is taken over by Split and
Write the code, whose text keeps every argument as the server has it (check.py refuses adoption)."""

import hashlib
import re

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident, is_cidr
from omnikrux.infra.codegen.hcl import Ref

SOURCE, VERSION = "bpg/proxmox", "0.124.0"
SIZE = re.compile(r"([1-9]\d{0,2})x([1-9]\d{0,3})")  # cores x GiB of memory
_BRIDGE = "vmbr0"  # what a new Proxmox install calls its first bridge


def provider(region: str, scope) -> dict:
    return {}


def _short(text: str) -> str:
    """An SDN id: eight letters and digits, so a long name can't collide."""
    return "v" + hashlib.sha256(text.encode()).hexdigest()[:7]


def _tags(o: One) -> list[str] | None:
    """Proxmox tags are single words, kept sorted by the server."""
    tags = o.tags()
    return sorted(f"{k}-{v}" for k, v in tags.items()) if tags else None


def _data_disks(o: One) -> list[dict]:
    """A disk lives inside its VM, so the disks attached here are blocks of this resource."""
    mine = [
        d
        for d in o.doc.defs.values()
        if d.get("type") == "disk"
        and any(x.get("kind") == "attach" and x.get("to") == o.key for x in d.get("links") or [])
    ]
    return [
        {
            "interface": f"scsi{number}",
            "size": (d.get("core") or {}).get("size_gb"),
            "file_format": (d.get("core") or {}).get("disk_type"),
        }
        for number, d in enumerate(sorted(mine, key=lambda d: d["key"]), 1)
    ]


def vm(o: One) -> None:
    size = SIZE.fullmatch(str(o.core.get("size")))
    if not size:
        raise Broken(f"{o.key}: give the size as cores x GiB, such as 2x4")
    image = str(o.core.get("image"))
    template = int(image) if image.isdigit() else None
    disk_gb = o.core.get("disk_gb")
    disks = []
    if template is None or disk_gb:
        disks.append({"interface": "scsi0", "size": disk_gb,
                      "file_id": None if template is not None else image})  # fmt: skip
    disks += _data_disks(o)
    network = o.network()
    walls = o.linked("firewall", "firewall")
    bridge = Ref(f"proxmox_sdn_vnet.{ident(network['key'])}.id") if network else _BRIDGE
    ref = o.resource("proxmox_virtual_environment_vm", {
        "name": o.name(),
        "node_name": o.region,
        "tags": _tags(o),
        "clone": [{"vm_id": template}] if template is not None else None,
        "cpu": [{"cores": int(size[1])}],
        "memory": [{"dedicated": int(size[2]) * 1024}],
        "disk": disks or None,
        "network_device": [{"bridge": bridge, "firewall": True if walls else None}],
        "depends_on": [Ref(f"proxmox_sdn_applier.{ident(network['key'])}__apply")]
        if network else None,
    }, extras=True)  # fmt: skip
    if walls:
        guest = {"node_name": o.region, "vm_id": Ref(f"{ref}.vm_id")}
        o.resource("proxmox_virtual_environment_firewall_rules", guest | {
            "rule": [
                {"security_group": Ref(
                    f"proxmox_virtual_environment_cluster_firewall_security_group."
                    f"{ident(wall['key'])}.name")}
                for wall in walls
            ],
        }, suffix="firewall")  # fmt: skip
        o.resource("proxmox_virtual_environment_firewall_options", guest | {"enabled": True},
                   suffix="firewall")  # fmt: skip


def disk(o: One) -> None:
    if not o.one("attach", "vm"):
        raise Broken(f"{o.key}: a Proxmox disk lives inside a VM, attach it to one")


def network(o: One) -> None:
    short = _short(o.name())
    zone = o.extras.get("zone")
    removed = f"proxmox_sdn_applier.{o.n}__removed"
    # SDN changes wait until applied: one applier after the changes, one that applies a removal
    o.resource("proxmox_sdn_applier", {"on_create": False}, suffix="removed")
    if not zone:
        o.resource("proxmox_sdn_zone_simple", {"id": short, "depends_on": [Ref(removed)]})
    ref = o.resource("proxmox_sdn_vnet", {
        "id": short,
        "zone": zone or Ref(f"proxmox_sdn_zone_simple.{o.n}.id"),
        "alias": o.name(),
        "depends_on": [Ref(removed)],
    }, extras=True)  # fmt: skip
    changed = [ref]
    listed = o.core.get("subnets") or [{"name": "main", "cidr": o.core.get("cidr")}]
    for s in listed:
        changed.append(o.resource("proxmox_sdn_subnet", {
            "vnet": Ref(f"{ref}.id"), "cidr": s.get("cidr"),
        }, suffix=s.get("name")))  # fmt: skip
    after = Ref(f"[{', '.join(changed)}]")
    o.resource("proxmox_sdn_applier", {
        "depends_on": after, "lifecycle": [{"replace_triggered_by": after}],
    }, suffix="apply")  # fmt: skip


def firewall(o: One) -> None:
    rules = []
    for r in o.core.get("rules") or []:
        peer = r.get("peer") or ""
        target = o.peer(peer)
        if target:
            kind, other = target
            if kind != "network":
                raise Broken(f"{o.key}: a rule can only name a network")
            peer = (other.get("core") or {}).get("cidr")
        elif not is_cidr(peer):
            raise Broken(f"{o.key}: nothing here is called {peer}")
        out = r.get("direction") == "out"
        protocol = r.get("protocol")
        rules.append({
            "type": "out" if out else "in",
            "action": "DROP" if r.get("action") == "deny" else "ACCEPT",
            "proto": None if protocol == "all" else protocol,
            "dport": str(r["ports"]).replace("-", ":") if r.get("ports") else None,
            "dest" if out else "source": peer,
        })  # fmt: skip
    o.resource("proxmox_virtual_environment_cluster_firewall_security_group", {
        "name": o.name(18),  # the longest Proxmox takes
        "rule": rules or None,
    }, extras=True)  # fmt: skip


TYPES = {f.__name__: f for f in (vm, disk, network, firewall)}


def import_id(type_: str, native: str) -> str:
    return native  # never used: Build does not adopt Proxmox resources


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    return {}  # the endpoint is the account's own; a fake is just another address
