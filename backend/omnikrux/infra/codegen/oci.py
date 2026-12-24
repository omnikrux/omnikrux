"""Oracle Cloud: neutral definitions as oracle/oci resources. Every resource lives in a
compartment: an adopted one keeps its own, a new one takes the account's (the `scope` variable)."""

import hashlib
from dataclasses import fields

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident, is_cidr, slug, span
from omnikrux.infra.codegen.hcl import Ref

SOURCE, VERSION = "oracle/oci", "9.14.0"


def provider(region: str, scope) -> dict:
    return {"region": None if region in ("", "global") else region}


def _base(o: One) -> dict:
    # `_compartment` is set by render from the definition's scope
    return {"compartment_id": o.d["_compartment"], "freeform_tags": o.tags()}


def _zone(o: One) -> Ref:
    where = o.d["_compartment"]
    other = "" if isinstance(where, Ref) else f"_{hashlib.sha256(where.encode()).hexdigest()[:6]}"
    ref = o.data("oci_identity_availability_domains", {"compartment_id": where}, other)
    return Ref(f"{ref}.availability_domains[0].name")


def _subnet_refs(o: One, public: bool | None = None) -> list[Ref]:
    return [Ref(f"oci_core_subnet.{s}.id") for s in o.subnets(o.network(), public)]


def _vcn(network: dict | None) -> Ref | None:
    return Ref(f"oci_core_vcn.{ident(network['key'])}.id") if network else None


def _groups(o: One) -> list[Ref] | None:
    found = [
        Ref(f"oci_core_network_security_group.{ident(f['key'])}.id")
        for f in o.linked("firewall", "firewall")
    ]
    return found or None


def _flex(size: str | None) -> list[dict] | None:
    # shortcut: flexible shapes start at 1 OCPU and 8 GB, change with extras shape_config
    return [{"ocpus": 1, "memory_in_gbs": 8}] if size and size.endswith(".Flex") else None


def vm(o: One) -> None:
    subnets = _subnet_refs(o, bool(o.core.get("public_ip")))
    vnic = source = None
    if not o.adopted:
        vnic = [{"subnet_id": subnets[0] if subnets else None,
                 "assign_public_ip": bool(o.core.get("public_ip")),
                 "nsg_ids": _groups(o)}]  # fmt: skip
        source = [{"source_type": "image", "source_id": o.core.get("image"),
                   "boot_volume_size_in_gbs": o.core.get("disk_gb")}]  # fmt: skip
    o.resource("oci_core_instance", _base(o) | {
        "display_name": o.new(o.name()),
        "availability_domain": None if o.adopted else _zone(o),
        "shape": o.core.get("size"),
        "shape_config": o.new(_flex(o.core.get("size"))),
        "create_vnic_details": vnic,
        "source_details": source,
    }, extras=True)  # fmt: skip


_VPUS = {"lower_cost": 0, "balanced": 10, "higher_performance": 20}


def disk(o: One) -> None:
    kind = o.core.get("disk_type")
    ref = o.resource("oci_core_volume", _base(o) | {
        "display_name": o.new(o.name()),
        "availability_domain": None if o.adopted else _zone(o),
        "size_in_gbs": o.core.get("size_gb"),
        "vpus_per_gb": _VPUS.get(kind),
    }, extras=True)  # fmt: skip
    vm_ = o.one("attach", "vm")
    if vm_:
        o.resource("oci_core_volume_attachment", {
            "attachment_type": "paravirtualized",
            "instance_id": Ref(f"oci_core_instance.{ident(vm_['key'])}.id"),
            "volume_id": Ref(f"{ref}.id"),
        })  # fmt: skip


def network(o: One) -> None:
    cidr = o.core.get("cidr")
    vcn = o.resource("oci_core_vcn", _base(o) | {
        "display_name": o.new(o.name()),
        "cidr_blocks": [cidr] if cidr else None,
    }, extras=True)  # fmt: skip
    subnets = o.core.get("subnets") or []
    table = None
    if any(s.get("public") for s in subnets):
        gateway = o.resource("oci_core_internet_gateway", _base(o) | {
            "vcn_id": Ref(f"{vcn}.id"), "display_name": o.name(suffix="gateway"),
        })  # fmt: skip
        table = o.resource("oci_core_route_table", _base(o) | {
            "vcn_id": Ref(f"{vcn}.id"),
            "display_name": o.name(suffix="public"),
            "route_rules": [{"destination": "0.0.0.0/0", "destination_type": "CIDR_BLOCK",
                             "network_entity_id": Ref(f"{gateway}.id")}],
        })  # fmt: skip
    for s in subnets:
        o.resource("oci_core_subnet", _base(o) | {
            "vcn_id": Ref(f"{vcn}.id"),
            "display_name": o.name(suffix=s.get("name")),
            "cidr_block": s.get("cidr"),
            "availability_domain": s.get("zone") or None,
            "prohibit_public_ip_on_vnic": not s.get("public"),
            "route_table_id": Ref(f"{table}.id") if s.get("public") else None,
        }, suffix=s.get("name"))  # fmt: skip


_PROTOCOL = {"tcp": "6", "udp": "17", "icmp": "1", "all": "all"}


def firewall(o: One) -> None:
    network_ = o.network()
    group = o.resource("oci_core_network_security_group", _base(o) | {
        "vcn_id": _vcn(network_),
        "display_name": o.new(o.name()),
    }, extras=True)  # fmt: skip
    for i, r in enumerate(o.core.get("rules") or []):
        out = r.get("direction") == "out"
        peer = r.get("peer") or ""
        peer_type = "CIDR_BLOCK"
        target = o.peer(peer)
        if target:
            kind, other = target
            if kind == "network":
                peer = (other.get("core") or {}).get("cidr")
            elif kind == "firewall":
                peer = Ref(f"oci_core_network_security_group.{ident(other['key'])}.id")
                peer_type = "NETWORK_SECURITY_GROUP"
            else:
                raise Broken(f"{o.key}: a rule can only name a firewall or a network")
        elif peer.startswith("ocid1.networksecuritygroup."):
            peer_type = "NETWORK_SECURITY_GROUP"
        elif not is_cidr(peer):
            raise Broken(f"{o.key}: nothing here is called {peer}")
        side = "destination" if out else "source"
        data = {
            "network_security_group_id": Ref(f"{group}.id"),
            "direction": "EGRESS" if out else "INGRESS",
            "protocol": _PROTOCOL.get(r.get("protocol")),
            side: peer,
            f"{side}_type": peer_type,
        }
        ports = span(r.get("ports"))
        if ports:
            data[f"{r.get('protocol')}_options"] = [
                {"destination_port_range": [{"min": ports[0], "max": ports[1]}]}
            ]
        o.resource("oci_core_network_security_group_security_rule", data, suffix=str(i + 1))


def database(o: One) -> None:
    subnets = _subnet_refs(o, False)
    subnet = subnets[0] if subnets else None
    version = o.core.get("version")
    days = o.core.get("backups_days")
    if o.core.get("engine") == "mysql":
        o.resource("oci_mysql_mysql_db_system", _base(o) | {
            "display_name": o.new(o.name()),
            "availability_domain": None if o.adopted else _zone(o),
            "subnet_id": subnet,
            "shape_name": o.core.get("size"),
            "mysql_version": version,
            "data_storage_size_in_gb": o.core.get("storage_gb"),
            "backup_policy": [{"is_enabled": days > 0, "retention_in_days": days or None}]
            if days is not None else None,
            "admin_username": o.new("omnikrux"),
            "admin_password": None if o.adopted else o.password(),
            "deletion_policy": o.new([{"final_backup": "REQUIRE_FINAL_BACKUP",
                                       "automatic_backup_retention": "RETAIN",
                                       "is_delete_protected": False}]),
        }, extras=True)  # fmt: skip
        return
    # `size` is the shape; storage grows by itself, so `storage_gb` needs nothing
    o.resource("oci_psql_db_system", _base(o) | {
        "display_name": o.new(o.name()),
        "db_version": version,
        "shape": o.core.get("size"),
        "instance_ocpu_count": 2,
        "instance_memory_size_in_gbs": 32,
        "network_details": [{"subnet_id": subnet}],
        "storage_details": [{"system_type": "OCI_OPTIMIZED_STORAGE",
                             "is_regionally_durable": True}],
        "credentials": None if o.adopted else [{
            "username": "omnikrux",
            "password_details": [{"password_type": "PLAIN_TEXT", "password": o.password()}],
        }],
        "management_policy": [{"backup_policy": [{"kind": "DAILY", "backup_start": "02:00",
                                                  "retention_days": days}]}]
        if days else None,
    }, extras=True)  # fmt: skip


def _namespace(o: One) -> Ref:
    ref = o.data("oci_objectstorage_namespace", {})  # one per tenancy
    return Ref(f"{ref}.namespace")


def bucket(o: One) -> None:
    public, versioning = o.core.get("public"), o.core.get("versioning")
    # Oracle always encrypts at rest, so `encryption` needs nothing
    o.resource("oci_objectstorage_bucket", _base(o) | {
        "namespace": _namespace(o),
        "name": o.new(o.name()),
        "access_type": None if public is None else "ObjectRead" if public else "NoPublicAccess",
        "versioning": None if versioning is None else "Enabled" if versioning else "Disabled",
    }, extras=True)  # fmt: skip


def dns_zone(o: One) -> None:
    domain = o.core.get("domain")
    zone = o.resource("oci_dns_zone", _base(o) | {
        "name": domain, "zone_type": "PRIMARY",
    }, extras=True)  # fmt: skip
    for r in o.core.get("records") or []:
        name = r.get("name")
        full = domain if name in (None, "", "@") else f"{name}.{domain}"
        items = []
        for v in r.get("values") or []:
            target = o.doc.defs.get(v)
            if target is not None and target.get("type") == "load_balancer":
                v = Ref(
                    f"oci_load_balancer_load_balancer.{ident(v)}.ip_address_details[0].ip_address"
                )
            items.append({"domain": full, "rtype": r.get("type"), "ttl": r.get("ttl"), "rdata": v})
        o.resource("oci_dns_rrset", {
            "zone_name_or_id": Ref(f"{zone}.id"),
            "domain": full,
            "rtype": r.get("type"),
            "items": items,
        }, suffix=o.record_suffix(f"{name or 'root'}_{r.get('type')}"))  # fmt: skip


def load_balancer(o: One) -> None:
    http = o.core.get("scheme") == "http"
    subnets = _subnet_refs(o, True)
    lb = o.resource("oci_load_balancer_load_balancer", _base(o) | {
        "display_name": o.new(o.name()),
        "shape": o.new("flexible"),
        "shape_details": None if o.adopted else [
            {"minimum_bandwidth_in_mbps": 10, "maximum_bandwidth_in_mbps": 10}],
        "subnet_ids": subnets[:1] or None,
        "network_security_group_ids": _groups(o),
    }, extras=True)  # fmt: skip
    for listener in o.core.get("listeners") or []:
        port = listener.get("port")
        # TLS ends at the load balancer: the machines answer plain HTTP on 80
        behind = 80 if listener.get("certificate_key") else port
        backends = o.resource("oci_load_balancer_backend_set", {
            "load_balancer_id": Ref(f"{lb}.id"),
            "name": f"port-{port}",
            "policy": "ROUND_ROBIN",
            "health_checker": [{"protocol": "TCP", "port": behind}],
        }, suffix=str(port))  # fmt: skip
        for target in o.linked("target", "vm"):
            o.resource("oci_load_balancer_backend", {
                "load_balancer_id": Ref(f"{lb}.id"),
                "backendset_name": Ref(f"{backends}.name"),
                "ip_address": Ref(f"oci_core_instance.{ident(target['key'])}.private_ip"),
                "port": behind,
            }, suffix=f"{port}_{target['key']}")  # fmt: skip
        certificate = listener.get("certificate_key")
        ssl = None
        if certificate:
            if (o.doc.defs.get(certificate) or {}).get("type") != "certificate":
                raise Broken(f"{o.key}: no certificate is called {certificate}")
            ref = f"oci_certificates_management_certificate.{ident(certificate)}.id"
            ssl = [{"certificate_ids": [Ref(ref)], "verify_peer_certificate": False}]
        o.resource("oci_load_balancer_listener", {
            "load_balancer_id": Ref(f"{lb}.id"),
            "name": f"port-{port}",
            "default_backend_set_name": Ref(f"{backends}.name"),
            "port": port,
            "protocol": "HTTP" if http else "TCP",
            "ssl_configuration": ssl,
        }, suffix=str(port))  # fmt: skip


def certificate(o: One) -> None:
    domains = o.core.get("domains") or []
    authority = o.extras.pop("issuer_certificate_authority_id", None)
    first = domains[0] if domains else None
    o.resource("oci_certificates_management_certificate", _base(o) | {
        "name": o.new(slug(o.name())),
        "certificate_config": None if o.adopted else [{
            "config_type": "ISSUED_BY_INTERNAL_CA",
            "certificate_profile_type": "TLS_SERVER",
            "issuer_certificate_authority_id": authority,
            "subject": [{"common_name": first}],
            "subject_alternative_names": [{"type": "DNS", "value": d} for d in domains],
        }],
    }, extras=True)  # fmt: skip


def kubernetes(o: One) -> None:
    network_ = o.network()
    subnets = _subnet_refs(o)
    version = o.core.get("version")
    version = f"v{version.removeprefix('v')}" if version else None
    # shortcut: the node image is typed in extras, read the OKE image list when screens offer it
    image = o.extras.pop("node_image_id", None)
    cluster = o.resource("oci_containerengine_cluster", _base(o) | {
        "name": o.new(o.name()),
        "vcn_id": _vcn(network_),
        "kubernetes_version": version,
        "endpoint_config": [{"subnet_id": subnets[0]}] if subnets else None,
    }, extras=True)  # fmt: skip
    # shortcut: a pool stays at `min` nodes, Oracle autoscaling is a cluster add-on
    for p in o.core.get("node_pools") or []:
        o.resource("oci_containerengine_node_pool", _base(o) | {
            "cluster_id": Ref(f"{cluster}.id"),
            "name": p.get("name"),
            "kubernetes_version": version,
            "node_shape": p.get("size"),
            "node_shape_config": _flex(p.get("size")),
            "node_source_details": [{"source_type": "IMAGE", "image_id": image}] if image else None,
            "node_config_details": [{
                "size": p.get("min"),
                "placement_configs": [{"availability_domain": _zone(o),
                                       "subnet_id": subnets[0] if subnets else None}],
            }],
        }, suffix=p.get("name"))  # fmt: skip


TYPES = {
    f.__name__: f
    for f in (vm, disk, network, firewall, database, bucket, dns_zone, load_balancer,
              certificate, kubernetes)
}  # fmt: skip


def import_id(type_: str, native_id: str) -> str:
    return native_id  # the OCID; buckets are handled by render (they import by name)


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    """Nothing to set for the real Oracle Cloud.
    shortcut: no local Oracle emulator is wired to the oci provider, so an override of what a plan
    reads is refused instead of sending the login to the real cloud; set the provider's endpoint
    settings when one is chosen."""
    changed = [f.name for f in fields(endpoints)
               if f.name.startswith("oci_") and getattr(endpoints, f.name) != f.default]  # fmt: skip
    if changed:
        raise ValueError("Write the code can't point Oracle Cloud at a fake endpoint yet.")
    return {}
