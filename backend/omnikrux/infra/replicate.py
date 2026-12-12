"""Replicate: definitions of one environment made ready for another account, region or cloud.
Pure functions, no network. `clone` keeps the neutral core, maps sizes to the nearest size of
the target cloud, drops what cannot travel (listed as "not carried over") and never copies a
secret (secrets are not in definitions; the plan makes new ones)."""

import copy
from collections import Counter
from dataclasses import dataclass, field

from omnikrux.infra.codegen.check import _TAKES_FIREWALL

CLOUD_NAMES = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud", "oci": "Oracle Cloud",
               "hetzner": "Hetzner", "digitalocean": "DigitalOcean", "proxmox": "Proxmox",
               "vsphere": "VMware"}  # fmt: skip
# Hetzner sells six of the ten types (see codegen.check)
HETZNER = ("vm", "disk", "network", "firewall", "load_balancer", "certificate")
# images are only the same across regions where the cloud shares them
IMAGES_BY_REGION = ("aws", "oci")

# nearest size by step, smallest first: aws, azure, gcp, oci, hetzner, digitalocean
# shortcut: a fixed list of common sizes (an unlisted size asks the user to pick), grow it as
# clouds change; Oracle's flexible shapes have one name, so every step maps to it
_VM = [
    ("t3.micro", "Standard_B1s", "e2-micro", "VM.Standard.E4.Flex", "cx22", "s-1vcpu-1gb"),
    ("t3.small", "Standard_B1ms", "e2-small", "VM.Standard.E4.Flex", "cx22", "s-1vcpu-2gb"),
    ("t3.medium", "Standard_B2s", "e2-medium", "VM.Standard.E4.Flex", "cx32", "s-2vcpu-4gb"),
    ("m6i.large", "Standard_D2s_v5", "n2-standard-2", "VM.Standard.E4.Flex", "cx42", "s-4vcpu-8gb"),
    (
        "m6i.xlarge",
        "Standard_D4s_v5",
        "n2-standard-4",
        "VM.Standard.E4.Flex",
        "cx52",
        "s-8vcpu-16gb",
    ),
]
_DB = [
    (
        "db.t3.micro",
        "B_Standard_B1ms",
        "db-f1-micro",
        "MySQL.VM.Standard.E4.1.8GB",
        None,
        "db-s-1vcpu-1gb",
    ),
    (
        "db.t3.small",
        "B_Standard_B2s",
        "db-g1-small",
        "MySQL.VM.Standard.E4.1.8GB",
        None,
        "db-s-1vcpu-2gb",
    ),
    (
        "db.t4g.medium",
        "GP_Standard_D2s_v3",
        "db-custom-1-3840",
        "MySQL.VM.Standard.E4.1.8GB",
        None,
        "db-s-2vcpu-4gb",
    ),
    (
        "db.m6g.large",
        "GP_Standard_D4s_v3",
        "db-custom-2-7680",
        "MySQL.VM.Standard.E4.2.32GB",
        None,
        "db-s-4vcpu-8gb",
    ),
    (
        "db.m6g.xlarge",
        "GP_Standard_D8s_v3",
        "db-custom-4-15360",
        "MySQL.VM.Standard.E4.4.64GB",
        None,
        "db-s-8vcpu-32gb",
    ),
]
_DISK = {"aws": "gp3", "azure": "Premium_LRS", "gcp": "pd-balanced", "oci": "balanced",
         "hetzner": "ext4", "digitalocean": "ext4"}  # fmt: skip
_ALIASES = {"VM.Standard.A1.Flex": 2, "t3.nano": 0, "t3.large": 3, "cpx21": 2, "cax11": 1,
            "cx11": 0, "cpx11": 1}  # fmt: skip
_CLOUDS = ("aws", "azure", "gcp", "oci", "hetzner", "digitalocean")


def _step(table: list[tuple], provider: str, size: str) -> int | None:
    column = _CLOUDS.index(provider)
    if size in (row[column] for row in table):
        steps = [i for i, row in enumerate(table) if row[column] == size]
        return steps[len(steps) // 2] if len(steps) > 1 else steps[0]
    return _ALIASES.get(size) if table is _VM else None


def _options(table: list[tuple], provider: str) -> list[str]:
    seen: list[str] = []
    for row in table:
        if row[_CLOUDS.index(provider)] and row[_CLOUDS.index(provider)] not in seen:
            seen.append(row[_CLOUDS.index(provider)])
    return seen


def map_size(kind: str, size, source: str, target: str) -> str | None:
    """The target cloud's nearest size, or None when there is no equivalent."""
    table = _VM if kind == "vm" else _DB
    step = _step(table, source, size) if isinstance(size, str) else None
    return table[step][_CLOUDS.index(target)] if step is not None else None


def _version(value, source: str, target: str):
    """Oracle writes a cluster version v1.33.1, the others 1.33."""
    if not isinstance(value, str) or (source == "oci") == (target == "oci"):
        return value
    if target == "oci":
        return f"v{value}.1" if value.count(".") == 1 else value
    parts = value.removeprefix("v").split(".")
    return ".".join(parts[:2])


@dataclass
class Clone:
    definitions: list[dict]
    not_carried: list[dict] = field(default_factory=list)  # {key, what, reason}
    fields: list[dict] = field(default_factory=list)  # editable values, see `_fields`

    @property
    def unresolved(self) -> list[dict]:
        return [f for f in self.fields if f["value"] in (None, "")]


def _get(obj, path: str):
    for part in path.split("."):
        obj = obj[int(part)] if isinstance(obj, list) else obj.get(part)
        if obj is None:
            return None
    return obj


def _set(obj, path: str, value) -> None:
    *head, last = path.split(".")
    for part in head:
        obj = obj[int(part)] if isinstance(obj, list) else obj[part]
    if isinstance(obj, list):
        obj[int(last)] = value
    else:
        obj[last] = value


def _paths(d: dict) -> list[tuple[str, str]]:
    """The core values worth showing and editing: path and label."""
    kind, core = d["type"], d["core"]
    found = {
        "vm": [("size", "Size"), ("image", "Image"), ("disk_gb", "System disk (GB)")],
        "disk": [("size_gb", "Size (GB)")],
        "database": [
            ("size", "Size"),
            ("version", "Version"),
            ("storage_gb", "Storage (GB)"),
            ("backups_days", "Backups (days)"),
        ],
        "kubernetes": [("version", "Version")],
    }.get(kind, [])
    if kind == "kubernetes":
        for i, pool in enumerate(core.get("node_pools") or []):
            found += [(f"node_pools.{i}.size", f"Nodes {pool.get('name', i + 1)}: size"),
                      (f"node_pools.{i}.min", f"Nodes {pool.get('name', i + 1)}: fewest"),
                      (f"node_pools.{i}.max", f"Nodes {pool.get('name', i + 1)}: most")]  # fmt: skip
    return [(p, label) for p, label in found if p in core or "." in p or p == "image"]


def convert(definitions: list[dict], target: dict, overrides: dict | None = None) -> Clone:
    overrides = overrides or {}
    providers = {d["provider"] for d in definitions}
    to = target["provider"]
    if to not in providers and len(providers) > 1:
        raise ValueError("This environment uses several clouds. Pick one of them as the target.")
    moving = to not in providers  # a single cloud, becoming another
    if moving and (mine := ({"proxmox", "vsphere"} & (providers | {to}))):
        name = CLOUD_NAMES[min(mine)]  # your own hardware has no cloud equivalent
        raise ValueError(f"{name} cannot be copied to or from a cloud. Pick a {name} account.")
    regions = Counter(
        d["region"] for d in definitions if d.get("region") not in ("", "global", None)
    )
    home = regions.most_common(1)[0][0] if regions else ""
    out = Clone([])
    dropped: dict[str, str] = {}
    for original in definitions:
        d = copy.deepcopy(original)
        d.pop("adopted_from", None)
        extras = d.setdefault("extras", {})
        adopted = bool(original.get("adopted_from"))
        for private in [k for k in extras if k.startswith("_")]:
            del extras[private]
        affected = d["provider"] == to or moving
        if not affected:
            # another cloud's part would stay on the source account: a copy leaves it behind
            out.not_carried.append({"key": d["key"], "what": d["type"],
                                    "reason": f"It runs on {CLOUD_NAMES[d['provider']]}, "
                                    "not on the target cloud."})  # fmt: skip
            dropped[d["key"]] = d["type"]
            continue
        source, kind = d["provider"], d["type"]
        if to == "hetzner" and kind not in HETZNER:
            out.not_carried.append({"key": d["key"], "what": kind,
                                    "reason": f"{CLOUD_NAMES[to]} has no {kind.replace('_', ' ')}."})  # fmt: skip
            dropped[d["key"]] = kind
            continue
        cross = source != to
        moved = cross or d["region"] != target["region"]
        if extras and (cross or adopted):
            names = ", ".join(sorted(extras))
            why = (
                "its native settings are specific to this cloud"
                if cross
                else ("it was read from the cloud, so its native settings belong to the original")
            )
            out.not_carried.append({"key": d["key"], "what": f"native settings ({names})",
                                    "reason": why.capitalize() + "."})  # fmt: skip
            d["extras"] = {}
        if cross or (d["region"] == home and d["region"]):
            d["region"] = target["region"]
        d["account_id"], d["provider"] = target["account_id"], to
        core = d["core"]
        if cross and kind in ("vm", "database"):
            mapped = map_size(kind, core.get("size"), source, to)
            core["size"] = mapped  # None: no equivalent, the user picks
        if kind == "vm" and "image" in core and (cross or (moved and source in IMAGES_BY_REGION)):
            del core["image"]  # images are per cloud and, on some, per region: the user picks
        if kind == "kubernetes":
            for pool in core.get("node_pools") or []:
                if cross and "size" in pool:
                    pool["size"] = map_size("vm", pool["size"], source, to)
        if kind in ("kubernetes", "database") and "version" in core:
            core["version"] = _version(core["version"], source, to)
        if cross and kind == "disk" and core.pop("disk_type", None):
            core["disk_type"] = _DISK[to]  # every cloud needs one; the general purpose SSD
            out.not_carried.append({"key": d["key"], "what": "disk type",
                                    "reason": f"Disk types differ between clouds. Set to {_DISK[to]}."})  # fmt: skip
        if to == "digitalocean":
            # a droplet's disk comes with its size, a VPC has no subnets, Spaces always encrypts
            for what, path in (("system disk", "disk_gb"), ("backups", "backups_days")):
                if kind in ("vm", "database") and core.pop(path, None) is not None:
                    out.not_carried.append({"key": d["key"], "what": what,
                                            "reason": "DigitalOcean sets this itself."})  # fmt: skip
            if kind == "network" and core.get("subnets"):
                core["subnets"] = []
                out.not_carried.append({"key": d["key"], "what": "subnets",
                                        "reason": "A DigitalOcean VPC has no subnets."})  # fmt: skip
            if kind == "vm" and core.get("public_ip") is False:
                del core["public_ip"]
            if kind == "bucket" and core.get("encryption") is False:
                del core["encryption"]
        if cross and to == "azure" and kind == "load_balancer" and core.get("scheme") != "tcp":
            core["scheme"] = "tcp"  # Azure's load balancer here works on TCP only
            for x in core.get("listeners") or []:
                x["protocol"] = "tcp"
                x.pop("certificate_key", None)
            out.not_carried.append({"key": d["key"], "what": "web listeners",
                                    "reason": "Azure's load balancer here passes TCP through."})  # fmt: skip
        if moved and kind == "network":
            zones = [s for s in core.get("subnets") or [] if s.pop("zone", None)]
            if zones:
                out.not_carried.append({"key": d["key"], "what": "subnet zones",
                                        "reason": "Zones are chosen again in the new region."})  # fmt: skip
        out.definitions.append(d)
    _unlink(out, dropped)
    for d in out.definitions:
        takes = _TAKES_FIREWALL.get(d["type"])
        fw = [lk for lk in d["links"] if lk["kind"] == "firewall"]
        if fw and takes is not None and d["provider"] not in takes:
            d["links"] = [lk for lk in d["links"] if lk["kind"] != "firewall"]
            out.not_carried.append({"key": d["key"], "what": "firewall",
                                    "reason": "This cloud cannot put a firewall on this."})  # fmt: skip
    for d in out.definitions:
        for path, value in (overrides.get(d["key"]) or {}).items():
            if path in dict(_paths(d)):
                _set(d["core"], path, value)
        out.fields += _fields(d, definitions, to)
    return out


def _unlink(out: Clone, dropped: dict[str, str]) -> None:
    """Links, firewall peers and listener certificates that point at a dropped definition."""
    if not dropped:
        return
    for d in out.definitions:
        d["links"] = [lk for lk in d.get("links") or [] if lk["to"] not in dropped]
        core = d["core"]
        rules = core.get("rules")
        if rules:
            kept = [r for r in rules if r.get("peer") not in dropped]
            if len(kept) != len(rules):
                core["rules"] = kept
                out.not_carried.append({"key": d["key"], "what": "firewall rules",
                                        "reason": "They named something that is not carried over."})  # fmt: skip
        for listener in core.get("listeners") or []:
            if listener.get("certificate_key") in dropped:
                listener["certificate_key"] = ""


def _fields(d: dict, source: list[dict], to: str) -> list[dict]:
    """What the dialog lets the user change for one new definition, with where it came from."""
    was = next((s for s in source if s["key"] == d["key"]), {"core": {}})
    rows = []
    for path, label in _paths(d):
        value = _get(d["core"], path)
        before = _get(was["core"], path)
        options = []
        if path.endswith("size"):
            options = _options(_VM if d["type"] in ("vm", "kubernetes") else _DB, to)
        rows.append({"key": d["key"], "type": d["type"], "path": path, "label": label,
                     "value": value, "from": before if before != value else None,
                     "options": options})  # fmt: skip
    return rows
