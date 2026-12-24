"""Proxmox VE reader: the whole server or cluster through its API, with the account's API token.
The address is on the user's own network and only the account's CA certificate is trusted for it.
A node is the region; what belongs to the whole cluster is `global`."""

import re
from urllib.parse import quote

from omnikrux.cloud import onprem
from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.aws import ADMIN_PORTS
from omnikrux.infra.providers.base import (
    Collected,
    Ctx,
    Detail,
    Found,
    Stored,
    backoff,
    firewall_section,
    owned_elsewhere,
    rule_row,
    text,
)

_CLOUD = "Proxmox"
# an endpoint this Proxmox version or this install does not have
_ABSENT = {404, 500, 501}
_DISK = re.compile(r"(scsi|virtio|sata|ide|efidisk|tpmstate|mp)\d+|rootfs")
_NIC = re.compile(r"net\d+")
_ANYWHERE = {"", "0.0.0.0/0", "::/0"}


async def _get(ctx: Ctx, path: str, action: str):
    async def go():
        creds = await ctx.creds()
        return await ctx.http.json(
            "GET",
            f"{creds['endpoint']}/api2/json/{path}",
            cloud=_CLOUD,
            action=action,
            headers=onprem.proxmox_headers(creds["token"]),
            ssl=onprem.ssl_context(creds.get("ca_cert")),
        )

    return (await backoff(ctx, go)).get("data")


def _silent(exc: CloudError) -> bool:
    """The node behind the server did not answer: 595 and 596 are Proxmox saying so."""
    return exc.status in (595, 596) or isinstance(exc.__context__, TimeoutError)


def options(value: str) -> dict[str, str]:
    """`local:vm-100-disk-0,size=32G` as {"": "local:vm-100-disk-0", "size": "32G"}."""
    out = {}
    for part in str(value).split(","):
        key, sep, rest = part.partition("=")
        out[key if sep else ""] = rest if sep else key
    return out


def size_gib(value: str | None) -> int | None:
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([KMGT]?)", value or "")
    if not match:
        return None
    power = {"": -3, "K": -2, "M": -1, "G": 0, "T": 1}[match[2]]
    return max(1, round(float(match[1]) * 1024**power))


def disks(config: dict) -> list[tuple[str, dict]]:
    """(slot, options) for every real disk: a CD drive is not one."""
    out = []
    for slot in sorted(config):
        if _DISK.fullmatch(slot):
            found = options(config[slot])
            if found.get("media") != "cdrom" and found.get("", "none") != "none":
                out.append((slot, found))
    return out


def nics(config: dict) -> list[tuple[str, dict]]:
    return [(slot, options(config[slot])) for slot in sorted(config) if _NIC.fullmatch(slot)]


def _ips(config: dict) -> list[str]:
    """The static addresses the config names; a DHCP guest's address is not in the config."""
    found = []
    for slot in sorted(config):
        if slot.startswith("ipconfig") or _NIC.fullmatch(slot):
            address = options(config[slot]).get("ip", "")
            if "/" in address:
                found.append(address.split("/", 1)[0])
    return found


def _tags(value: str | None) -> dict[str, str]:
    """`web;env:prod` as {"web": "", "env": "prod"}."""
    out = {}
    for tag in filter(None, re.split(r"[;, ]+", value or "")):
        key, _, rest = tag.partition(":")
        out[key] = rest
    return out


_SERVICES = {"ssh": "22", "ms-wbt-server": "3389", "mysql": "3306", "postgresql": "5432",
             "ms-sql-s": "1433", "mongodb": "27017"}  # fmt: skip


def _spans(dport: str) -> list[tuple[int, int]]:
    if not dport:
        return [(1, 65535)]
    spans = []
    for part in str(dport).split(","):
        low, high = (_SERVICES.get(x.strip().lower(), x.strip()) for x in part.partition(":")[::2])
        if low.isdigit() and (not high or high.isdigit()):
            spans.append((int(low), int(high or low)))
    return spans


def open_ports(rules: list[dict], policy_in: str | None = None) -> list[int]:
    """The admin ports open to anywhere. Macros ("SSH") count too. When the firewall accepts by
    default, a port is open unless the first rule for everybody that names it drops or rejects.
    shortcut: security groups are not read here, and a drop for one IP version leaves the other
    open, so after a group, or a drop with a source, the port still shows as open."""
    said: dict[int, list[bool]] = {p: [] for p in ADMIN_PORTS}
    grouped = False  # a group above a drop may accept first
    for r in rules:
        grouped = grouped or bool(r.get("type") == "group" and r.get("enable", 0))
        if r.get("type") != "in" or not r.get("enable", 0):
            continue
        if (r.get("source") or "") not in _ANYWHERE:
            continue
        accept = r.get("action") == "ACCEPT"
        if not accept and (grouped or any(r.get(k) for k in ("source", "dest", "iface", "sport"))):
            continue  # it closes only part of the way in
        if macro := r.get("macro"):
            spans = [(p, p) for p in {"SSH": [22], "RDP": [3389]}.get(macro, [])]
        elif r.get("proto") in (None, "tcp", "6"):
            spans = _spans(r.get("dport") or "")
        else:
            continue
        for port in ADMIN_PORTS:
            if any(low <= port <= high for low, high in spans):
                said[port].append(accept)
    if policy_in == "ACCEPT":
        return [p for p in ADMIN_PORTS if said[p][:1] != [False]]
    return [p for p in ADMIN_PORTS if True in said[p]]


def rows(rules: list[dict]) -> list[list[str]]:
    out = []
    for r in rules:
        if r.get("type") not in ("in", "out"):
            if r.get("type") == "group":
                off = "" if r.get("enable", 0) else " (off)"
                out.append(["In", f"Security group {r.get('action')}{off}"])
            continue
        outward = r["type"] == "out"
        allow = r.get("action") == "ACCEPT"
        proto = r.get("macro") or r.get("proto") or "all"
        peer = r.get("dest" if outward else "source")
        direction, shown = rule_row(
            outward, allow, proto, str(r.get("dport") or "").replace(":", "-"), peer
        )
        out.append([direction, shown if r.get("enable", 0) else f"{shown} (off)"])
    return out


class _Scan:
    """One sync: the reads that may be refused are counted and reported, never silently empty."""

    def __init__(self, ctx: Ctx) -> None:
        self.ctx = ctx
        self.project = ctx.account["scope"]
        self.out: list[Found] = []
        self.coverage: list[dict] = []
        self.unread: set[tuple[str, str | None]] = set()
        self.off: set[str] = set()

    def lose(self, node: str) -> None:
        """A node that is off or silent: asked nothing more, and what it held is kept."""
        self.off.add(node)
        self.unread |= {(t, node) for t in ("pve:bridge", "pve:disk", "pve:vm_firewall")}
        why = f"Node {node} is off or does not answer, so it was not read."
        self.covered("pve:node", node, "failed", 0, why)

    async def optional(self, type_: str, path: str, action: str, region: str | None = None):
        """The reply, or None when it is refused or absent: old rows of the type are kept."""
        if region in self.off:
            return None
        try:
            return await _get(self.ctx, path, action) or []
        except CloudError as exc:
            if region and _silent(exc):
                self.lose(region)
                return None
            if exc.status != 403 and exc.status not in _ABSENT:
                raise
            status = "denied" if exc.status == 403 else "failed"
            self.unread.add((type_, region or "global"))  # as the rows are stored
            self.covered(type_, region or "global", status, 0, str(exc))
            return None

    def covered(self, type_: str, region: str, status: str, count: int, message=None) -> None:
        row = {"service": type_, "region": region, "status": status, "count": count,
               "action": None, "message": message}  # fmt: skip
        if row not in self.coverage:
            self.coverage.append(row)

    def add(self, native: str, name: str, type_: str, kind: str | None, props: dict,
            region: str = "global", **more) -> Found:  # fmt: skip
        found = Found(native_id=native, name=name, type=type_, kind=kind, scope=self.project,
                      region=region, props=props, **more)  # fmt: skip
        self.out.append(found)
        return found


async def _guest(scan: _Scan, listed: dict, backed_up, firewall_on, bridges: dict) -> None:
    ctx = scan.ctx
    family, vmid, node = listed["type"], int(listed["vmid"]), listed["node"]
    path = f"nodes/{quote(node, safe='')}/{family}/{vmid}"
    type_ = "pve:vm" if family == "qemu" else "pve:container"
    config = None
    if node not in scan.off:
        try:
            config = await _get(ctx, f"{path}/config", f"read guest {vmid}") or {}
        except CloudError as exc:
            if _silent(exc):
                scan.lose(node)
            elif exc.status != 403 and exc.status not in _ABSENT:
                raise
            else:
                scan.unread |= {("pve:disk", node), ("pve:vm_firewall", node)}
                status = "denied" if exc.status == 403 else "failed"
                scan.covered(type_, node, status, 0, str(exc))
    name = listed.get("name") or f"{family}-{vmid}"
    tags = _tags(listed.get("tags"))
    found = scan.add(
        f"{family}/{vmid}", name, type_, "vm",
        (config or {}) | {"vmid": vmid, "node": node}, node,
        state=listed.get("status"), tags=tags,
    )  # fmt: skip
    cells = {"instance_type": f"{listed.get('maxcpu', '?')} vCPU, "
             f"{round((listed.get('maxmem') or 0) / 1024**3, 1):g} GiB",
             "zone": node, "node": node}  # fmt: skip
    if listed.get("template"):
        found.ownership = "cloud_made"
        found.reason = "A template is what guests are copied from, so it is not written as code."
    elif why := owned_elsewhere(tags):
        found.ownership, found.reason = "elsewhere", why
    if config is None:
        found.cells, found.partial = cells, True
        return
    mine = disks(config)
    cards = nics(config)
    found.ips = _ips(config)
    found.facts["disks"] = len(mine)
    # the size as Build writes it, for the drift check
    if listed.get("maxcpu") and (listed.get("maxmem") or 0) >= 1024**3:
        found.facts["size"] = f"{listed['maxcpu']}x{round(listed['maxmem'] / 1024**3)}"
    if system := dict(mine).get("scsi0"):
        found.facts["disk_gb"] = size_gib(system.get("size"))
    cells["private_ip"] = ", ".join(found.ips) or None
    uses = [
        bridges[(node, c.get("bridge"))] for _, c in cards if (node, c.get("bridge")) in bridges
    ]
    for slot, disk in mine:
        size = size_gib(disk.get("size"))
        scan.add(
            f"{found.native_id}/disks/{slot}", f"{name} {slot}", "pve:disk", "disk",
            disk | {"slot": slot, "uses": [found.native_id]}, node,
            parent=found.native_id, ownership=found.ownership or "cloud_made",
            reason=found.reason or "A disk is part of its guest in Proxmox; "
            "the guest's code holds it.",
            cells={"size": size, "volume_type": disk.get("", "").split(":", 1)[0],
                   "zone": node, "attached_to": name, "node": node},
        )  # fmt: skip
    firewall = await scan.optional("pve:vm_firewall", f"{path}/firewall/options",
                                   "read a guest's firewall", node)  # fmt: skip
    rules = await scan.optional("pve:vm_firewall", f"{path}/firewall/rules",
                                "read a guest's firewall rules", node)  # fmt: skip
    # without the cluster switch or the node's bridges, off or on cannot be told
    known = firewall_on is not None and ("pve:bridge", node) not in scan.unread
    if firewall is not None and rules is not None:
        enabled = bool(dict(firewall or {}).get("enable"))
        walled = enabled and firewall_on and all(c.get("firewall") == "1" for _, c in cards)
        if known:
            found.facts["firewall_off"] = [
                c["bridge"] for _, c in cards
                if not walled and (node, c.get("bridge"), "public") in bridges
            ]  # fmt: skip
        cells["security_groups"] = ", ".join(
            r["action"] for r in rules if r.get("type") == "group" and r.get("enable", 0)
        ) or ("own rules" if rules else None)
        uses += [f"groups/{r['action']}" for r in rules if r.get("type") == "group"]
        policy = dict(firewall or {}).get("policy_in")
        if rules or (walled and cards and policy == "ACCEPT"):
            wall = scan.add(
                f"{found.native_id}/firewall", f"{name} firewall", "pve:vm_firewall",
                "firewall", {"rules": rules, "options": firewall,
                             "uses": [found.native_id]}, node,
                parent=found.native_id, ownership=found.ownership, reason=found.reason,
            )  # fmt: skip
            wall.facts["open_ports"] = open_ports(rules, policy) if walled else []
            wall.cells = _wall_cells(rules, wall.facts["open_ports"], name) | {"node": node}
    if backed_up is not None and not listed.get("template"):
        found.facts["backed_up"] = backed_up(vmid, listed.get("pool"), node)
    if uses:
        found.props["uses"] = sorted(set(uses))
    found.cells = {k: v for k, v in cells.items() if v is not None}


def _wall_cells(rules: list[dict], ports: list[int], used: str) -> dict:
    inbound = [row[1] for row in rows(rules) if row[0] == "In"]
    more = f"; {len(inbound) - 5} more" if len(inbound) > 5 else ""
    return {
        "inbound": "; ".join(inbound[:5]) + more or "none",
        "open_to_internet": ", ".join(map(str, ports)),
        "attached_to": used,
    }


def _job_covers(jobs: list[dict]):
    """`backed_up(vmid, pool, node)`: whether an enabled backup job takes the guest."""
    live = [j for j in jobs if str(j.get("enabled", 1)) != "0"]

    def backed_up(vmid: int, pool: str | None, node: str) -> bool:
        for job in live:
            if job.get("node") not in (None, "", node):
                continue
            named = {x.strip() for x in str(job.get("vmid") or "").split(",")}
            left_out = {x.strip() for x in str(job.get("exclude") or "").split(",")}
            every = str(job.get("all", 0)) == "1" and str(vmid) not in left_out
            if every or str(vmid) in named or (pool and job.get("pool") == pool):
                return True
        return False

    return backed_up


async def _networks(scan: _Scan, nodes: list[str]) -> dict:
    """SDN networks and each node's bridges. Returns {(node, bridge): native id}, and
    (node, bridge, "public") for a bridge with a gateway: the way out of the network."""
    bridges: dict = {}
    vnets = await scan.optional("pve:vnet", "cluster/sdn/vnets", "read SDN networks")
    if vnets is None:  # its subnets are only read through it
        scan.unread.add(("pve:subnet", "global"))
    for vnet in vnets or []:
        name = vnet["vnet"]
        found = scan.add(
            f"sdn/vnets/{name}", vnet.get("alias") or name, "pve:vnet", "network", vnet
        )
        found.cells = {"vpc": vnet.get("zone")}
        for node in nodes:
            bridges[(node, name)] = found.native_id
        subnets = await scan.optional(
            "pve:subnet", f"cluster/sdn/vnets/{quote(name, safe='')}/subnets", "read SDN subnets"
        )
        for subnet in subnets or []:
            cidr = subnet.get("cidr") or subnet.get("subnet")
            scan.add(
                f"sdn/vnets/{name}/subnets/{subnet['subnet']}", cidr, "pve:subnet", "network",
                subnet | {"uses": [found.native_id]}, parent=found.native_id,
                cells={"cidr": cidr},
            )  # fmt: skip
        found.cells["cidr"] = ", ".join(
            s.get("cidr") or s.get("subnet") for s in subnets or []
        ) or None  # fmt: skip
        found.cells = {k: v for k, v in found.cells.items() if v}
    for node in nodes:
        listed = await scan.optional(
            "pve:bridge", f"nodes/{quote(node, safe='')}/network", "read node networks", node
        )
        for card in listed or []:
            if card.get("type") != "bridge":
                continue
            name = card["iface"]
            found = scan.add(
                f"nodes/{node}/bridges/{name}", f"{name} on {node}", "pve:bridge", "network",
                card, node, state="active" if card.get("active") else None,
            )  # fmt: skip
            found.cells = {k: v for k, v in {"cidr": card.get("cidr"), "node": node}.items() if v}
            bridges[(node, name)] = found.native_id
            if card.get("gateway") or card.get("gateway6"):
                bridges[(node, name, "public")] = found.native_id
    return bridges


async def _cluster_firewall(scan: _Scan) -> bool | None:
    """The cluster's rules and security groups. Returns whether the firewall is on at all, None when that was not read."""
    path = "cluster/firewall"
    settings = await scan.optional("pve:cluster_firewall", f"{path}/options", "read the firewall")
    rules = await scan.optional("pve:cluster_firewall", f"{path}/rules", "read firewall rules")
    on = bool(dict(settings or {}).get("enable"))
    if settings is not None and rules is not None:
        found = scan.add(
            path, "Cluster firewall", "pve:cluster_firewall", "firewall",
            {"rules": rules, "options": settings}, state="on" if on else "off",
        )  # fmt: skip
        policy = dict(settings).get("policy_in")
        found.facts["open_ports"] = open_ports(rules, policy) if on else []
        found.cells = _wall_cells(rules, found.facts["open_ports"], "the whole cluster")
    groups = await scan.optional("pve:security_group", f"{path}/groups", "read security groups")
    for group in groups or []:
        name = group["group"]
        inside = await scan.optional(
            "pve:security_group", f"{path}/groups/{quote(name, safe='')}", "read a security group"
        )
        if inside is None:
            continue
        found = scan.add(
            f"groups/{name}", name, "pve:security_group", "firewall",
            group | {"rules": inside},
        )  # fmt: skip
        found.facts["open_ports"] = open_ports(inside)
        found.cells = _wall_cells(inside, found.facts["open_ports"], "")
        found.cells.pop("attached_to")
    return None if settings is None else on


async def collect(ctx: Ctx) -> Collected:
    scan = _Scan(ctx)
    ctx.phase("Reading nodes and guests")
    listed = await _get(ctx, "cluster/resources", "list the cluster") or []
    nodes = sorted(r["node"] for r in listed if r.get("type") == "node")
    # a token without VM.Audit gets an empty list, not an error: say so instead of "no guests"
    if not nodes:
        raise CloudError("The API token sees no nodes. Give it the PVEAuditor role on /.")
    for node in nodes:
        row = next(r for r in listed if r.get("type") == "node" and r["node"] == node)
        found = scan.add(f"nodes/{node}", node, "pve:node", None, dict(row), node,
                         state=row.get("status"))  # fmt: skip
        found.ownership = "cloud_made"
        found.reason = "A node is the machine Proxmox runs on, not something code creates."
    for store in (r for r in listed if r.get("type") == "storage"):
        found = scan.add(f"storage/{store['node']}/{store['storage']}",
                         f"{store['storage']} on {store['node']}", "pve:storage", None,
                         dict(store), store["node"], state=store.get("status"))  # fmt: skip
        found.ownership = "cloud_made"
        found.reason = "Storage is set up on the server; OmniKrux does not write it as code."
    for row in listed:
        if row.get("type") == "node" and row.get("status") == "offline":
            scan.lose(row["node"])
    ctx.phase("Reading networks")
    bridges = await _networks(scan, nodes)
    ctx.phase("Reading the firewall")
    firewall_on = await _cluster_firewall(scan)
    jobs = await scan.optional("pve:backup_job", "cluster/backup", "read backup jobs")
    for job in jobs or []:
        scan.add(f"backup/{job['id']}", job.get("comment") or job["id"], "pve:backup_job", None,
                 dict(job), ownership="cloud_made",
                 reason="A backup job is set up on the server.")  # fmt: skip
    backed_up = None if jobs is None else _job_covers(jobs)
    ctx.phase("Reading guests")
    guests = [r for r in listed if r.get("type") in ("qemu", "lxc")]
    for index, guest in enumerate(guests, 1):
        ctx.step("pve:vm", "global", "reading", index)
        await _guest(scan, guest, backed_up, firewall_on, bridges)
    counts: dict[tuple[str, str], int] = {}
    for found in scan.out:
        counts[(found.type, found.region)] = counts.get((found.type, found.region), 0) + 1
    for (type_, region), count in counts.items():
        scan.covered(type_, region, "read", count)
    ctx.step("pve:vm", "global", "done", len(guests))
    return Collected(scan.out, 1, coverage=scan.coverage, unread=scan.unread)


_FIELDS = {
    "pve:vm": [("VM ID", "vmid"), ("Node", "node"), ("Cores", "cores"), ("Sockets", "sockets"),
               ("Memory (MiB)", "memory"), ("Operating system", "ostype"), ("BIOS", "bios"),
               ("Guest agent", "agent"), ("Start at boot", "onboot"), ("Tags", "tags")],
    "pve:container": [("VM ID", "vmid"), ("Node", "node"), ("Cores", "cores"),
                      ("Memory (MiB)", "memory"), ("Operating system", "ostype"),
                      ("Unprivileged", "unprivileged"), ("Start at boot", "onboot"),
                      ("Tags", "tags")],
    "pve:bridge": [("Address", "cidr"), ("Gateway", "gateway"), ("Ports", "bridge_ports"),
                   ("Comment", "comments")],
    "pve:vnet": [("Zone", "zone"), ("VLAN tag", "tag"), ("Alias", "alias")],
    "pve:subnet": [("Address range", "cidr"), ("Gateway", "gateway"), ("Source NAT", "snat")],
    "pve:disk": [("Slot", "slot"), ("Volume", ""), ("Size", "size")],
}  # fmt: skip


async def detail(ctx: Ctx, found: Stored) -> Detail:
    family, _, rest = found.native_id.partition("/")
    if found.type in ("pve:security_group", "pve:cluster_firewall"):
        at = "cluster/firewall/rules"
        if found.type == "pve:security_group":
            at = f"cluster/firewall/groups/{quote(rest, safe='')}"
        listed = await _get(ctx, at, f"read {found.name}") or []
        return Detail([], firewall_section(rows(listed)))
    if family not in ("qemu", "lxc") or "/" in rest:
        return Detail([], rich=False)  # the scan's facts are all there is
    ctx.phase(f"Reading {found.name}")
    path = f"nodes/{quote(found.region or '', safe='')}/{family}/{int(rest)}"
    config = await _get(ctx, f"{path}/config", f"read {found.name}") or {}
    values = config | {"vmid": int(rest), "node": found.region}
    fields = [
        (label, shown) for label, key in _FIELDS[found.type] if (shown := text(values.get(key)))
    ]
    sections = []
    if mine := disks(config):
        sections.append({"title": "Disks", "columns": ["Slot", "Volume", "Size"],
                         "rows": [[s, d.get("", ""), d.get("size", "")] for s, d in mine]})  # fmt: skip
    if cards := nics(config):
        sections.append({"title": "Network cards", "columns": ["Card", "Bridge", "Firewall"],
                         "rows": [[s, c.get("bridge", ""), "On" if c.get("firewall") == "1" else "Off"]
                                  for s, c in cards]})  # fmt: skip
    if family == "qemu":
        try:
            sections += firewall_section(rows(await _get(ctx, f"{path}/firewall/rules",
                                                         "read the firewall rules") or []))  # fmt: skip
        except CloudError as exc:
            if exc.status != 403:
                raise
    return Detail(fields, sections)
