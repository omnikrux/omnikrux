"""From what L1 read of a resource back to a definition (adopt), and the difference between two
(drift). Only what was read goes in: an unknown value is left out, never guessed."""

import re

from omnikrux.infra.codegen.base import slug
from omnikrux.infra.codegen.imported import tf_type


class Unsupported(ValueError):
    """This resource has no neutral type; the message says so."""


_G = "compute.googleapis.com/"
TYPES = {
    "aws": {
        "ec2:instance": "vm", "ec2:volume": "disk", "ec2:vpc": "network",
        "ec2:security-group": "firewall", "rds:db": "database", "s3:bucket": "bucket",
        "route53:hostedzone": "dns_zone", "elasticloadbalancing:loadbalancer": "load_balancer",
        "acm:certificate": "certificate", "eks:cluster": "kubernetes",
    },
    "azure": {
        "microsoft.compute/virtualmachines": "vm", "microsoft.compute/disks": "disk",
        "microsoft.network/virtualnetworks": "network",
        "microsoft.network/networksecuritygroups": "firewall",
        "microsoft.dbforpostgresql/flexibleservers": "database",
        "microsoft.dbformysql/flexibleservers": "database",
        "microsoft.storage/storageaccounts": "bucket", "microsoft.network/dnszones": "dns_zone",
        "microsoft.network/loadbalancers": "load_balancer",
        "microsoft.containerservice/managedclusters": "kubernetes",
    },
    "gcp": {
        _G + "Instance": "vm", _G + "Disk": "disk", _G + "Network": "network",
        _G + "Firewall": "firewall", "sqladmin.googleapis.com/Instance": "database",
        "storage.googleapis.com/Bucket": "bucket", "dns.googleapis.com/ManagedZone": "dns_zone",
        _G + "ForwardingRule": "load_balancer",
        "certificatemanager.googleapis.com/Certificate": "certificate",
        "container.googleapis.com/Cluster": "kubernetes",
    },
    "oci": {
        "Instance": "vm", "Volume": "disk", "Vcn": "network", "NetworkSecurityGroup": "firewall",
        "MysqlDbSystem": "database", "Bucket": "bucket", "CustomerDnsZone": "dns_zone",
        "LoadBalancer": "load_balancer", "Certificate": "certificate",
        "ClustersCluster": "kubernetes",
    },
    "hetzner": {
        "hcloud:server": "vm", "hcloud:volume": "disk", "hcloud:network": "network",
        "hcloud:firewall": "firewall", "hcloud:load_balancer": "load_balancer",
        "hcloud:certificate": "certificate",
    },
    "digitalocean": {
        "do:droplet": "vm", "do:volume": "disk", "do:vpc": "network",
        "do:firewall": "firewall", "do:database": "database", "spaces:bucket": "bucket",
        "do:domain": "dns_zone", "do:load_balancer": "load_balancer",
        "do:certificate": "certificate", "do:kubernetes": "kubernetes",
    },
    "cloudflare": {"cf:zone": "dns_zone", "cf:certificate": "certificate"},
    "proxmox": {"pve:vm": "vm", "pve:vnet": "network", "pve:security_group": "firewall"},
    "vsphere": {"vsphere:vm": "vm", "vsphere:portgroup": "network"},
}  # fmt: skip
_RULE = re.compile(r"(Allow|Deny) (\S+)(?: (\d[\d, -]*?))? (?:from|to) (.+)")


def _rules(sections: list) -> list[dict] | None:
    """The firewall table back as rules, or None when any row cannot be read exactly: a partial
    list would remove the other rules on the next apply."""
    rows = next((s["rows"] for s in sections if s.get("title") == "Firewall rules"), None)
    if rows is None:
        return None
    rules = []
    for direction, said in rows:
        match = _RULE.fullmatch(said)
        protocol = match[2].lower() if match else None
        if protocol not in ("tcp", "udp", "icmp", "all"):
            return None
        ports = [p.strip() for p in (match[3] or "").split(",") if p.strip()]
        if protocol not in ("tcp", "udp"):
            ports = []
        for peer in match[4].split(", "):
            peer = "0.0.0.0/0" if peer in ("anywhere", "*") else peer
            for port in ports or [""]:
                rules.append({
                    "direction": "out" if direction == "Out" else "in",
                    "protocol": protocol,
                    "ports": "" if port in ("0-65535", "1-65535") else port,
                    "peer": peer,
                    "action": match[1].lower(),
                })  # fmt: skip
    return rules


def _number(value) -> int | None:
    return int(value) if value and str(value).isdigit() else None


def _yes(value) -> bool | None:
    return {"Yes": True, "No": False}.get(value)


def _last(value) -> str | None:
    return value.rsplit("/", 1)[-1] if value else None


def _listed(value) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()] if value else []


def _aws(type_, r, f, rules, read):
    core, extras = {}, {}
    if type_ == "vm":
        core = {"size": f.get("Instance type"), "image": f.get("Image"),
                "public_ip": bool(f.get("Public IP")) if read else None}  # fmt: skip
        extras = {"subnet_id": f.get("Subnet"), "key_name": f.get("Key pair")}
    elif type_ == "disk":
        core = {"size_gb": _number(f.get("Size (GiB)")), "disk_type": f.get("Type")}
        extras = {"availability_zone": f.get("Zone"), "encrypted": _yes(f.get("Encrypted"))}
    elif type_ == "network":
        core = {"cidr": f.get("CIDR")}
    elif type_ == "firewall":
        core = {"rules": rules}
        extras = {"name": f.get("Name"), "description": f.get("Description"),
                  "vpc_id": f.get("VPC")}  # fmt: skip
    elif type_ == "database":
        engine = f.get("Engine")
        if engine and engine not in ("postgres", "mysql"):
            raise Unsupported(f"OmniKrux does not manage {engine} databases yet.")
        core = {"engine": engine, "version": f.get("Version"), "size": f.get("Class"),
                "storage_gb": _number(f.get("Storage (GiB)")), "public": _yes(f.get("Public"))}  # fmt: skip
        extras = {"identifier": r["name"]}
    elif type_ == "bucket":
        extras = {"bucket": r["native_id"].rsplit(":", 1)[-1]}
    elif type_ == "dns_zone":
        core = {"domain": r["name"]}
    elif type_ == "load_balancer":
        kind = f.get("Type")
        core = {"scheme": {"application": "http", "network": "tcp"}.get(kind)}
        extras = {"name": r["name"],
                  "internal": f.get("Scheme") == "internal" if f.get("Scheme") else None}  # fmt: skip
    elif type_ == "certificate":
        domain = f.get("Domain") or r["name"]
        core = {"domains": [domain], "validation": "dns"}
    elif type_ == "kubernetes":
        core = {"version": f.get("Version")}
        extras = {"name": r["name"]}
    return core, extras


def _azure(type_, r, f, rules, read):
    core, extras = {}, {}
    group = re.search(r"/resourcegroups/([^/]+)", r["native_id"], re.IGNORECASE)
    if type_ == "vm":
        core = {"size": f.get("Size")}
    elif type_ == "disk":
        core = {"size_gb": _number(f.get("Size (GiB)")), "disk_type": f.get("SKU")}
    elif type_ == "network":
        spaces = _listed(f.get("Address space"))
        core = {"cidr": spaces[0] if spaces else None}
        if len(spaces) > 1:
            extras = {"address_space": spaces}
    elif type_ == "firewall":
        # shortcut: L1 reads only the far side and not the priority, so writing these back would
        # open the group wider; kept for drift only, take them over when L1 reads whole rules
        extras = {"_rules": rules}
    elif type_ == "database":
        engine = "postgres" if "postgresql" in r["type"].lower() else "mysql"
        core = {"engine": engine, "version": f.get("Version"), "size": f.get("SKU")}
    elif type_ == "bucket":
        tier, _, copies = (f.get("SKU") or "").partition("_")
        core = {"public": _yes(f.get("Public blob access"))}
        extras = {"account_tier": tier or None, "account_replication_type": copies or None}
    elif type_ == "dns_zone":
        core = {"domain": r["name"]}
    elif type_ == "load_balancer":
        extras = {"sku": f.get("SKU")}
    elif type_ == "kubernetes":
        core = {"version": f.get("Kubernetes version")}
    if type_ != "dns_zone":
        extras["location"] = r.get("region")
    extras["resource_group_name"] = group[1] if group else None
    if type_ != "dns_zone" or not core.get("domain"):
        extras["name"] = r["name"]
    return core, extras


def _gcp(type_, r, f, rules, read):
    core, extras = {}, {"name": r["name"]}
    if type_ == "vm":
        core = {"size": _last(f.get("Machine type")),
                "public_ip": bool(f.get("External IP")) if read else None}  # fmt: skip
    elif type_ == "disk":
        core = {"size_gb": _number(f.get("Size (GB)")), "disk_type": _last(f.get("Type"))}
    elif type_ == "network":
        extras["auto_create_subnetworks"] = _yes(f.get("Auto subnets"))
    elif type_ == "firewall":
        core = {"rules": rules}
        extras |= {"network": f.get("Network"), "priority": _number(f.get("Priority")),
                   "disabled": _yes(f.get("Disabled"))}  # fmt: skip
    elif type_ == "database":
        engine, _, version = (f.get("Version") or "").partition("_")
        if engine and engine not in ("POSTGRES", "MYSQL"):
            raise Unsupported("OmniKrux manages PostgreSQL and MySQL databases only.")
        core = {"engine": {"POSTGRES": "postgres", "MYSQL": "mysql"}.get(engine),
                "version": version.replace("_", ".") or None, "size": f.get("Tier")}  # fmt: skip
    elif type_ == "bucket":
        prevented = f.get("Public access prevention") == "enforced"
        core = {"public": False if prevented else (r.get("facts") or {}).get("public")}
        extras["storage_class"] = f.get("Class")
    elif type_ == "dns_zone":
        core = {"domain": (f.get("DNS name") or "").rstrip(".") or None}
    elif type_ == "load_balancer":
        extras |= {"target": f.get("Target"), "port_range": f.get("Ports"),
                   "ip_protocol": f.get("Protocol"), "load_balancing_scheme": f.get("Scheme"),
                   "ip_address": f.get("IP")}  # fmt: skip
    elif type_ == "certificate":
        core = {"domains": _listed(f.get("Domains")) or None}
    elif type_ == "kubernetes":
        core = {"version": f.get("Version")}
    return core, extras


def _oci(type_, r, f, rules, read):
    core, extras = {}, {"display_name": r["name"]}
    if type_ == "vm":
        core = {"size": f.get("Shape")}
        extras["availability_domain"] = f.get("Zone")
    elif type_ == "disk":
        core = {"size_gb": _number(f.get("Size (GB)"))}
        extras["availability_domain"] = f.get("Zone")
    elif type_ == "network":
        blocks = _listed(f.get("CIDR blocks"))
        core = {"cidr": blocks[0] if blocks else None}
        if len(blocks) > 1:
            extras["cidr_blocks"] = blocks
    elif type_ == "firewall":
        extras["vcn_id"] = f.get("VCN")  # rules are their own resources: not taken over
    elif type_ == "database":
        core = {"engine": "mysql", "version": f.get("Version"), "size": f.get("Shape")}
    elif type_ == "bucket":
        access, versioning = f.get("Access"), f.get("Versioning")
        core = {"public": access != "NoPublicAccess" if access else None,
                "versioning": versioning == "Enabled" if versioning else None}  # fmt: skip
        extras = {"name": r["name"]}
    elif type_ == "dns_zone":
        core = {"domain": r["name"]}
        extras = {}
    elif type_ == "load_balancer":
        extras |= {"shape": f.get("Shape"), "is_private": _yes(f.get("Private"))}
    elif type_ == "certificate":
        subject = f.get("Subject")
        core = {"domains": [subject] if subject else None}
        extras = {"name": r["name"]}
    elif type_ == "kubernetes":
        version = f.get("Version")
        core = {"version": version.removeprefix("v") if version else None}
        extras = {"name": r["name"]}
    return core, extras


def _hetzner(type_, r, f, rules, read):
    core, extras = {}, {"name": r["name"]}
    if type_ == "vm":
        core = {"size": f.get("Type")}
        extras["image"] = f.get("Image")
    elif type_ == "disk":
        core = {"size_gb": _number(f.get("Size (GiB)")), "disk_type": f.get("Format")}
    elif type_ == "network":
        core = {"cidr": f.get("Address range")}
    elif type_ == "firewall":
        core = {"rules": rules}
    elif type_ == "load_balancer":
        extras["load_balancer_type"] = f.get("Balancer type")
    elif type_ == "certificate":
        core = {"domains": _listed(f.get("Domains")) or None}
    return core, extras


def _digitalocean(type_, r, f, rules, read):
    core, extras = {}, {"name": r["name"]}
    if type_ == "vm":
        core = {"size": f.get("Size"), "image": f.get("Image")}
        if f.get("Image"):
            extras["image"] = f["Image"]
    elif type_ == "disk":
        core = {"size_gb": _number(f.get("Size (GiB)")), "disk_type": f.get("Format")}
    elif type_ == "network":
        core = {"cidr": f.get("Address range")}
    elif type_ == "firewall":
        core = {"rules": rules}
    elif type_ == "database":
        if f.get("Nodes"):
            extras["node_count"] = _number(f["Nodes"])
        engine = {"pg": "postgres", "mysql": "mysql"}.get(f.get("Engine"))
        if read and engine is None:
            raise Unsupported(f"OmniKrux does not manage {f.get('Engine')} databases yet.")
        size = _number(f.get("Storage (MiB)"))
        core = {"engine": engine, "version": f.get("Version"), "size": f.get("Plan"),
                "storage_gb": round(size / 1024) if size else None}  # fmt: skip
    elif type_ == "bucket":
        core = {"versioning": (r.get("facts") or {}).get("versioning")}
    elif type_ == "dns_zone":
        core = {"domain": r["name"]}
    elif type_ == "certificate":
        core = {"domains": _listed(f.get("Domains")) or None}
    elif type_ == "kubernetes":
        core = {"version": f.get("Version")}
    return core, extras


def _cloudflare(type_, r, f, rules, read):
    facts = r.get("facts") or {}
    if type_ == "dns_zone":
        return {"domain": r["name"]}, {"name": r["name"]}
    return {"domains": facts.get("hosts") or None}, {}


def _proxmox(type_, r, f, rules, read):
    facts = r.get("facts") or {}
    if type_ == "vm":
        return {"size": facts.get("size"), "disk_gb": facts.get("disk_gb")}, {}
    if type_ == "firewall":
        return {"rules": rules or None}, {}
    return {}, {}


_READERS = {"proxmox": _proxmox, "vsphere": _proxmox, "aws": _aws, "azure": _azure,
            "gcp": _gcp, "oci": _oci, "hetzner": _hetzner,
            "digitalocean": _digitalocean, "cloudflare": _cloudflare}  # fmt: skip
_TAGS = {
    "aws": "tags",
    "azure": "tags",
    "gcp": "labels",
    "oci": "freeform_tags",
    "hetzner": "labels",
    "digitalocean": "tags",
    "proxmox": "tags",
}
_NO_LABELS = ("network", "firewall", "database")  # Google keeps none on these main resources


def _key(name: str) -> str:
    key = slug(name, 40)
    return key if key[0].isalpha() else slug(f"r-{key}", 40)


def from_live(resource: dict, detail: dict | None) -> dict:
    """`resource`: the L1 row (id, account_id, provider, native_id, name, type, scope, region,
    tags, facts); `detail`: its {fields, sections}, or None."""
    provider, native_type = resource["provider"], resource["type"]
    table = TYPES.get(provider, {})
    type_ = table.get(native_type.lower() if provider == "azure" else native_type)
    if type_ is None:
        more = " Split and Write the code can take it." if tf_type(native_type) else ""
        raise Unsupported(f"Build cannot edit this type yet.{more}")
    fields = dict((detail or {}).get("fields") or [])
    rules = _rules((detail or {}).get("sections") or [])
    core, extras = _READERS[provider](type_, resource, fields, rules, bool(fields))
    facts = resource.get("facts") or {}
    if type_ == "bucket" and core.get("public") is None:
        core["public"] = facts.get("public")

    tags = {
        k: v
        for k, v in (resource.get("tags") or {}).items()
        if not k.startswith(("aws:", "goog-", "hidden-")) and not (provider == "oci" and "." in k)
    }
    if (
        tags
        and provider not in ("cloudflare", "vsphere")
        and not (provider == "gcp" and type_ in _NO_LABELS)
    ):  # Cloudflare has no tags; vSphere tags are a second API, not read
        name = "resource_labels" if provider == "gcp" and type_ == "kubernetes" else _TAGS[provider]
        extras[name] = tags
        if provider in ("digitalocean", "proxmox"):  # plain words there: `service:shop`, or `web`
            extras[name] = [f"{k}:{v}" if v else k for k, v in tags.items()]
    extras["_import_id"] = resource["native_id"]
    if provider != "aws":
        extras["_scope"] = resource.get("scope")
    return {
        "key": _key(resource["name"]),
        "type": type_,
        "provider": provider,
        "account_id": resource["account_id"],
        "region": resource.get("region") or "global",
        "core": {k: v for k, v in core.items() if v is not None},
        "extras": {k: v for k, v in extras.items() if v is not None},
        "links": [],
        "adopted_from": resource["id"],
    }


def _comparable(field: str, value):
    if field == "rules":
        return sorted(
            tuple(str(r.get(k) or "") for k in ("direction", "protocol", "ports", "peer", "action"))
            for r in value
        )
    if field == "domains":
        return sorted(value)
    return value


def _addressed(rule: tuple) -> bool:
    return "/" in rule[3] or ":" in rule[3]


def _same(field: str, wanted, found) -> bool:
    if field == "version":  # "16" is satisfied by 16.4: clouds apply minor versions themselves
        return found == wanted or str(found).startswith(f"{wanted}.")
    if field == "rules":
        wanted_, found_ = _comparable(field, wanted), _comparable(field, found)
        if not all(map(_addressed, wanted_)):
            # shortcut: a rule naming another block cannot be compared with the cloud's ids, so
            # only address rules must still be there and nothing new may be open to everyone;
            # pass the environment's native ids here when that matters
            opened = {r for r in found_ if r[3] in ("0.0.0.0/0", "::/0")}
            return set(filter(_addressed, wanted_)) <= set(found_) and opened <= set(wanted_)
    return _comparable(field, wanted) == _comparable(field, found)


def drift(definition: dict, live: dict) -> list[dict]:
    """`live` is `from_live` of the resource as it is now. Only values both sides have are
    compared: an empty one (a default left to the cloud, or a value it did not give) is none.
    Each `field` is the definition's path, so Keep writes the value where it was read."""
    found = []
    for part in ("core", "extras"):
        wanted, now = definition.get(part) or {}, live.get(part) or {}
        hidden = (live.get("extras") or {}).get("_rules")
        if part == "core" and hidden is not None:
            now = {**now, "rules": hidden}
        for field, value in wanted.items():
            if field.startswith("_") or now.get(field) in (None, "") or value in (None, ""):
                continue
            if _same(field, value, now[field]):
                continue
            found.append(
                {
                    "key": definition["key"],
                    "field": f"{part}.{field}",
                    "definition": value,
                    "live": now[field],
                }
            )
    return found
