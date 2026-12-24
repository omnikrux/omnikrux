"""DigitalOcean: neutral definitions as digitalocean/digitalocean resources. The token and the
optional Spaces keys reach the provider in its environment variables, so no block ever names
them."""

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident, is_cidr
from omnikrux.infra.codegen.hcl import Ref

SOURCE, VERSION = "digitalocean/digitalocean", "2.109.0"
_ENGINES = {"postgres": "pg", "mysql": "mysql"}


def provider(region: str, scope) -> dict:
    return {}  # a team is the token's own, and every resource names its region


def _where(o: One) -> str | None:
    return None if o.region in ("", "global") else o.region


def _id(kind: str, definition: dict, attribute: str = "id") -> Ref:
    return Ref(f"{kind}.{ident(definition['key'])}.{attribute}")


def _tags(o: One) -> list[str] | None:
    """DigitalOcean tags are plain words, so a pair is written `service:shop`."""
    tags = o.tags()
    return None if tags is None else [f"{k}:{v}" for k, v in tags.items()]


def _vpc(o: One) -> Ref | None:
    network = o.network()
    return _id("digitalocean_vpc", network) if network and not o.adopted else None


def vm(o: One) -> None:
    for wall in o.linked("firewall", "firewall"):
        if o.adopted:  # the firewall's own list is kept, so the link would not apply
            raise Broken(f"{o.key}: add this droplet to {wall['key']} in DigitalOcean first")
    o.resource("digitalocean_droplet", {
        "name": o.new(o.name()),
        "size": o.core.get("size"),
        "image": o.new(o.core.get("image")),  # an adopted one: extras, never changed
        "region": _where(o),
        "vpc_uuid": _vpc(o),
        "tags": _tags(o),
    }, extras=True, ignore=("ssh_keys", "user_data", *(["image"] if o.adopted else [])),
        keep=("vpc_uuid", "tags"))  # fmt: skip


def disk(o: One) -> None:
    ref = o.resource("digitalocean_volume", {
        "name": o.new(o.name()),
        "region": _where(o),
        "size": o.core.get("size_gb"),
        "initial_filesystem_type": o.new(o.core.get("disk_type")),
        "tags": _tags(o),
    }, extras=True, keep=("initial_filesystem_type", "tags"))  # fmt: skip
    server = o.one("attach", "vm")
    if server and not o.adopted:  # an attachment cannot be imported
        o.resource("digitalocean_volume_attachment", {
            "droplet_id": _id("digitalocean_droplet", server),
            "volume_id": Ref(f"{ref}.id"),
        })  # fmt: skip


def network(o: One) -> None:
    o.resource("digitalocean_vpc", {
        "name": o.new(o.name()),
        "region": _where(o),
        "ip_range": o.core.get("cidr"),
    }, extras=True)  # fmt: skip


def firewall(o: One) -> None:
    rules: dict[str, list[dict]] = {"inbound_rule": [], "outbound_rule": []}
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
        port = (r.get("ports") or "1-65535") if protocol in ("tcp", "udp") else ""
        grouped.setdefault((r.get("direction") == "out", protocol, port), []).append(peer)
    for (out, protocol, port), peers in grouped.items():
        rules["outbound_rule" if out else "inbound_rule"].append({
            "protocol": protocol,
            "port_range": port or None,
            "destination_addresses" if out else "source_addresses": peers,
        })  # fmt: skip
    # DigitalOcean puts the droplets on the firewall, not the firewall on the droplet
    droplets = [
        _id("digitalocean_droplet", d)
        for d in o.doc.defs.values()
        if d.get("type") == "vm"
        and any(x.get("kind") == "firewall" and x.get("to") == o.key for x in d.get("links") or [])
    ]
    o.resource("digitalocean_firewall", {
        "name": o.new(o.name()),
        "droplet_ids": None if o.adopted else droplets or None,
        # no tags of our own: here they pick the droplets a firewall covers
        **{name: listed or None for name, listed in rules.items()},
    }, extras=True, keep=("droplet_ids", "tags", "inbound_rule", "outbound_rule"))  # fmt: skip


def database(o: One) -> None:
    if o.linked("firewall", "firewall"):
        raise Broken(f"{o.key}: a DigitalOcean firewall covers droplets only")
    size = o.core.get("storage_gb")
    ref = o.resource("digitalocean_database_cluster", {
        "name": o.new(o.name()),
        "engine": _ENGINES.get(o.core.get("engine")),
        "version": o.core.get("version"),
        "size": o.core.get("size"),
        "region": _where(o),
        "node_count": o.new(1),
        "storage_size_mib": str(size * 1024) if size else None,
        "private_network_uuid": _vpc(o),
        "tags": _tags(o),
    }, extras=True, keep=("node_count", "private_network_uuid", "tags",
                          "storage_size_mib"))  # fmt: skip
    # without trusted sources the whole internet may try the password
    network = o.network()
    if network and not o.adopted and not o.core.get("public"):
        o.resource("digitalocean_database_firewall", {
            "cluster_id": Ref(f"{ref}.id"),
            "rule": [{"type": "ip_addr", "value": _id("digitalocean_vpc", network, "ip_range")}],
        })  # fmt: skip


def bucket(o: One) -> None:
    public, versioning = o.core.get("public"), o.core.get("versioning")
    o.resource("digitalocean_spaces_bucket", {
        "name": o.new(o.name()),
        "region": _where(o),
        "acl": o.new("private") if public is None else "public-read" if public else "private",
        "versioning": None if versioning is None else [{"enabled": versioning}],
    }, extras=True, keep=("acl",))  # fmt: skip


def dns_zone(o: One) -> None:
    ref = o.resource("digitalocean_domain", {"name": o.core.get("domain")}, extras=True)
    if o.adopted:  # its records are in DigitalOcean already
        return
    for r in o.core.get("records") or []:
        name = r.get("name") or "@"
        for index, value in enumerate(r.get("values") or []):
            priority = None
            if r["type"] == "MX" and " " in str(value):
                priority, value = str(value).split(" ", 1)
                if not priority.isdigit():
                    raise Broken(f"{o.key}: an MX value is a priority and a host, as 10 mx.")
                priority = int(priority)
            o.resource("digitalocean_record", {
                "domain": Ref(f"{ref}.id"),
                "type": r["type"],
                "name": name,
                "value": value,
                "ttl": r.get("ttl"),
                "priority": priority,
            }, suffix=o.record_suffix(f"{name}_{r['type']}_{index}"))  # fmt: skip


def load_balancer(o: One) -> None:
    rules = []
    for x in o.core.get("listeners") or []:
        protocol = str(x.get("protocol")).lower()
        certificate = o.doc.defs.get(x.get("certificate_key"))
        if x.get("certificate_key") and certificate is None:
            raise Broken(f"{o.key}: nothing here is called {x['certificate_key']}")
        target = "http" if protocol == "https" else protocol
        rules.append({
            "entry_protocol": protocol,
            "entry_port": x.get("port"),
            "target_protocol": target,
            "target_port": 80 if protocol == "https" else x.get("port"),
            "certificate_name": _id("digitalocean_certificate", certificate, "name")
            if certificate else None,
        })  # fmt: skip
    droplets = [_id("digitalocean_droplet", d) for d in o.linked("target", "vm")]
    o.resource("digitalocean_loadbalancer", {
        "name": o.new(o.name()),
        "region": _where(o),
        "size_unit": o.new(1),
        "vpc_uuid": _vpc(o),
        "droplet_ids": None if o.adopted else droplets or None,
        "forwarding_rule": rules or None,
    }, extras=True, keep=("size_unit", "vpc_uuid", "droplet_ids", "forwarding_rule"))  # fmt: skip


def certificate(o: One) -> None:
    o.resource("digitalocean_certificate", {
        "name": o.new(o.name()),
        "type": o.new("lets_encrypt"),
        "domains": o.core.get("domains"),
    }, extras=True, keep=("type",))  # fmt: skip


def _pool(pool: dict) -> dict:
    low, high = pool.get("min"), pool.get("max")
    sized = (
        {"node_count": low} if low == high
        else {"auto_scale": True, "min_nodes": low, "max_nodes": high}
    )  # fmt: skip
    return {"name": pool.get("name"), "size": pool.get("size"), **sized}


def kubernetes(o: One) -> None:
    pools = o.core.get("node_pools") or []
    ref = o.resource("digitalocean_kubernetes_cluster", {
        "name": o.new(o.name()),
        "region": _where(o),
        "version": o.core.get("version"),
        "vpc_uuid": _vpc(o),
        "tags": _tags(o),
        "node_pool": [_pool(pools[0])] if pools else None,
    }, extras=True, keep=("vpc_uuid", "tags", "node_pool"))  # fmt: skip
    # shortcut: an adopted cluster writes its first pool only, other pools can't be imported here
    for pool in [] if o.adopted else pools[1:]:
        o.resource("digitalocean_kubernetes_node_pool",
                   {"cluster_id": Ref(f"{ref}.id"), **_pool(pool)},
                   suffix=pool.get("name"))  # fmt: skip


TYPES = {
    f.__name__: f
    for f in (
        vm,
        disk,
        network,
        firewall,
        database,
        bucket,
        dns_zone,
        load_balancer,
        certificate,
        kubernetes,
    )
}


def import_id(type_: str, native: str) -> str:
    """The scan's `droplets/42` as the provider imports it: the number or name; a record and a
    bucket by two parts."""
    parts = native.split("/")
    if parts[0] == "buckets":
        return f"{parts[1]},{parts[2]}"
    if parts[0] == "domains" and len(parts) == 4:
        return f"{parts[1]},{parts[3]}"
    return parts[-1]


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    """Where a fake API and fake Spaces are; nothing for the real ones."""
    env = {}
    if endpoints.digitalocean_api != CloudEndpoints.digitalocean_api:
        env["DIGITALOCEAN_API_URL"] = endpoints.digitalocean_api.removesuffix("/v2")
    if endpoints.digitalocean_spaces != CloudEndpoints.digitalocean_spaces:
        env["SPACES_ENDPOINT_URL"] = endpoints.digitalocean_spaces.replace(
            "{region}", "{{.Region}}"
        )
    return env
