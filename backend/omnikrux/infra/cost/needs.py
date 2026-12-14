"""What one definition is billed for: price list keys and how many of each a month holds. Pure; the
keys mean something to `fetch` only. Usage (traffic, requests, DNS queries) is never guessed."""

import math
import re
from dataclasses import dataclass, field

from omnikrux.infra.codegen.azure import _STORAGE_MB
from omnikrux.infra.codegen.oci import _VPUS

HOURS = 730


@dataclass
class Needs:
    items: list[tuple[str, float]] = field(default_factory=list)  # (price key, units a month)
    reason: str | None = None  # why there is no price
    usage: bool = False  # more is billed by use
    unit: str | None = None  # the price key whose unit price is shown for that use
    note: str | None = None  # what the number leaves out


ZONE_FEE = "DNS zone fee not included"


class NoPrice(Exception):
    pass


def needs(d: dict) -> Needs:
    if d.get("provider") == "hetzner":  # no reader yet, so not even its free types read $0
        return Needs(reason="Hetzner prices are not read yet")
    if d.get("provider") in ("proxmox", "vsphere"):  # your own hardware: nothing is billed
        return Needs(reason="No cost data for on-premises")
    if d.get("provider") == "cloudflare":  # zones, records and certificates are billed per plan
        return Needs(reason="Cloudflare lists no prices through its API")
    out = Needs()
    try:
        _FOR[d["type"]](d, d.get("core") or {}, out)
    except NoPrice as exc:
        return Needs(reason=str(exc))
    except (KeyError, TypeError, ValueError):
        return Needs(reason="type not priced yet")
    return out


def region(d: dict) -> str:
    """The region prices are listed for: Google names a zone where the others name a region."""
    where = d.get("region") or "global"
    return re.sub(r"^(.+-.+\d)-[a-z]$", r"\1", where) if d.get("provider") == "gcp" else where


def _need(core: dict, name: str, said: str):
    if core.get(name) in (None, ""):
        raise NoPrice(f"{said} is not known")
    return core[name]


def _compute(d: dict, size: str, nodes: float, out: Needs, shape: list | None = None) -> None:
    """`nodes` machines of one size running the whole month."""
    provider, hours = d["provider"], HOURS * nodes
    if provider == "aws":
        out.items.append((f"ec2:{size}", hours))
    elif provider == "azure":
        out.items.append((f"vm:{size}", hours))
    elif provider == "digitalocean":  # a size's monthly price covers its disk
        out.items.append((f"do:{size}", nodes))
    elif provider == "gcp":
        family, cpus, ram = gcp_machine(size)
        out.items += [(f"core:{family}", cpus * hours), (f"ram:{family}", ram * hours)]
    else:
        cpu_part, ram_part, cpus, ram = oci_shape(size, shape)
        out.items.append((cpu_part, cpus * hours))
        if ram_part:
            out.items.append((ram_part, ram * hours))


_GCP_RAM = {  # GB of memory for each vCPU
    ("e2", "standard"): 4, ("e2", "highmem"): 8, ("e2", "highcpu"): 1,
    ("n1", "standard"): 3.75, ("n1", "highmem"): 6.5, ("n1", "highcpu"): 0.9,
    ("n2", "standard"): 4, ("n2", "highmem"): 8, ("n2", "highcpu"): 1,
    ("n2d", "standard"): 4, ("n2d", "highmem"): 8, ("n2d", "highcpu"): 1,
}  # fmt: skip


def gcp_machine(size: str) -> tuple[str, float, float]:
    shared = {"e2-micro": (0.25, 1), "e2-small": (0.5, 2), "e2-medium": (1, 4)}
    if size in shared:
        return "e2", *shared[size]
    match = re.fullmatch(r"([a-z]\d[a-z]?)-([a-z]+)-(\d+)", size)
    if not match or (match[1], match[2]) not in _GCP_RAM:
        raise NoPrice(f"the size {size} is not priced yet")
    cpus = int(match[3])
    return match[1], cpus, cpus * _GCP_RAM[match[1], match[2]]


_OCI_FLEX = {  # shape -> (OCPU part number, memory part number)
    "VM.Standard.E3.Flex": ("B92306", "B92307"), "VM.Standard.E4.Flex": ("B93113", "B93114"),
    "VM.Standard.E5.Flex": ("B97384", "B97385"), "VM.Standard.E6.Flex": ("B111129", "B111130"),
    "VM.Standard.A1.Flex": ("B93297", "B93298"), "VM.Standard.A2.Flex": ("B109529", "B109530"),
    "VM.Standard3.Flex": ("B94176", "B94177"), "VM.Optimized3.Flex": ("B93311", "B93312"),
}  # fmt: skip


def oci_shape(size: str, config: list | dict | None) -> tuple[str, str | None, float, float]:
    if size in _OCI_FLEX:
        given = (config[0] if isinstance(config, list) and config else config) or {}
        # the same start size codegen gives a flexible shape
        return (*_OCI_FLEX[size], given.get("ocpus", 1), given.get("memory_in_gbs", 8))
    if match := re.fullmatch(r"VM\.Standard\.E2\.(\d+)", size):
        return "B90425", None, int(match[1]), 0
    raise NoPrice(f"the shape {size} is not priced yet")


def _azure_disk(kind: str, gb: float) -> str:
    """Azure bills managed disks by the tier the size falls in, not by the GB."""
    tiers = [(1, 4), (2, 8), (3, 16), (4, 32), (6, 64), (10, 128), (15, 256), (20, 512),
             (30, 1024), (40, 2048), (50, 4096), (60, 8192), (70, 16384), (80, 32767)]  # fmt: skip
    letter, _, copies = kind.partition("_")
    letter = {"Premium": "P", "StandardSSD": "E", "Standard": "S"}.get(letter)
    if letter is None or copies not in ("LRS", "ZRS"):
        raise NoPrice(f"the disk type {kind} is not priced yet")
    for number, size in tiers:
        if gb <= size and not (letter == "S" and number < 4):
            return f"disk:{letter}{number} {copies}"
    raise NoPrice("the disk is larger than any tier")


def _disk(provider: str, kind: str | None, gb: float, out: Needs) -> None:
    if provider == "digitalocean":
        raise NoPrice("DigitalOcean lists no volume prices through its API")
    if provider == "aws":
        kind = kind or "gp2"
        out.items.append((f"ebs:{kind}", gb))
        if kind in ("io1", "io2"):
            out.usage, out.note = True, "without provisioned IOPS"
    elif provider == "azure":
        if not kind:
            raise NoPrice("the disk type is not set")
        out.items.append((_azure_disk(kind, gb), 1))
    elif provider == "gcp":
        out.items.append((f"pd:{kind or 'pd-standard'}", gb))
    else:
        if kind and kind not in _VPUS:
            raise NoPrice(f"the disk type {kind} is not priced yet")
        out.items += [("B91961", gb), ("B91962", gb * _VPUS[kind or "balanced"])]


def _vm(d: dict, core: dict, out: Needs) -> None:
    if "windows" in str(core.get("image", "")).lower():
        raise NoPrice("Windows machines are not priced yet")
    # shortcut: Linux price and no public IP address charge, add them when screens offer Windows
    size = _need(core, "size", "the size")
    _compute(d, size, 1, out, (d.get("extras") or {}).get("shape_config"))
    gb = core.get("disk_gb")
    if d["provider"] == "digitalocean":
        return
    if not gb:
        out.note = "without the boot disk"
        return
    # shortcut: an AWS root disk takes its type from the image, gp3 is what current images use
    kind = {"aws": "gp3", "azure": "StandardSSD_LRS"}.get(d["provider"])
    _disk(d["provider"], kind, gb, out)


def _disk_block(d: dict, core: dict, out: Needs) -> None:
    _disk(d["provider"], core.get("disk_type"), _need(core, "size_gb", "the size"), out)


def _database(d: dict, core: dict, out: Needs) -> None:
    provider = d["provider"]
    if provider == "digitalocean":
        raise NoPrice("DigitalOcean lists no database prices through its API")
    engine, size = _need(core, "engine", "the engine"), _need(core, "size", "the size")
    gb = core.get("storage_gb")
    if provider == "aws":
        out.items.append((f"rds:{engine}:{size}", HOURS))
        storage = (f"rds-storage:{engine}", gb)
    elif provider == "azure":
        out.items.append((f"db:{engine}:{size}", HOURS))
        if gb and engine == "postgres":  # Azure sells these sizes only, as codegen rounds
            gb = next((s for s in _STORAGE_MB if s >= gb * 1024), _STORAGE_MB[-1]) / 1024
        storage = (f"db-storage:{engine}", gb)
    elif provider == "gcp":
        if size in ("db-f1-micro", "db-g1-small"):
            out.items.append((f"sql-shared:{engine}:{size}", HOURS))
        elif match := re.fullmatch(r"db-custom-(\d+)-(\d+)", size):
            out.items += [(f"sql-core:{engine}", int(match[1]) * HOURS),
                          (f"sql-ram:{engine}", int(match[2]) / 1024 * HOURS)]  # fmt: skip
        else:
            raise NoPrice(f"the size {size} is not priced yet")
        storage = (f"sql-disk:{engine}", gb)
    else:
        if engine != "mysql":
            raise NoPrice("Oracle's PostgreSQL service is not priced yet")
        match = re.fullmatch(r"MySQL\.(\d+)", size)
        if not match:
            raise NoPrice(f"the shape {size} is not priced yet")
        out.items.append(("B108030", int(match[1]) * HOURS))
        storage = ("B92426", gb)
    if gb:
        out.items.append((storage[0], storage[1]))
    else:
        out.note = "without storage"


def _kubernetes(d: dict, core: dict, out: Needs) -> None:
    provider = d["provider"]
    zones = 1
    if provider == "aws":
        out.items.append(("eks", HOURS))
    elif provider == "gcp":
        out.items.append(("gke", HOURS))
        # a regional cluster runs each pool's count in three zones
        zones = 3 if region(d) == d.get("region") else 1
    # Azure's Free tier and Oracle's basic cluster, which codegen makes, cost nothing
    for pool in core.get("node_pools") or []:
        count = math.ceil(_need(pool, "min", "the node count")) * zones
        if count:
            _compute(d, _need(pool, "size", "the node size"), count, out)
    out.note = "without node disks"


def _load_balancer(d: dict, core: dict, out: Needs) -> None:
    provider = d["provider"]
    if provider == "digitalocean":
        raise NoPrice("DigitalOcean lists no load balancer prices through its API")
    http = core.get("scheme") == "http"
    out.usage = True
    if provider == "aws":
        out.items.append((f"elb:{'application' if http else 'network'}", HOURS))
    elif provider == "azure":
        out.items.append(("lb", HOURS))
    elif provider == "gcp":
        out.items.append((f"lb:{'global' if http else 'regional'}", HOURS))
    else:  # flexible shape at the 10 Mbps codegen asks for
        out.items += [("B93030", HOURS), ("B93031", 10 * HOURS)]


def _bucket(d: dict, core: dict, out: Needs) -> None:
    if d["provider"] == "digitalocean":
        raise NoPrice("DigitalOcean lists no Spaces prices through its API")
    out.usage = True
    out.unit = {"aws": "s3", "azure": "blob", "gcp": "gcs", "oci": "B91628"}[d["provider"]]


def _dns_zone(d: dict, core: dict, out: Needs) -> None:
    # shortcut: no unit price for zones and queries, add one when someone asks
    if d["provider"] != "digitalocean":  # its DNS is free
        out.usage, out.note = True, ZONE_FEE


def _free(d: dict, core: dict, out: Needs) -> None:
    pass


_FOR = {
    "vm": _vm, "disk": _disk_block, "database": _database, "kubernetes": _kubernetes,
    "load_balancer": _load_balancer, "bucket": _bucket, "dns_zone": _dns_zone,
    "network": _free, "firewall": _free, "certificate": _free,
}  # fmt: skip
