"""`validate`: what is wrong with one definition, in plain words. Everything `render` writes has
passed here first, so this is also where user input is kept from becoming code."""

import ipaddress
import re

from omnikrux.infra.codegen import hetzner, proxmox

# a letter first and single hyphens, so `<key with _>__<suffix>` in the code reads back one way
KEY = re.compile(r"(?=.{1,40}$)[a-z](-?[a-z0-9])*")
PROVIDERS = ("aws", "azure", "gcp", "oci", "hetzner", "digitalocean", "cloudflare",
             "proxmox", "vsphere")  # fmt: skip
_ONPREM = {"proxmox": "Proxmox", "vsphere": "VMware"}
_BIG = ("aws", "azure", "gcp", "oci")  # the clouds with every neutral type
_CLOUDFLARE = ("dns_zone", "certificate")
_HETZNER = ("vm", "disk", "network", "firewall", "load_balancer", "certificate")
_PROXMOX = ("vm", "disk", "network", "firewall")
_VSPHERE = ("vm", "disk", "network")
_NAME = re.compile(r"[a-z_][a-z0-9_]*")
_META = {"provider", "count", "for_each", "depends_on", "lifecycle", "provisioner", "connection",
         "dynamic"}  # fmt: skip
_SECRET = re.compile(
    r"(^|_)(password|passwd|secret(_access)?(_key)?|access_?key|private_?key(_pem)?|token"
    r"|api_?key|credentials?|connection_?string)(_wo)?$"
)
_HUMP = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_PORTS = re.compile(r"(\d{1,5})(-(\d{1,5}))?")
_DOMAIN = re.compile(r"(\*\.)?([A-Za-z0-9_]([A-Za-z0-9_-]*[A-Za-z0-9_])?\.)+[A-Za-z0-9-]+\.?")

# type -> {core field: (what it must be, needed to create)}
CORE = {
    "vm": {"size": ("text", True), "image": ("text", True), "disk_gb": ("count", False),
           "public_ip": ("bool", False)},
    "disk": {"size_gb": ("count", True), "disk_type": ("text", False)},
    "network": {"cidr": ("cidr", True), "subnets": ("subnets", False)},
    "firewall": {"rules": ("rules", False)},
    "database": {"engine": ("engine", True), "version": ("text", True), "size": ("text", True),
                 "storage_gb": ("count", True), "backups_days": ("days", False),
                 "public": ("bool", False)},
    "bucket": {"public": ("bool", False), "versioning": ("bool", False),
               "encryption": ("bool", False)},
    "dns_zone": {"domain": ("domain", True), "records": ("records", False)},
    "load_balancer": {"scheme": ("scheme", True), "listeners": ("listeners", True)},
    "certificate": {"domains": ("domains", True), "validation": ("validation", False)},
    "kubernetes": {"version": ("text", True), "node_pools": ("pools", True)},
}  # fmt: skip
LINKS = {
    "vm": ("network", "firewall"),
    "disk": ("attach",),
    "firewall": ("network",),
    "database": ("network", "firewall"),
    "load_balancer": ("network", "firewall", "target"),
    "dns_zone": ("record",),
    "kubernetes": ("network",),
}
_NEEDS_NETWORK = {
    "vm": (*_BIG, "vsphere"),
    "kubernetes": _BIG,
    "load_balancer": ("aws", "oci"),
    "firewall": ("gcp", "oci"),
    "database": ("oci",),
}
# where a cloud can really apply a firewall link; elsewhere it would look protected and not be
_TAKES_FIREWALL = {
    "vm": tuple(p for p in PROVIDERS if p != "vsphere"),
    "database": ("aws",),
    "load_balancer": ("aws", "oci"),
}
_NEW_EXTRAS = {
    ("vsphere", "vm"): ("resource_pool_id", "datastore_id"),
    ("vsphere", "network"): ("distributed_virtual_switch_uuid",),
    ("azure", "certificate"): ("key_vault_id", "issuer_name"),
    ("oci", "certificate"): ("issuer_certificate_authority_id",),
    ("oci", "kubernetes"): ("node_image_id",),
}
# the plain words for what _NEW_EXTRAS asks for; the form (build/Form.tsx) says the same
_EXTRA_LABELS = {
    "resource_pool_id": "Resource pool",
    "datastore_id": "Datastore",
    "distributed_virtual_switch_uuid": "Distributed switch",
    "key_vault_id": "Key Vault id",
    "issuer_name": "Issuer name",
    "issuer_certificate_authority_id": "Certificate authority id",
    "node_image_id": "Node image id",
    "delegated_subnet_id": "Subnet delegated to the database",
    "private_dns_zone_id": "Private DNS zone id",
}
# what the provider needs of an adopted resource and may not have been read from the cloud
_ADOPTED_EXTRAS = {
    ("aws", "disk"): ("availability_zone",),
    ("aws", "firewall"): ("name", "description"),
    ("aws", "kubernetes"): ("role_arn", "vpc_config"),
    ("azure", "vm"): ("network_interface_ids", "os_disk", "admin_username"),
    ("azure", "bucket"): ("account_tier", "account_replication_type"),
    ("azure", "certificate"): ("key_vault_id", "certificate_policy"),
    ("azure", "kubernetes"): (
        "dns_prefix",
        "default_node_pool",
        "identity",
        "node_provisioning_profile",
    ),
    ("gcp", "vm"): ("boot_disk", "network_interface"),
    ("gcp", "firewall"): ("network",),
    ("oci", "vm"): ("availability_domain",),
    ("oci", "disk"): ("availability_domain",),
    ("oci", "firewall"): ("vcn_id",),
    ("oci", "database"): ("availability_domain", "subnet_id"),
    ("oci", "load_balancer"): ("subnet_ids",),
    ("oci", "certificate"): ("certificate_config",),
    ("oci", "kubernetes"): ("vcn_id",),
    ("digitalocean", "vm"): ("image",),
    ("digitalocean", "database"): ("node_count",),
    ("digitalocean", "kubernetes"): ("node_pool",),
}
_FROM_A_LINK = {"subnet_id", "subnet_ids", "vcn_id", "network", "vpc_config"}


_PART = re.compile(r"[a-z0-9-]{1,40}")
_VERSION = re.compile(r"v?\d[\w.+-]*")
_AMI = re.compile(r"(ami-[0-9a-f]{3,17}|resolve:ssm:\S+)")
_INSTANCE = re.compile(r"[a-z][a-z0-9-]*\.[a-z0-9-]+")
_DB_CLASS = re.compile(r"db\.[a-z0-9.-]+")


def secret_name(name: str) -> bool:
    """Whether an argument, variable or map key by this name holds a secret, however it is
    written (DB_PASSWORD, DbPassword, db-password). Also what a Build plan hides."""
    return bool(_SECRET.search(_HUMP.sub("_", name).replace("-", "_").lower()))


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _int(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _cidr(value) -> bool:
    if not isinstance(value, str) or "/" not in value:
        return False
    try:
        ipaddress.ip_network(value)
    except ValueError:
        return False
    return True


def _ports(value) -> bool:
    match = _PORTS.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return False
    low, high = int(match[1]), int(match[3] or match[1])
    return 1 <= low <= high <= 65535


def _items(value, field: str, problems: list):
    if not isinstance(value, list) or not all(isinstance(i, dict) for i in value):
        problems.append((field, "This must be a list."))
        return []
    return enumerate(value)


def _unique(seen: set, key, field: str, what: str, problems: list) -> None:
    if key in seen:
        problems.append((field, f"{what} is listed twice."))
    seen.add(key)


def _core(kind: str, value, field: str, provider: str, problems: list) -> None:
    def wrong(where: str, message: str) -> None:
        problems.append((f"{field}{where}", message))

    if kind == "text" and not _text(value):
        wrong("", "Type a value.")
    elif kind == "bool" and not isinstance(value, bool):
        wrong("", "Choose yes or no.")
    elif kind == "count" and not _int(value, 1, 1_000_000):
        wrong("", "Use a whole number of 1 or more.")
    elif kind == "days" and not _int(value, 0, 365):
        wrong("", "Use a number of days from 0 to 365.")
    elif kind == "cidr" and not _cidr(value):
        wrong("", "Use an address range such as 10.0.0.0/16.")
    elif kind == "engine" and value not in ("postgres", "mysql"):
        wrong("", "Choose postgres or mysql.")
    elif kind == "scheme" and value not in ("http", "tcp"):
        wrong("", "Choose http or tcp.")
    elif kind == "validation" and value != "dns":
        wrong("", "Certificates are validated with DNS.")
    elif kind == "domain" and not (isinstance(value, str) and _DOMAIN.fullmatch(value)):
        wrong("", "Use a domain name such as example.com.")
    elif kind == "domains":
        if not isinstance(value, list) or not value:
            wrong("", "List at least one domain.")
        elif not all(isinstance(d, str) and _DOMAIN.fullmatch(d) for d in value):
            wrong("", "Use domain names such as shop.example.com.")
    elif kind == "subnets":
        seen: set = set()
        for i, s in _items(value, field, problems):
            name = s.get("name")
            if not (isinstance(name, str) and _PART.fullmatch(name)):
                wrong(f".{i}.name", "Use small letters, digits and hyphens.")
            _unique(seen, name, f"{field}.{i}.name", "This subnet name", problems)
            if not _cidr(s.get("cidr")):
                wrong(f".{i}.cidr", "Use an address range such as 10.0.1.0/24.")
            if s.get("zone") is not None and not isinstance(s["zone"], str):
                wrong(f".{i}.zone", "Type a zone name.")
    elif kind == "rules":
        for i, r in _items(value, field, problems):
            if r.get("direction") not in ("in", "out"):
                wrong(f".{i}.direction", "Choose in or out.")
            if r.get("protocol") not in ("tcp", "udp", "icmp", "all"):
                wrong(f".{i}.protocol", "Choose tcp, udp, icmp or all.")
            elif r["protocol"] == "all" and provider in ("hetzner", "digitalocean"):
                name = "Hetzner" if provider == "hetzner" else "DigitalOcean"
                wrong(f".{i}.protocol", f"{name} has no rule for all: add tcp, udp and icmp.")
            ports = r.get("ports") or ""
            if ports and (r.get("protocol") not in ("tcp", "udp") or not _ports(ports)):
                wrong(f".{i}.ports", "Use one port (443) or a range (8000-8100), for tcp or udp.")
            if not _text(r.get("peer")):
                wrong(f".{i}.peer", "Say which addresses or which block this rule is about.")
            elif "/" in r["peer"] and not _cidr(r["peer"]):
                wrong(f".{i}.peer", "Use an address range such as 10.0.0.0/16.")
            if r.get("action") not in ("allow", "deny"):
                wrong(f".{i}.action", "Choose allow or deny.")
            elif r["action"] == "deny" and provider in ("aws", "oci", "hetzner", "digitalocean"):
                wrong(f".{i}.action", "This cloud's firewall only has allow rules.")
    elif kind == "records":
        seen = set()
        for i, r in _items(value, field, problems):
            if r.get("name") is not None and not isinstance(r["name"], str):
                wrong(f".{i}.name", "Type the record name.")
            if not (isinstance(r.get("type"), str) and re.fullmatch(r"[A-Z]{1,10}", r["type"])):
                wrong(f".{i}.type", "Choose a record type such as A or CNAME.")
            if not _int(r.get("ttl"), 1, 604800):
                wrong(f".{i}.ttl", "Use a time in seconds, such as 300.")
            values = r.get("values")
            if not isinstance(values, list) or not values or not all(_text(v) for v in values):
                wrong(f".{i}.values", "Give at least one value.")
            _unique(seen, (str(r.get("name")), str(r.get("type"))), f"{field}.{i}.name",
                    "This record", problems)  # fmt: skip
    elif kind == "listeners":
        seen = set()
        for i, x in _items(value, field, problems):
            if not _int(x.get("port"), 1, 65535):
                wrong(f".{i}.port", "Use a port from 1 to 65535.")
            _unique(seen, str(x.get("port")), f"{field}.{i}.port", "This port", problems)
            if str(x.get("protocol")).lower() not in ("http", "https", "tcp", "udp"):
                wrong(f".{i}.protocol", "Choose http, https, tcp or udp.")
            elif str(x["protocol"]).lower() == "https" and not x.get("certificate_key"):
                wrong(f".{i}.certificate_key", "An https listener needs a certificate.")
            if x.get("certificate_key") is not None and not isinstance(x["certificate_key"], str):
                wrong(f".{i}.certificate_key", "Choose a certificate.")
    elif kind == "pools":
        seen = set()
        for i, p in _items(value, field, problems):
            name = p.get("name")
            if not (isinstance(name, str) and _PART.fullmatch(name)):
                wrong(f".{i}.name", "Use small letters, digits and hyphens.")
            _unique(seen, name, f"{field}.{i}.name", "This pool name", problems)
            if not _text(p.get("size")):
                wrong(f".{i}.size", "Type the node size.")
            if not _int(p.get("min"), 0, 1000):
                wrong(f".{i}.min", "Use a number of nodes from 0 to 1000.")
            elif not _int(p.get("max"), max(p["min"], 1), 1000):
                wrong(f".{i}.max", "Use at least the minimum, and at least 1.")


_NO_SECRETS = "Passwords and keys are never written into the code."


def _arguments(data: dict, field: str, problems: list) -> None:
    """Extras become provider arguments: names must be plain, and no meta argument or secret."""
    for name, value in data.items():
        where = f"{field}.{name}"
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in _META:
            problems.append((where, "This is not a provider argument OmniKrux can write."))
        elif secret_name(name) and not isinstance(value, bool):  # yes/no flags are not secrets
            problems.append((where, _NO_SECRETS))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    _arguments(item, where, problems)
        elif isinstance(value, dict):
            _map_keys(value, where, problems)


def _map_keys(value, field: str, problems: list) -> None:
    """A map's keys are free text (tags, metadata), but a secret may not hide under one."""
    if isinstance(value, list):
        for item in value:
            _map_keys(item, field, problems)
    elif isinstance(value, dict):
        for name, item in value.items():
            if secret_name(str(name)) and not isinstance(item, bool):
                problems.append((f"{field}.{name}", _NO_SECRETS))
            else:
                _map_keys(item, f"{field}.{name}", problems)


def _cloud(provider: str, type_: str, core: dict, problems: list) -> None:
    """What one cloud cannot do with an otherwise good value."""
    if (provider, type_) == ("azure", "load_balancer"):
        for x in core.get("listeners") or []:
            if isinstance(x, dict) and x.get("certificate_key"):
                said = "An Azure load balancer passes traffic through; it holds no certificate."
                problems.append(("core.listeners", said))
    if (provider, type_) == ("azure", "dns_zone"):
        for r in core.get("records") or []:
            if isinstance(r, dict) and r.get("type") not in ("A", "AAAA", "CNAME", "TXT"):
                problems.append(("core.records", "On Azure use A, AAAA, CNAME or TXT records."))
    if (provider, type_) == ("aws", "load_balancer") and core.get("scheme"):
        fits = ("http", "https") if core["scheme"] == "http" else ("tcp", "udp")
        for x in core.get("listeners") or []:
            if str(x.get("protocol")).lower() not in fits:
                said = f"With {core['scheme']} use {' or '.join(fits)} listeners."
                problems.append(("core.listeners", said))
    types = ("lower_cost", "balanced", "higher_performance", None)
    if (provider, type_) == ("oci", "disk") and core.get("disk_type") not in types:
        problems.append(("core.disk_type", "Choose lower_cost, balanced or higher_performance."))
    if (provider, type_) == ("hetzner", "vm") and core.get("disk_gb"):
        problems.append(("core.disk_gb", "On Hetzner the disk comes with the server type."))
    if (provider, type_) == ("hetzner", "disk") and core.get("disk_type") not in (
        "ext4",
        "xfs",
        None,
    ):
        problems.append(("core.disk_type", "Choose ext4 or xfs."))
    if (provider, type_) == ("hetzner", "network"):
        zones = sorted(set(hetzner._ZONES.values()))
        for s in core.get("subnets") or []:
            if isinstance(s, dict) and s.get("zone") and s["zone"] not in zones:
                problems.append(("core.subnets", f"Use the zone {', '.join(zones)}, or none."))
    if (provider, type_) == ("oci", "load_balancer"):
        for x in core.get("listeners") or []:
            if str(x.get("protocol")).lower() == "udp":
                problems.append(("core.listeners", "Use http, https or tcp listeners here."))
    if (provider, type_) in (("gcp", "load_balancer"), ("hetzner", "load_balancer")):
        fits = ("http", "https") if core.get("scheme") == "http" else ("tcp",)
        for x in core.get("listeners") or []:
            if str(x.get("protocol")).lower() not in fits:
                problems.append(("core.listeners", f"Use {' or '.join(fits)} listeners here."))
    if provider == "digitalocean":
        _digitalocean(type_, core, problems)
    if provider == "proxmox":
        _proxmox(type_, core, problems)
    if provider == "vsphere":
        _vsphere(type_, core, problems)
    if (provider, type_) == ("oci", "database") and core.get("public"):
        problems.append(("core.public", "An Oracle database here has no public address."))


def _proxmox(type_: str, core: dict, problems: list) -> None:
    if type_ == "vm":
        if not proxmox.SIZE.fullmatch(str(core.get("size"))):
            problems.append(("core.size", "Give cores x GiB of memory, such as 2x4."))
        if core.get("public_ip"):
            problems.append(("core.public_ip", "Proxmox hands out no public addresses."))
    if type_ == "disk" and core.get("disk_type") not in ("raw", "qcow2", "vmdk", None):
        problems.append(("core.disk_type", "Choose raw, qcow2 or vmdk."))


def _vsphere(type_: str, core: dict, problems: list) -> None:
    if type_ == "vm":
        if not proxmox.SIZE.fullmatch(str(core.get("size"))):
            problems.append(("core.size", "Give cores x GiB of memory, such as 2x4."))
        if core.get("public_ip"):
            problems.append(("core.public_ip", "VMware hands out no public addresses."))
    if type_ == "disk" and core.get("disk_type"):
        problems.append(("core.disk_type", "A VMware disk takes its format from the datastore."))


def _digitalocean(type_: str, core: dict, problems: list) -> None:
    if type_ == "vm" and core.get("disk_gb"):
        problems.append(("core.disk_gb", "On DigitalOcean the disk comes with the droplet size."))
    if type_ == "vm" and core.get("public_ip") is False:
        problems.append(("core.public_ip", "A droplet here always has a public address."))
    if type_ == "disk" and core.get("disk_type") not in ("ext4", "xfs", None):
        problems.append(("core.disk_type", "Choose ext4 or xfs."))
    if type_ == "network" and core.get("subnets"):
        problems.append(("core.subnets", "A DigitalOcean VPC has no subnets."))
    if type_ == "database" and core.get("backups_days") is not None:
        problems.append(("core.backups_days", "DigitalOcean keeps 7 days of backups; leave empty."))
    if type_ == "bucket" and core.get("encryption") is False:
        problems.append(("core.encryption", "Spaces always encrypts what it holds."))


def _formats(provider: str, type_: str, region: str, core: dict, problems: list) -> None:
    """Values a cloud would only refuse at apply time. Not for adopted ones: the cloud has those."""

    def check(value, pattern, field: str, message: str) -> None:
        if isinstance(value, str) and value and not pattern.fullmatch(value):
            problems.append((field, message))

    aws = provider == "aws"
    if type_ == "database":
        check(core.get("version"), _VERSION, "core.version", "Use a version number such as 16.")
    # GKE and DigitalOcean also take "latest"
    if type_ == "kubernetes" and core.get("version") != "latest":
        check(core.get("version"), _VERSION, "core.version", "Use a version number such as 1.33.")
    if aws and type_ == "vm":
        check(
            core.get("image"),
            _AMI,
            "core.image",
            "Use the system image id for this region (it starts with ami-).",
        )
        check(core.get("size"), _INSTANCE, "core.size", "Use an instance type such as t3.micro.")
    if aws and type_ == "database":
        check(core.get("size"), _DB_CLASS, "core.size", "Use a class such as db.t3.micro.")
    if type_ == "kubernetes" and aws:
        for i, pool in enumerate(core.get("node_pools") or []):
            said = "Use an instance type such as t3.medium."
            check(pool.get("size"), _INSTANCE, f"core.node_pools.{i}.size", said)
    if type_ == "network":
        _ranges(provider, region, core, problems)


def _ranges(provider: str, region: str, core: dict, problems: list) -> None:
    """Subnets sit inside the network, apart from each other, in a zone of its region."""
    whole = ipaddress.ip_network(core["cidr"]) if _cidr(core.get("cidr")) else None
    seen: list = []
    for i, s in enumerate(core.get("subnets") or []):
        part = ipaddress.ip_network(s["cidr"])
        # Google never gets the network's range: each subnet stands on its own
        outside = whole and (part.version != whole.version or not part.subnet_of(whole))
        if outside and provider != "gcp":
            said = f"This is outside the network's range {whole}."
            problems.append((f"core.subnets.{i}.cidr", said))
        if any(part.version == other.version and part.overlaps(other) for other in seen):
            said = "This overlaps another subnet's range."
            problems.append((f"core.subnets.{i}.cidr", said))
        seen.append(part)
        zone = s.get("zone")
        if provider == "aws" and zone and not (zone.startswith(region) and zone != region):
            said = f"Use a zone of {region}, such as {region}a, or leave it empty."
            problems.append((f"core.subnets.{i}.zone", said))


# the names the Build form gives each field; a list's items are counted from 1
_LABELS = {
    "key": "Name", "account_id": "Account", "region": "Region", "links": "Links",
    "cidr": "Address range", "subnets": "Subnet", "rules": "Rule", "size": "Size",
    "image": "Image", "disk_gb": "System disk", "public_ip": "Public address", "size_gb": "Size",
    "disk_type": "Disk type", "engine": "Engine", "version": "Version", "storage_gb": "Storage",
    "backups_days": "Backups", "public": "Open to the internet", "versioning": "Versioning",
    "encryption": "Encryption", "scheme": "Scheme", "listeners": "Listener", "port": "Port",
    "protocol": "Protocol", "certificate_key": "Certificate", "domains": "Domains",
    "validation": "Proof", "domain": "Domain", "records": "Record", "name": "Name",
    "type": "Type", "ttl": "TTL", "values": "Values", "node_pools": "Node pool",
    "min": "Fewest nodes", "max": "Most nodes", "direction": "Direction", "ports": "Ports",
    "peer": "From or to", "action": "Action", "zone": "Zone",
}  # fmt: skip


def field_label(path: str) -> str:
    """core.subnets.0.cidr as the form says it: Subnet 1, Address range."""
    extra = str(path).removeprefix("extras.")
    if extra in _EXTRA_LABELS:  # only these: an argument called "key" or "size" is not the form's
        return _EXTRA_LABELS[extra]
    out: list[str] = []
    for part in str(path).removeprefix("core.").split("."):
        if part.isdigit() and out:
            out[-1] += f" {int(part) + 1}"
        else:
            out.append(_LABELS.get(part, part))
    return ", ".join(out)


def _subnets(definition: dict, defs: dict, problems: list) -> None:
    """What a linked network lacks. Without it the cloud picks its default network, or an
    apply never ends."""
    type_, provider = definition["type"], definition["provider"]
    if type_ not in ("vm", "database") or _text((definition.get("extras") or {}).get("subnet_id")):
        return
    for link in definition.get("links") or []:
        network = defs.get(link["to"]) if link["kind"] == "network" else None
        if not isinstance(network, dict):
            continue
        listed = (network.get("core") or {}).get("subnets")
        listed = [s for s in listed if isinstance(s, dict)] if isinstance(listed, list) else []
        if type_ == "vm" and not listed and provider not in ("digitalocean", *_ONPREM):
            problems.append(("links", "That network has no subnet. Add one to it first."))
        elif type_ == "database" and provider == "aws":
            # a subnet without a zone takes turns, as codegen/aws.py writes them
            # the region is cut off, so "us-east-1a" and "a" match and a Local Zone keeps its name
            zones = {
                re.sub(r"^[a-z]+(-[a-z]+)+-\d(?=[a-z]$)", "", str(s.get("zone") or "ab"[i % 2]))
                for i, s in enumerate(listed)
            }
            if len(zones) < 2:
                said = "A database needs a network with subnets in two zones."
                problems.append(("links", said))


def validate(definition: dict, defs: dict | None = None) -> list[dict]:
    """`defs` are the environment's definitions by key, for what a linked one lacks."""
    problems: list[tuple[str, str]] = []
    key, type_, provider = (definition.get(k) for k in ("key", "type", "provider"))
    if not (isinstance(key, str) and KEY.fullmatch(key)):
        problems.append(
            ("key", "Start with a letter; small letters, digits and single hyphens, up to 40.")
        )
    if type_ not in CORE:
        problems.append(("type", "OmniKrux cannot build this type."))
    if provider not in PROVIDERS:
        problems.append(
            (
                "provider",
                (
                    "Choose AWS, Azure, Google Cloud, Oracle, Hetzner, DigitalOcean, Cloudflare, "
                    "Proxmox or VMware."
                ),
            )
        )
    if provider == "hetzner" and type_ in CORE and type_ not in _HETZNER:
        problems.append(("type", "Hetzner has no such block."))
    if provider == "cloudflare" and type_ in CORE and type_ not in _CLOUDFLARE:
        problems.append(("type", "Cloudflare has no such block."))
    if provider == "proxmox" and type_ in CORE and type_ not in _PROXMOX:
        problems.append(("type", "Proxmox has no such block."))
    if provider == "vsphere" and type_ in CORE and type_ not in _VSPHERE:
        problems.append(("type", "VMware has no such block."))
    if provider in _ONPREM and definition.get("adopted_from"):
        said = f"Build creates new {_ONPREM[provider]} resources. Take over an existing one with "
        problems.append(("type", said + "Split, then Write the code."))
    if not _text(definition.get("account_id")):
        problems.append(("account_id", "Choose a cloud account."))
    if not _text(definition.get("region")):
        problems.append(("region", "Choose a region."))
    core, extras = definition.get("core") or {}, definition.get("extras") or {}
    links = definition.get("links") or []
    if not isinstance(core, dict) or not isinstance(extras, dict) or not isinstance(links, list):
        problems.append(("core", "This definition is not readable."))
        return [{"field": f, "message": m} for f, m in problems]
    if problems:
        return [{"field": f, "message": m} for f, m in problems]
    adopted = bool(definition.get("adopted_from"))
    fields = CORE[type_]
    for name in core:
        if name not in fields:
            problems.append((f"core.{name}", "This type has no such field."))
    for name, (kind, needed) in fields.items():
        value = core.get(name)
        if value is None or value == "":
            # a VMware port group has no address range of its own
            if needed and not adopted and (provider, name) != ("vsphere", "cidr"):
                problems.append((f"core.{name}", "This is needed."))
        else:
            _core(kind, value, f"core.{name}", provider, problems)
    if not problems:
        _cloud(provider, type_, core, problems)
    # shortcut: a value edited on an adopted resource is not checked, when one bites
    if not problems and not adopted:
        _formats(provider, type_, definition["region"], core, problems)
    _arguments({k: v for k, v in extras.items() if not str(k).startswith("_")}, "extras", problems)
    for name in ("_scope", "_import_id"):
        if name in extras and not _text(extras[name]):
            problems.append((f"extras.{name}", "This is not readable."))
    kinds = set()
    for link in links:
        if (
            not isinstance(link, dict)
            or link.get("kind") not in LINKS.get(type_, ())
            or not isinstance(link.get("to"), str)
        ):
            problems.append(("links", "This connection is not possible for this type."))
        else:
            kinds.add(link["kind"])
    private = (provider, type_) == ("gcp", "database") and not core.get("public")
    if private and not adopted and "network" not in kinds:
        problems.append(("links", "Connect this to a network, or open it to the internet."))
    if "firewall" in kinds and provider not in _TAKES_FIREWALL.get(type_, ()):
        problems.append(("links", "This cloud cannot put a firewall on this."))
    if adopted and "firewall" in kinds and (provider, type_) == ("gcp", "vm"):
        said = "A firewall here would remove the network tags this machine already has."
        problems.append(("links", said))
    if adopted:
        for name in _ADOPTED_EXTRAS.get((provider, type_), ()):
            if name not in extras and not (name in _FROM_A_LINK and "network" in kinds):
                said = f"OmniKrux could not read its {name.replace('_', ' ')}."
                problems.append((f"extras.{name}", said))
        if provider == "azure" and "resource_group_name" not in extras:
            said = "OmniKrux could not read its resource group."
            problems.append(("extras.resource_group_name", said))
        image = core.get("image") or extras.get("source_image_reference")
        if (provider, type_) == ("azure", "vm") and not (image or extras.get("source_image_id")):
            problems.append(("extras.source_image_id", "OmniKrux could not read its image."))
    else:
        alone = core.get("public_ip") is False and "network" not in kinds
        if (provider, type_) == ("hetzner", "vm") and alone:
            problems.append(("links", "Without a public address, connect this to a network."))
        unlimited = "network" not in kinds and not core.get("public")
        if (provider, type_) == ("digitalocean", "database") and unlimited:
            said = "Connect this to a network, so only its addresses may connect."
            problems.append(("links", said))
        if (provider, type_) == ("vsphere", "disk") and "attach" not in kinds:
            problems.append(("links", "Attach this to a VM."))
        if provider in _NEEDS_NETWORK.get(type_, ()) and "network" not in kinds:
            problems.append(("links", "Connect this to a network."))
        needed = _NEW_EXTRAS.get((provider, type_), ())
        private = "network" in kinds and not core.get("public")
        if (provider, type_) == ("azure", "database") and private:
            # a private flexible server needs a subnet delegated to it and a private DNS zone
            needed = ("delegated_subnet_id", "private_dns_zone_id")
        for name in needed:
            if not _text(extras.get(name)):
                problems.append((f"extras.{name}", f"{_EXTRA_LABELS[name]} is needed."))
        if defs and not problems:
            _subnets(definition, defs, problems)
    return [{"field": f, "message": m} for f, m in problems]
