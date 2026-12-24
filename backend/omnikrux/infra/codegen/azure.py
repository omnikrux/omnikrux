"""Azure: neutral definitions as hashicorp/azurerm resources."""

import re
from dataclasses import fields

from yarl import URL

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident, is_cidr, slug
from omnikrux.infra.codegen.disks import SLOT
from omnikrux.infra.codegen.hcl import Ref

SOURCE, VERSION = "hashicorp/azurerm", "5.14.0"


def provider(region: str, scope) -> dict:
    return {"features": [{}], "subscription_id": scope}


def _faked(endpoints: CloudEndpoints) -> bool:
    """Whether OMNIKRUX_CLOUD_ENDPOINTS points Azure at a fake. Half a fake is refused: the other
    half would send the token to real Azure."""
    changed = {
        f.name
        for f in fields(endpoints)
        if f.name.startswith("azure_") and getattr(endpoints, f.name) != f.default
    }
    missing = sorted({"azure_login", "azure_arm"} - changed)
    if changed and missing:
        raise ValueError(f"OMNIKRUX_CLOUD_ENDPOINTS must also set {', '.join(missing)}.")
    return bool(changed)


def local(endpoints: CloudEndpoints, scope) -> dict:
    """Extra `provider "azurerm"` arguments against a local fake Azure; none without an override.
    Not verified against real Azure: proven only by the recorded codify test (see L20 notes)."""
    if not _faked(endpoints):
        return {}
    return {
        "metadata_host": URL(endpoints.azure_arm).host,
        "resource_provider_registrations": "none",
        "skip_provider_registration": True,
        "subscription_id": scope,
    }


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    """Points the az CLI bridge and ARM at the fake; empty without an override."""
    if not _faked(endpoints):
        return {}
    return {"ARM_ENVIRONMENT": "public", "ARM_METADATA_HOSTNAME": URL(endpoints.azure_arm).host}


def _group(o: One) -> dict:
    """Where a resource lives: an adopted one names its own group in extras; new ones share one
    group per environment and region."""
    if o.adopted:
        return {"resource_group_name": o.extras.get("resource_group_name")}
    # shared by the definitions of one account and region: no key starts with "_"
    ref = f"azurerm_resource_group._shared_{o.alias}"
    o.doc.add(f'resource "azurerm_resource_group" "_shared_{o.alias}"', {
        "provider": Ref(f"azurerm.{o.alias}"),
        "name": slug(f"{o.doc.service}-{o.doc.env}-{o.region}", 90),
        "location": o.region,
    })  # fmt: skip
    return {"resource_group_name": Ref(f"{ref}.name")}


def _place(o: One) -> dict:
    return _group(o) | {"location": o.region}


def _subnet(o: One, public: bool | None = None) -> Ref | None:
    names = o.subnets(o.network(), public)
    return Ref(f"azurerm_subnet.{names[0]}.id") if names else None


def _public_ip(o: One, suffix: str = "ip") -> Ref:
    ref = o.resource("azurerm_public_ip", {
        "name": o.name(80, suffix=suffix), **_place(o),
        "allocation_method": "Static", "sku": "Standard", "tags": o.tags(),
    }, suffix=suffix)  # fmt: skip
    return Ref(f"{ref}.id")


def vm(o: One) -> None:
    nic = None
    if not o.adopted:
        config = {"name": "internal", "private_ip_address_allocation": "Dynamic",
                  "subnet_id": _subnet(o, bool(o.core.get("public_ip")))}  # fmt: skip
        if o.core.get("public_ip"):
            config["public_ip_address_id"] = _public_ip(o)
        ref = o.resource("azurerm_network_interface", {
            "name": o.name(80, suffix="nic"), **_place(o),
            "ip_configuration": [config], "tags": o.tags(),
        })  # fmt: skip
        nic = [Ref(f"{ref}.id")]
        for f in o.linked("firewall", "firewall"):
            o.resource("azurerm_network_interface_security_group_association", {
                "network_interface_id": Ref(f"{ref}.id"),
                "network_security_group_id": Ref(f"azurerm_network_security_group.{ident(f['key'])}.id"),
            }, suffix=f["key"])  # fmt: skip
    image = o.core.get("image")
    source = {}
    if image and image.startswith("/"):
        source = {"source_image_id": image}
    elif image:
        parts = (image.split(":") + ["", "", ""])[:4]
        source = {"source_image_reference": [
            dict(zip(("publisher", "offer", "sku", "version"), parts, strict=True))]}  # fmt: skip
    disk = {"caching": "ReadWrite", "storage_account_type": "StandardSSD_LRS",
            "disk_size_gb": o.core.get("disk_gb")}  # fmt: skip
    # Azure needs a way in: the user's public key in extras, else a generated password
    password = None if o.adopted or "admin_ssh_key" in o.extras else o.password()
    o.resource("azurerm_linux_virtual_machine", {
        "name": o.new(o.name(64)), **_place(o),
        "size": o.core.get("size"),
        "network_interface_ids": nic,
        "admin_username": o.new("omnikrux"),
        "admin_password": password,
        "disable_password_authentication": False if password else None,
        **source,
        "os_disk": None if o.adopted else [disk],
        "tags": o.tags(),
    }, extras=True, keep=("zone",), ignore=(
        # none of these can be read back, and a difference would replace the machine
        "source_image_reference", "source_image_id", "admin_ssh_key", "admin_password",
    ) if o.adopted else ())  # fmt: skip


def disk(o: One) -> None:
    ref = o.resource("azurerm_managed_disk", {
        "name": o.new(o.name(80)), **_place(o),
        "storage_account_type": o.core.get("disk_type"),
        "disk_size_gb": o.core.get("size_gb"),
        "create_option": "Empty",
        "tags": o.tags(),
    }, extras=True, keep=("zone",), ignore=(
        # cannot be read back, and changing them would replace the disk
        "create_option", "source_resource_id", "source_uri") if o.adopted else ())  # fmt: skip
    vm_ = o.one("attach", "vm")
    if vm_:
        o.resource("azurerm_virtual_machine_data_disk_attachment", {
            "managed_disk_id": Ref(f"{ref}.id"),
            "virtual_machine_id": Ref(f"azurerm_linux_virtual_machine.{ident(vm_['key'])}.id"),
            "lun": ((o.d.get("extras") or {}).get(SLOT) or 1) - 1,
            "caching": "ReadWrite",
        })  # fmt: skip


def network(o: One) -> None:
    cidr = o.core.get("cidr")
    vnet = o.resource("azurerm_virtual_network", {
        "name": o.new(o.name(64)), **_place(o),
        "address_space": [cidr] if cidr else None,
        "tags": o.tags(),
    }, extras=True)  # fmt: skip
    for s in o.core.get("subnets") or []:
        o.resource("azurerm_subnet", {
            "name": s.get("name"), **_group(o),
            "virtual_network_name": Ref(f"{vnet}.name"),
            "address_prefixes": [s.get("cidr")],
        }, suffix=s.get("name"))  # fmt: skip


_PROTOCOL = {"tcp": "Tcp", "udp": "Udp", "icmp": "Icmp", "all": "*"}


def firewall(o: One) -> None:
    rules = []
    for i, r in enumerate(o.core.get("rules") or []):
        out = r.get("direction") == "out"
        peer = r.get("peer") or ""
        target = o.peer(peer)
        if target:
            if target[0] != "network":
                raise Broken(
                    f"{o.key}: on Azure a rule can only name a network or an address range"
                )
            peer = (target[1].get("core") or {}).get("cidr")
        elif peer in ("0.0.0.0/0", "::/0"):
            peer = "*"
        elif not is_cidr(peer) and not re.fullmatch(r"[A-Za-z][A-Za-z.]*|\*", peer):
            raise Broken(f"{o.key}: nothing here is called {peer}")
        far, near = ("destination", "source") if out else ("source", "destination")
        rules.append({
            "name": f"rule-{i + 1}",
            "priority": 100 + i * 10,
            "direction": "Outbound" if out else "Inbound",
            "access": "Deny" if r.get("action") == "deny" else "Allow",
            "protocol": _PROTOCOL.get(r.get("protocol")),
            "source_port_range": "*",
            "destination_port_range": r.get("ports") or "*",
            f"{far}_address_prefix": peer,
            f"{near}_address_prefix": "*",
        })  # fmt: skip
    o.resource("azurerm_network_security_group", {
        "name": o.new(o.name(80)), **_place(o),
        "security_rule": rules or None,
        "tags": o.tags(),
    }, extras=True)  # fmt: skip


_STORAGE_MB = (32768, 65536, 131072, 262144, 524288, 1048576, 2097152, 4193280, 4194304,
               8388608, 16777216, 33553408)  # fmt: skip


def database(o: One) -> None:
    engine = o.core.get("engine")
    kind = (
        "azurerm_postgresql_flexible_server"
        if engine == "postgres"
        else "azurerm_mysql_flexible_server"
    )
    storage = o.core.get("storage_gb")
    extra: dict = {}
    if storage and engine == "postgres":
        # Azure sells these sizes only
        extra["storage_mb"] = next((s for s in _STORAGE_MB if s >= storage * 1024), _STORAGE_MB[-1])
    elif storage:
        # a grown disk could only be shrunk back by replacing the server
        extra["storage"] = [{"size_gb": storage, "auto_grow_enabled": False}]
    public = o.core.get("public")
    access = "public_network_access_enabled" if engine == "postgres" else "public_network_access"
    if public is not None:
        extra[access] = public if engine == "postgres" else "Enabled" if public else "Disabled"
    o.resource(kind, {
        "name": o.new(o.name()), **_place(o),
        "version": o.core.get("version"),
        "sku_name": o.core.get("size"),
        **extra,
        "backup_retention_days": o.core.get("backups_days"),
        "administrator_login": o.new("omnikrux"),
        "administrator_password": None if o.adopted else o.password(),
        "tags": o.tags(),
    }, extras=True, keep=("delegated_subnet_id", "private_dns_zone_id", "zone", access))  # fmt: skip


def bucket(o: One) -> None:
    account = o.resource("azurerm_storage_account", {
        "name": o.new(o.name(24).replace("-", "")), **_place(o),
        "account_tier": o.new("Standard"),
        "account_replication_type": o.new("LRS"),
        "allow_nested_items_to_be_public": o.core.get("public"),
        "blob_properties": [{"versioning_enabled": o.core["versioning"]}]
        if o.core.get("versioning") is not None else None,
        "tags": o.tags(),
    }, extras=True, keep=("is_hns_enabled", "nfsv3_enabled", "account_kind"))  # fmt: skip
    if not o.adopted:  # Azure always encrypts at rest, so `encryption` needs nothing
        o.resource("azurerm_storage_container", {
            "name": "data",
            "storage_account_id": Ref(f"{account}.id"),
            "container_access_type": "blob" if o.core.get("public") else "private",
        })  # fmt: skip


def dns_zone(o: One) -> None:
    zone = o.resource(
        "azurerm_dns_zone",
        {"name": o.core.get("domain"), **_group(o), "tags": o.tags()},
        extras=True,
    )
    for r in o.core.get("records") or []:
        type_, values = str(r.get("type")).upper(), r.get("values") or []
        data = {
            "name": r.get("name") or "@",
            "zone_name": Ref(f"{zone}.name"),
            **_group(o),
            "ttl": r.get("ttl"),
        }
        lb = o.doc.defs.get(values[0]) if len(values) == 1 else None
        if lb is not None and lb.get("type") == "load_balancer":
            if type_ != "A":
                raise Broken(f"{o.key}: point at a load balancer with an A record on Azure")
            data["records"] = [Ref(f"azurerm_public_ip.{ident(lb['key'])}__ip.ip_address")]
        elif type_ == "CNAME":
            data["record"] = values[0] if values else None
        elif type_ == "TXT":
            data["record"] = [{"value": v} for v in values]
        else:
            data["records"] = values
        o.resource(
            f"azurerm_dns_{type_.lower()}_record",
            data,
            suffix=o.record_suffix(r.get("name") or "root", type_),
        )


def load_balancer(o: One) -> None:
    front = None if o.adopted else [{"name": "front", "public_ip_address_id": _public_ip(o)}]
    lb = o.resource("azurerm_lb", {
        "name": o.new(o.name(80)), **_place(o),
        "sku": o.new("Standard"),
        "frontend_ip_configuration": front,
        "tags": o.tags(),
    }, extras=True, keep=("frontend_ip_configuration",))  # fmt: skip
    listeners = o.core.get("listeners") or []
    if not listeners:
        return
    pool = o.resource(
        "azurerm_lb_backend_address_pool",
        {"name": "targets", "loadbalancer_id": Ref(f"{lb}.id")},
    )
    for listener in listeners:
        port = listener.get("port")
        protocol = "Udp" if str(listener.get("protocol")).lower() == "udp" else "Tcp"
        probe = o.resource("azurerm_lb_probe", {
            "name": f"port-{port}", "loadbalancer_id": Ref(f"{lb}.id"),
            "port": port, "protocol": "Tcp",
        }, suffix=str(port))  # fmt: skip
        o.resource("azurerm_lb_rule", {
            "name": f"port-{port}", "loadbalancer_id": Ref(f"{lb}.id"),
            "protocol": protocol, "frontend_port": port, "backend_port": port,
            "frontend_ip_configuration_name": "front",
            "backend_address_pool_ids": [Ref(f"{pool}.id")],
            "probe_id": Ref(f"{probe}.id"),
        }, suffix=str(port))  # fmt: skip
    for target in o.linked("target", "vm"):
        o.resource("azurerm_network_interface_backend_address_pool_association", {
            "network_interface_id": Ref(f"azurerm_network_interface.{ident(target['key'])}.id"),
            "ip_configuration_name": "internal",
            "backend_address_pool_id": Ref(f"{pool}.id"),
        }, suffix=target["key"])  # fmt: skip


def certificate(o: One) -> None:
    domains = o.core.get("domains") or []
    vault, issuer = o.extras.pop("key_vault_id", None), o.extras.pop("issuer_name", None)
    first = domains[0] if domains else None
    o.resource("azurerm_key_vault_certificate", {
        "name": o.new(o.name(127)),
        "key_vault_id": vault,
        "certificate_policy": [{
            "issuer_parameters": [{"name": issuer}],
            "key_properties": [{"exportable": True, "key_type": "RSA", "key_size": 2048,
                                "reuse_key": False}],
            "secret_properties": [{"content_type": "application/x-pkcs12"}],
            "x509_certificate_properties": [{
                "subject": f"CN={first}",
                "subject_alternative_names": [{"dns_names": domains}],
                "key_usage": ["digitalSignature", "keyEncipherment"],
                "validity_in_months": 12,
            }],
        }],
        "tags": o.tags(),
    }, extras=True)  # fmt: skip


def kubernetes(o: One) -> None:
    pools = o.core.get("node_pools") or []

    def pool(p: dict) -> dict:
        scaled = p.get("min") != p.get("max")
        return {
            "name": slug(p.get("name"), 12).replace("-", ""),
            "vm_size": p.get("size"),
            "auto_scaling_enabled": scaled,
            "min_count": p.get("min") if scaled else None,
            "max_count": p.get("max") if scaled else None,
            "node_count": p.get("min"),
            "vnet_subnet_id": _subnet(o),
        }

    first = pool(pools[0]) | {"temporary_name_for_rotation": "tmp"} if pools else None
    cluster = o.resource("azurerm_kubernetes_cluster", {
        "name": o.new(o.name()), **_place(o),
        "kubernetes_version": o.core.get("version"),
        "dns_prefix": o.new(o.name(54)),
        "default_node_pool": [first] if first else None,
        "identity": None if o.adopted else [{"type": "SystemAssigned"}],
        "node_provisioning_profile": o.new([{"mode": "Manual"}]),
        "tags": o.tags(),
    }, extras=True)  # fmt: skip
    for p in pools[1:]:
        data = pool(p)
        o.resource(
            "azurerm_kubernetes_cluster_node_pool",
            data | {"kubernetes_cluster_id": Ref(f"{cluster}.id")},
            suffix=p.get("name"),
        )


TYPES = {
    f.__name__: f
    for f in (vm, disk, network, firewall, database, bucket, dns_zone, load_balancer,
              certificate, kubernetes)
}  # fmt: skip


def import_id(type_: str, native_id: str) -> str:
    # Resource Graph writes some ids in lower case; the provider wants this spelling
    # only the segment slots, so a group or zone named `dnszones` keeps its name
    native_id = re.sub(r"^(/subscriptions/[^/]+)/resourcegroups/", r"\1/resourceGroups/",
                       native_id, flags=re.IGNORECASE)  # fmt: skip
    return re.sub(r"/providers/microsoft\.network/dnszones/", "/providers/Microsoft.Network/dnsZones/",
                  native_id, flags=re.IGNORECASE)  # fmt: skip
