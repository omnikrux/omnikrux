"""Google Cloud: neutral definitions as hashicorp/google resources."""

import re
from dataclasses import fields

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident, is_cidr, slug, span
from omnikrux.infra.codegen.hcl import Ref

SOURCE, VERSION = "hashicorp/google", "8.12.0"
API = "https://www.googleapis.com/compute/v1"  # how the provider writes a self link
_PLANNED = ("gcp_oauth", "gcp_compute", "gcp_sql", "gcp_storage", "gcp_container", "gcp_dns")


def split(region: str) -> tuple[str, str]:
    """(region, zone): L1 keeps a zonal resource's zone where its region would be."""
    if re.search(r"-[a-z]$", region):
        return region[:-2], region
    return region, f"{region}-b"


def provider(region: str, scope) -> dict:
    where = None if region in ("", "global") else split(region)[0]
    return {"project": scope, "region": where}


def _name(o: One, suffix: str = "") -> str:
    name = o.name(61, suffix=suffix)
    return name if name[0].isalpha() else f"g-{name}"


def _network(network: dict | None) -> Ref | None:
    return Ref(f"google_compute_network.{ident(network['key'])}.id") if network else None


def _subnet(o: One, public: bool | None = None) -> Ref | None:
    names = o.subnets(o.network(), public)
    return Ref(f"google_compute_subnetwork.{names[0]}.id") if names else None


def _tag(o: One, key: str) -> str:
    """The network tag a firewall applies to; VMs that use the firewall carry it."""
    return slug(f"{o.doc.service}-{o.doc.env}-{key}")


def vm(o: One) -> None:
    boot = interface = None
    if not o.adopted:
        boot = [
            {"initialize_params": [{"image": o.core.get("image"), "size": o.core.get("disk_gb")}]}
        ]
        nic = {"subnetwork": _subnet(o, bool(o.core.get("public_ip")))}
        if nic["subnetwork"] is None:
            nic = {"network": _network(o.network())}
        if o.core.get("public_ip"):
            nic["access_config"] = [{}]
        interface = [nic]
    tags = [_tag(o, f["key"]) for f in o.linked("firewall", "firewall")]
    o.resource("google_compute_instance", {
        "name": o.new(_name(o)),
        "machine_type": o.core.get("size"),
        "zone": split(o.region)[1],
        "boot_disk": boot,
        "network_interface": interface,
        "tags": tags or None,
        "labels": o.tags(),
    }, extras=True, keep=("tags",), ignore=("attached_disk",) if any(
        link.get("kind") == "attach" and link.get("to") == o.key
        for d in o.doc.defs.values() if d.get("type") == "disk"
        for link in d.get("links") or []
    ) else ())  # fmt: skip


def disk(o: One) -> None:
    vm_ = o.one("attach", "vm")
    zone = split((vm_ or o.d).get("region") or o.region)[1]
    ref = o.resource("google_compute_disk", {
        "name": o.new(_name(o)),
        "size": o.core.get("size_gb"),
        "type": o.core.get("disk_type"),
        "zone": zone,
        "create_snapshot_before_destroy": True,
        "labels": o.tags(),
    }, extras=True, keep=("image", "snapshot", "description"))  # fmt: skip
    if vm_:
        o.resource("google_compute_attached_disk", {
            "disk": Ref(f"{ref}.id"),
            "instance": Ref(f"google_compute_instance.{ident(vm_['key'])}.id"),
        })  # fmt: skip


def network(o: One) -> None:
    net = o.resource("google_compute_network", {
        "name": o.new(_name(o)),
        "auto_create_subnetworks": o.new(False),
    }, extras=True)  # fmt: skip
    subnets = o.core.get("subnets") or []
    # `cidr` frames the subnets: Google networks have no range of their own
    for s in subnets:
        o.resource("google_compute_subnetwork", {
            "name": _name(o, s.get("name")),
            "network": Ref(f"{net}.id"),
            "ip_cidr_range": s.get("cidr"),
            "region": split(s.get("zone") or o.region)[0],
            "private_ip_google_access": not s.get("public"),
        }, suffix=s.get("name"))  # fmt: skip


def firewall(o: One) -> None:
    """One Google rule per neutral rule; the first keeps the definition's own name. An adopted
    firewall is one Google rule, so its rules are written together."""
    rules = o.core.get("rules") or []
    if o.adopted:
        # L1 does not read what an existing rule applies to; without this it would widen
        keep = ("target_tags", "target_service_accounts", "source_service_accounts")
        o.resource("google_compute_firewall", _merged(o, rules), extras=True, keep=keep)
        return
    for i, r in enumerate(rules):
        o.resource("google_compute_firewall", {
            "name": _name(o, str(i + 1) if i else ""),
            "network": _network(o.network()),
            "priority": 1000 + i * 10,
            "target_tags": [_tag(o, o.key)],
            **_rule(o, r),
        }, suffix=str(i + 1) if i else "", extras=not i)  # fmt: skip


def _merged(o: One, rules: list[dict]) -> dict:
    out: dict = {}
    for r in rules:
        for name, item in _rule(o, r).items():
            if name == "direction":
                if out.setdefault(name, item) != item:
                    raise Broken(f"{o.key}: one Google firewall goes one direction")
            else:
                out[name] = out.get(name, []) + [x for x in item if x not in out.get(name, [])]
    return out


def _rule(o: One, r: dict) -> dict:
    out = r.get("direction") == "out"
    action = "deny" if r.get("action") == "deny" else "allow"
    what = {"protocol": r.get("protocol")}
    if r.get("ports"):
        span(r["ports"])
        what["ports"] = [r["ports"]]
    data: dict = {"direction": "EGRESS" if out else "INGRESS", action: [what]}
    peer = r.get("peer") or ""
    target = o.peer(peer)
    ranges = "destination_ranges" if out else "source_ranges"
    if target:
        kind, other = target
        core = other.get("core") or {}
        if kind == "network":
            data[ranges] = [core.get("cidr")]
        elif kind == "firewall" and not out:
            data["source_tags"] = [_tag(o, other["key"])]
        else:
            raise Broken(f"{o.key}: that rule cannot name a {kind} on Google Cloud")
    elif is_cidr(peer):
        data[ranges] = [peer]
    elif o.adopted and not out:
        data["source_tags"] = [peer]
    else:
        raise Broken(f"{o.key}: nothing here is called {peer}")
    return data


def database(o: One) -> None:
    engine, version = o.core.get("engine"), o.core.get("version")
    database_version = None
    if engine and version:
        database_version = (
            f"{'POSTGRES' if engine == 'postgres' else 'MYSQL'}_{str(version).replace('.', '_')}"
        )
    settings: dict = {
        "tier": o.core.get("size"),
        "disk_size": o.core.get("storage_gb"),
        "final_backup_config": [{"enabled": True, "retention_days": 7}],
    }
    if settings["disk_size"]:
        # a grown disk could only be shrunk back by replacing the instance
        settings["disk_autoresize"] = False
    days = o.core.get("backups_days")
    if days is not None:
        settings["backup_configuration"] = [{
            "enabled": days > 0,
            "backup_retention_settings": [{"retained_backups": days}] if days else None,
        }]  # fmt: skip
    public = o.core.get("public")
    # unset with a network means private: left out, Google would give it a public address
    if public is None and not o.adopted and o.network():
        public = False
    if public is not None:
        ip = {"ipv4_enabled": public}
        network_ = o.network()
        if network_:  # private access also needs the network's service connection, made once
            ip["private_network"] = _network(network_)
        settings["ip_configuration"] = [ip]
    if not o.adopted:
        settings["edition"] = "ENTERPRISE"
        settings["user_labels"] = o.tags()
    instance = o.resource("google_sql_database_instance", {
        "name": o.new(_name(o)),
        "database_version": database_version,
        "region": split(o.region)[0],
        "deletion_protection": False,  # OmniKrux's own confirm and protection stand in its place
        "settings": [settings],
    }, extras=True)  # fmt: skip
    if not o.adopted:
        o.resource("google_sql_user", {
            "name": "omnikrux",
            "instance": Ref(f"{instance}.name"),
            "password": o.password(),
        })  # fmt: skip


def bucket(o: One) -> None:
    public, versioning = o.core.get("public"), o.core.get("versioning")
    ref = o.resource("google_storage_bucket", {
        "name": o.new(_name(o)),
        "location": o.region.upper() or None,
        "uniform_bucket_level_access": o.new(True),
        "public_access_prevention": None if public is None else "inherited" if public else "enforced",
        "versioning": [{"enabled": versioning}] if versioning is not None else None,
        "labels": o.tags(),
    }, extras=True)  # fmt: skip
    if public and not o.adopted:  # Google always encrypts at rest, so `encryption` needs nothing
        o.resource("google_storage_bucket_iam_member", {
            "bucket": Ref(f"{ref}.name"),
            "role": "roles/storage.objectViewer",
            "member": "allUsers",
        })  # fmt: skip


def _dotted(domain: str) -> str:
    return domain if domain.endswith(".") else f"{domain}."


def dns_zone(o: One) -> None:
    domain = o.core.get("domain") or ""
    zone = o.resource("google_dns_managed_zone", {
        "name": o.new(_name(o)),
        "dns_name": _dotted(domain) if domain else None,
        "labels": o.tags(),
    }, extras=True)  # fmt: skip
    for r in o.core.get("records") or []:
        name = r.get("name") or ""
        values = []
        for v in r.get("values") or []:
            target = o.doc.defs.get(v)
            if target is not None and target.get("type") == "load_balancer":
                values.append(Ref(f"google_compute_global_forwarding_rule.{ident(v)}.ip_address")
                              if (target.get("core") or {}).get("scheme") == "http"
                              else Ref(f"google_compute_forwarding_rule.{ident(v)}.ip_address"))  # fmt: skip
            else:
                values.append(v)
        o.resource("google_dns_record_set", {
            "name": _dotted(f"{name}.{domain}" if name not in ("", "@") else domain),
            "managed_zone": Ref(f"{zone}.name"),
            "type": r.get("type"),
            "ttl": r.get("ttl"),
            "rrdatas": values,
        }, suffix=o.record_suffix(f"{name or 'root'}_{r.get('type')}"))  # fmt: skip


def load_balancer(o: One) -> None:
    http = o.core.get("scheme") == "http"
    listeners = o.core.get("listeners") or []
    if o.adopted and not listeners:
        if o.region == "global":
            o.resource("google_compute_global_forwarding_rule", {}, extras=True)
        else:
            rule = {"region": split(o.region)[0]}
            o.resource("google_compute_forwarding_rule", rule, extras=True)
        return
    targets = o.linked("target", "vm")
    zones: dict[str, list[Ref]] = {}
    for t in targets:
        zone = split(t.get("region") or o.region)[1]
        zones.setdefault(zone, []).append(
            Ref(f"google_compute_instance.{ident(t['key'])}.self_link")
        )
    groups = []
    for zone, instances in zones.items():
        group = o.resource("google_compute_instance_group", {
            "name": _name(o, zone), "zone": zone, "instances": instances,
            "named_port": [{"name": "http", "port": 80}] if http else None,
        }, suffix=zone)  # fmt: skip
        groups.append(Ref(f"{group}.id"))
    region = None if http else split(o.region)[0]
    prefix = "google_compute_" if http else "google_compute_region_"
    # TLS ends at the load balancer: behind an http one the machines answer on 80
    first = 80 if http or not listeners else listeners[0].get("port")
    check = o.resource(f"{prefix}health_check", {
        "name": _name(o, "check"), "region": region, "tcp_health_check": [{"port": first}],
    })  # fmt: skip
    backend = o.resource(f"{prefix}backend_service", {
        "name": _name(o, "backend"),
        "region": region,
        "protocol": "HTTP" if http else "TCP",
        "load_balancing_scheme": "EXTERNAL_MANAGED" if http else "EXTERNAL",
        "health_checks": [Ref(f"{check}.id")],
        "backend": [{"group": g, "balancing_mode": "UTILIZATION" if http else "CONNECTION"}
                    for g in groups] or None,
    })  # fmt: skip
    if not http:
        ports = [str(x.get("port")) for x in listeners]
        o.resource("google_compute_forwarding_rule", {
            "name": o.new(_name(o)),
            "region": region,
            "ip_protocol": "TCP",
            "ports": ports,
            "load_balancing_scheme": "EXTERNAL",
            "backend_service": Ref(f"{backend}.id"),
            "labels": o.tags(),
        }, extras=True)  # fmt: skip
        return
    url_map = o.resource(
        "google_compute_url_map",
        {"name": _name(o), "default_service": Ref(f"{backend}.id")},
    )
    for i, listener in enumerate(listeners):
        port, certificate = listener.get("port"), listener.get("certificate_key")
        suffix = "" if i == 0 else str(port)
        data = {"name": _name(o, str(port)), "url_map": Ref(f"{url_map}.id")}
        if certificate:
            if (o.doc.defs.get(certificate) or {}).get("type") != "certificate":
                raise Broken(f"{o.key}: no certificate is called {certificate}")
            # an external load balancer takes its certificate through a map
            held = o.resource(
                "google_certificate_manager_certificate_map",
                {"name": _name(o, str(port))},
                suffix=str(port),
            )
            o.resource("google_certificate_manager_certificate_map_entry", {
                "name": _name(o, str(port)),
                "map": Ref(f"{held}.name"),
                "certificates": [Ref(f"google_certificate_manager_certificate.{ident(certificate)}.id")],
                "matcher": "PRIMARY",
            }, suffix=str(port))  # fmt: skip
            data["certificate_map"] = Ref(f'"//certificatemanager.googleapis.com/${{{held}.id}}"')
        proxy = o.resource(
            f"google_compute_target_http{'s' if certificate else ''}_proxy", data, suffix=str(port)
        )
        o.resource("google_compute_global_forwarding_rule", {
            "name": _name(o, suffix),
            "target": Ref(f"{proxy}.id"),
            "port_range": str(port),
            "load_balancing_scheme": "EXTERNAL_MANAGED",
            "labels": o.tags(),
        }, suffix=suffix, extras=i == 0)  # fmt: skip


def certificate(o: One) -> None:
    domains = o.core.get("domains") or []
    authorizations = []
    if not o.adopted:
        for domain in dict.fromkeys(d.removeprefix("*.") for d in domains):
            ref = o.resource("google_certificate_manager_dns_authorization", {
                "name": _name(o, domain), "domain": domain,
            }, suffix=domain)  # fmt: skip
            authorizations.append(Ref(f"{ref}.id"))
    o.resource("google_certificate_manager_certificate", {
        "name": o.new(_name(o)),
        "managed": [{"domains": domains, "dns_authorizations": authorizations or None}],
        "labels": o.tags(),
    }, extras=True)  # fmt: skip


def kubernetes(o: One) -> None:
    network_ = o.network()
    pools = o.core.get("node_pools") or []
    cluster = o.resource("google_container_cluster", {
        "name": o.new(_name(o)),
        "location": o.region,
        "min_master_version": o.core.get("version"),
        "network": _network(network_),
        "subnetwork": _subnet(o),
        # the pools below are the cluster's only nodes
        "initial_node_count": o.new(1),
        "remove_default_node_pool": o.new(True),
        "deletion_protection": False,
        "resource_labels": o.tags(),
    }, extras=True)  # fmt: skip
    for p in pools:
        o.resource("google_container_node_pool", {
            "name": p.get("name"),
            "cluster": Ref(f"{cluster}.id"),
            "node_config": [{"machine_type": p.get("size")}],
            "autoscaling": [{"min_node_count": p.get("min"), "max_node_count": p.get("max")}],
            "initial_node_count": p.get("min"),
        }, suffix=p.get("name"))  # fmt: skip


TYPES = {
    f.__name__: f
    for f in (vm, disk, network, firewall, database, bucket, dns_zone, load_balancer,
              certificate, kubernetes)
}  # fmt: skip


def import_id(type_: str, native_id: str) -> str:
    path = native_id.removeprefix("//").partition("/")[2]
    return path or native_id  # a bucket's asset name is "//storage.googleapis.com/<name>"


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    """Nothing to set for the real Google Cloud.
    shortcut: no local Google emulator is wired to the google provider, so an override of what a
    plan reads is refused instead of sending the token to the real cloud; set the provider's
    `*_custom_endpoint` settings when one is chosen."""
    changed = [f.name for f in fields(endpoints)
               if f.name in _PLANNED and getattr(endpoints, f.name) != f.default]  # fmt: skip
    if changed:
        raise ValueError("Write the code can't point Google Cloud at a fake endpoint yet.")
    return {}
