"""Hetzner Cloud: neutral definitions as hetznercloud/hcloud resources. The API token reaches the
provider as HCLOUD_TOKEN, so no block ever names it."""

import re
from dataclasses import fields

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident, is_cidr
from omnikrux.infra.codegen.hcl import Ref

SOURCE, VERSION = "hetznercloud/hcloud", "1.70.2"
_ZONES = {"nbg1": "eu-central", "fsn1": "eu-central", "hel1": "eu-central", "ash": "us-east",
          "hil": "us-west", "sin": "ap-southeast"}  # fmt: skip


def provider(region: str, scope) -> dict:
    return {}  # a project is the token's own, and every resource names its location


def _where(o: One) -> str | None:
    return None if o.region in ("", "global") else o.region


def _id(kind: str, definition: dict) -> Ref:
    return Ref(f"{kind}.{ident(definition['key'])}.id")


def _walls(o: One) -> list[Ref] | None:
    return [_id("hcloud_firewall", f) for f in o.linked("firewall", "firewall")] or None


def _after_subnets(network: dict) -> list[Ref] | None:
    """Hetzner refuses to join a network that has no subnet yet."""
    return [
        Ref(
            f"hcloud_network_subnet.{ident(network['key'])}__{re.sub(r'[^A-Za-z0-9_]', '_', str(s.get('name')))}"
        )
        for s in (network.get("core") or {}).get("subnets") or []
    ] or None


def vm(o: One) -> None:
    network = o.network()
    public = o.core.get("public_ip")
    o.resource("hcloud_server", {
        "name": o.new(o.name()),
        "server_type": o.core.get("size"),
        "image": o.new(o.core.get("image")),
        "location": o.new(_where(o)),
        "labels": o.tags(),
        "firewall_ids": _walls(o),
        "public_net": None if o.adopted or public is not False
        else [{"ipv4_enabled": False, "ipv6_enabled": False}],
        "network": [{"network_id": _id("hcloud_network", network)}]
        if network and not o.adopted else None,
        "depends_on": _after_subnets(network) if network and not o.adopted else None,
    }, extras=True, ignore=("ssh_keys", "user_data"),
        keep=("image", "location", "public_net", "network", "firewall_ids",
              "placement_group_id"))  # fmt: skip


def disk(o: One) -> None:
    server = o.one("attach", "vm")
    o.resource("hcloud_volume", {
        "name": o.new(o.name()),
        "size": o.core.get("size_gb"),
        "format": o.core.get("disk_type"),
        # a volume attached at creation takes its server's location
        "location": None if server or o.adopted else _where(o),
        "server_id": _id("hcloud_server", server) if server else None,
        "labels": o.tags(),
    }, extras=True, keep=("format", "location", "server_id"))  # fmt: skip


def network(o: One) -> None:
    ref = o.resource("hcloud_network", {
        "name": o.new(o.name()),
        "ip_range": o.core.get("cidr"),
        "labels": o.tags(),
    }, extras=True)  # fmt: skip
    for s in o.core.get("subnets") or []:
        o.resource("hcloud_network_subnet", {
            "network_id": Ref(f"{ref}.id"),
            "type": "cloud",
            "network_zone": s.get("zone") or _ZONES.get(o.region, "eu-central"),
            "ip_range": s.get("cidr"),
        }, suffix=s.get("name"))  # fmt: skip


def firewall(o: One) -> None:
    # Hetzner has one rule with many addresses where the neutral form has one rule each
    grouped: dict[tuple[bool, str, str], list] = {}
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
        protocol = r.get("protocol")
        port = (r.get("ports") or "any") if protocol in ("tcp", "udp") else ""
        grouped.setdefault((r.get("direction") == "out", protocol, port), []).append(peer)
    rules = [
        {
            "direction": "out" if out else "in",
            "protocol": protocol,
            "port": port or None,
            "destination_ips" if out else "source_ips": peers,
        }
        for (out, protocol, port), peers in grouped.items()
    ]
    o.resource("hcloud_firewall", {
        "name": o.new(o.name()),
        "labels": o.tags(),
        "rule": rules or None,
    }, extras=True, keep=("apply_to",))  # fmt: skip


def load_balancer(o: One) -> None:
    ref = o.resource("hcloud_load_balancer", {
        "name": o.new(o.name()),
        "load_balancer_type": o.new("lb11"),
        "location": o.new(_where(o)),
        "labels": o.tags(),
    }, extras=True, keep=("location", "load_balancer_type", "algorithm"))  # fmt: skip
    for x in o.core.get("listeners") or []:
        protocol = str(x.get("protocol")).lower()
        certificate = o.doc.defs.get(x.get("certificate_key"))
        if x.get("certificate_key") and certificate is None:
            raise Broken(f"{o.key}: nothing here is called {x['certificate_key']}")
        o.resource("hcloud_load_balancer_service", {
            "load_balancer_id": Ref(f"{ref}.id"),
            "protocol": protocol,
            "listen_port": x.get("port"),
            "destination_port": 80 if protocol == "https" else x.get("port"),
            "http": [{"certificates": [_id("hcloud_managed_certificate", certificate)]}]
            if certificate else None,
        }, suffix=str(x.get("port")))  # fmt: skip
    network = o.network()
    if network:
        o.resource("hcloud_load_balancer_network", {
            "load_balancer_id": Ref(f"{ref}.id"), "network_id": _id("hcloud_network", network),
            "depends_on": _after_subnets(network),
        })  # fmt: skip
    for server in o.linked("target", "vm"):
        o.resource("hcloud_load_balancer_target", {
            "load_balancer_id": Ref(f"{ref}.id"), "type": "server",
            "server_id": _id("hcloud_server", server),
        }, suffix=ident(server["key"]))  # fmt: skip


def certificate(o: One) -> None:
    o.resource("hcloud_managed_certificate", {
        "name": o.new(o.name()),
        "domain_names": o.core.get("domains"),
        "labels": o.tags(),
    }, extras=True)  # fmt: skip


TYPES = {f.__name__: f for f in (vm, disk, network, firewall, load_balancer, certificate)}


def import_id(type_: str, native: str) -> str:
    """The scan's `servers/42` as the provider imports it: the number; a subnet, service or
    target by its parent's number and what it is."""
    parts = native.split("/", 3)
    if len(parts) == 2:
        return parts[1]
    parent, kind = parts[1], parts[2]
    if kind == "subnets":
        return f"{parent}-{native.split('/subnets/', 1)[1]}"
    if kind == "services":
        return f"{parent}__{parts[3]}"
    return f"{parent}__{parts[3].replace('/', '__', 1)}"  # targets/<type>/<which>


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    """HCLOUD_ENDPOINT for a fake Cloud API; nothing for the real one."""
    for f in fields(endpoints):
        if f.name == "hetzner_api" and endpoints.hetzner_api != f.default:
            return {"HCLOUD_ENDPOINT": endpoints.hetzner_api}
    return {}
