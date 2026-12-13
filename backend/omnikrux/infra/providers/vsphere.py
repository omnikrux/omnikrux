"""VMware vSphere reader: the whole vCenter through its VI JSON API (8.0 Update 1 and later), with
the account's user. The address is on the user's own network and only the account's CA certificate
is trusted for it. A datacenter is the region.

shortcut: vSphere tags live in a second API and are not read, so a VM is never matched by its tags."""

from datetime import UTC, datetime, timedelta

from omnikrux.cloud import onprem
from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.base import (
    Collected,
    Ctx,
    Detail,
    Found,
    Stored,
    backoff,
    parse_time,
    text,
)

LONG_OFF_DAYS = 30
# type: what is asked of each object of it
_READ = {
    "Datacenter": [],
    "Folder": [],
    # a standalone host and a datastore cluster sit between an object and its datacenter
    "ComputeResource": [],
    "StoragePod": [],
    "ClusterComputeResource": ["resourcePool", "summary"],
    "HostSystem": ["summary.hardware", "runtime.connectionState"],
    "Datastore": ["summary"],
    "Network": [],
    "DistributedVirtualPortgroup": ["key", "config"],
    "VmwareDistributedVirtualSwitch": ["uuid"],
    "VirtualMachine": [
        "config.template", "config.guestId", "config.firmware", "config.createDate",
        "config.managedBy", "config.hardware", "runtime.powerState", "runtime.host",
        "guest.net", "resourcePool", "snapshot",
    ],
}  # fmt: skip
_WHY = {
    "cluster": "A cluster is set up in vCenter, not something code here creates.",
    "host": "A host is the machine VMware runs on, not something code creates.",
    "datastore": "Storage is set up in vCenter; OmniKrux does not write it as code.",
    "switch": "A distributed switch is set up in vCenter; OmniKrux does not write it as code.",
    "network": "A standard port group is set up on each host; OmniKrux does not write it as code.",
    "uplink": "The switch makes its own uplink port group.",
    "template": "A template is what VMs are copied from, so it is not written as code.",
    "unreadable": "vCenter could not give this VM's configuration, e.g. its storage is down.",
    "vapp": "This VM is inside a vApp, which code here can't name.",
    "disk": "A disk is part of its VM in vSphere; the VM's code holds it.",
}


def plain(value):
    """VI JSON wraps a value of no fixed type as {"_typeName": ..., "_value": ...}."""
    if isinstance(value, dict):
        if "_value" in value:
            return plain(value["_value"])
        return {key: plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [plain(item) for item in value]
    return value


def _spec(views: dict, read: dict) -> dict:
    """The PropertyCollector request for `read`, from a view or from the objects themselves."""
    return {
        "specSet": [
            {
                "_typeName": "PropertyFilterSpec",
                "propSet": [
                    {"_typeName": "PropertySpec", "type": t, "pathSet": ["name", "parent", *paths]}
                    for t, paths in read.items()
                ],
                "objectSet": [views],
            }
        ],
        "options": {"_typeName": "RetrieveOptions", "maxObjects": 500},
    }


async def _properties(ctx: Ctx, call, objects: dict, read: dict) -> dict[str, dict]:
    """{moref: {"_type": ..., property: value}} for everything the object spec reaches."""
    out: dict[str, dict] = {}
    path = "PropertyCollector/propertyCollector"
    reply = await call("POST", f"{path}/RetrievePropertiesEx", "read the inventory",
                       _spec(objects, read))  # fmt: skip
    while reply:
        for item in reply.get("objects") or []:
            ref = item["obj"]
            values = {p["name"]: plain(p.get("val")) for p in item.get("propSet") or []}
            out[ref["value"]] = values | {"_type": ref["type"]}
        if not reply.get("token"):
            break
        reply = await call("POST", f"{path}/ContinueRetrievePropertiesEx", "read the inventory",
                           {"token": reply["token"]})  # fmt: skip
    return out


async def _inventory(ctx: Ctx, call) -> dict[str, dict]:
    view = await call(
        "POST",
        "ViewManager/ViewManager/CreateContainerView",
        "list the inventory",
        {
            "container": {
                "_typeName": "ManagedObjectReference",
                "type": "Folder",
                "value": "group-d1",
            },
            "type": list(_READ),
            "recursive": True,
        },
    )
    spec = {
        "_typeName": "ObjectSpec",
        "obj": view,
        "skip": True,
        "selectSet": [
            {"_typeName": "TraversalSpec", "type": "ContainerView", "path": "view", "skip": False}
        ],
    }
    return await _properties(ctx, call, spec, _READ)


def _ref(value) -> str | None:
    return value.get("value") if isinstance(value, dict) else None


def place(objects: dict, moref: str) -> tuple[str | None, str | None]:
    """(datacenter name, inventory path) of an object, walking up its folders. The path is None
    when the chain can't be followed (a VM in a vApp has no folder)."""
    names, datacenter, at = [], None, moref
    while at in objects and len(names) < 50:
        row = objects[at]
        names.append(row.get("name") or "")
        if row["_type"] == "Datacenter":
            datacenter = row.get("name")
        at = _ref(row.get("parent"))
    path = "/" + "/".join(reversed(names)) if datacenter and objects[moref].get("parent") else None
    return datacenter, path


def _folder(objects: dict, values: dict) -> str | None:
    """The VM folder it is in, which the split groups by; None in the datacenter's own "vm"."""
    folder = objects.get(_ref(values.get("parent")) or "") or {}
    above = objects.get(_ref(folder.get("parent")) or "") or {}
    return folder.get("name") if above.get("_type") == "Folder" else None


def devices(values: dict) -> tuple[list[dict], list[dict]]:
    """(disks, network cards) of a VM, each in the order vSphere numbers them."""
    listed = (values.get("config.hardware") or {}).get("device") or []
    disks = [d for d in listed if "capacityInKB" in d]
    cards = [d for d in listed if "macAddress" in d]
    disks.sort(key=lambda d: (d.get("controllerKey", 0), d.get("unitNumber", 0)))
    return disks, sorted(cards, key=lambda d: d.get("key", 0))


def snapshots(values: dict) -> list[dict]:
    todo = list((values.get("snapshot") or {}).get("rootSnapshotList") or [])
    out = []
    while todo:
        one = todo.pop(0)
        out.append(one)
        todo += one.get("childSnapshotList") or []
    return out


def _age(value: str | None) -> int | None:
    try:
        when = datetime.fromisoformat(str(value))
        return (datetime.now(UTC) - when).days
    except (ValueError, TypeError):
        return None


def _gib(disk: dict) -> int:
    return max(1, round((disk.get("capacityInKB") or 0) / 1024**2))


def _card_network(card: dict) -> str | None:
    """The network a card is on: a distributed port group's key, or a standard network."""
    backing = card.get("backing") or {}
    return (backing.get("port") or {}).get("portgroupKey") or _ref(backing.get("network"))


async def _off_recently(call, moref: str) -> bool:
    """Whether vCenter saw this VM go on or off lately.
    shortcut: vCenter drops events after its retention time (30 days by default)."""
    begin = (datetime.now(UTC) - timedelta(days=LONG_OFF_DAYS)).isoformat()
    events = await call(
        "POST",
        "EventManager/EventManager/QueryEvents",
        "read power events",
        {
            "filter": {
                "_typeName": "EventFilterSpec",
                "entity": {
                    "_typeName": "EventFilterSpecByEntity",
                    "entity": {
                        "_typeName": "ManagedObjectReference",
                        "type": "VirtualMachine",
                        "value": moref,
                    },
                    "recursion": "self",
                },
                "time": {"_typeName": "EventFilterSpecByTime", "beginTime": begin},
                "eventTypeId": ["VmPoweredOffEvent", "VmPoweredOnEvent"],
                "maxCount": 1,
            }
        },
    )
    return bool(plain(events))


class _Scan:
    def __init__(self, ctx: Ctx, objects: dict) -> None:
        self.ctx = ctx
        self.objects = objects
        self.out: list[Found] = []
        self.coverage: list[dict] = []
        self.unread: set[tuple[str, str | None]] = set()
        self.natives: dict[str, str] = {}  # moref or port group key: native id

    def of(self, type_: str):
        return [(m, v) for m, v in sorted(self.objects.items()) if v["_type"] == type_]

    def add(self, native: str, name: str, type_: str, kind: str | None, props: dict,
            region: str | None, why: str | None = None, **more) -> Found:  # fmt: skip
        found = Found(native_id=native, name=name, type=type_, kind=kind,
                      scope=self.ctx.account["scope"], region=region or "global", props=props,
                      **more)  # fmt: skip
        if why:
            found.ownership, found.reason = "cloud_made", _WHY[why]
        self.out.append(found)
        return found

    def covered(self, type_: str, region: str, status: str, count: int, message=None) -> None:
        self.coverage.append({"service": type_, "region": region, "status": status,
                              "count": count, "action": None, "message": message})  # fmt: skip


def _places(scan: _Scan) -> None:
    for moref, v in scan.of("ClusterComputeResource"):
        region, path = place(scan.objects, moref)
        pool = _ref(v.get("resourcePool"))
        found = scan.add(f"cluster/{moref}", v["name"], "vsphere:cluster", None,
                         {"resource_pool_id": pool, "path": path}, region, "cluster")  # fmt: skip
        found.cells = {"resource_pool": pool}
    for moref, v in scan.of("HostSystem"):
        region, _ = place(scan.objects, moref)
        hardware = v.get("summary.hardware") or {}
        found = scan.add(f"host/{moref}", v["name"], "vsphere:host", None, hardware, region,
                         "host", state=v.get("runtime.connectionState"))  # fmt: skip
        found.cells = {"instance_type": f"{hardware.get('numCpuCores', '?')} cores, "
                       f"{round((hardware.get('memorySize') or 0) / 1024**3)} GiB"}  # fmt: skip
    for moref, v in scan.of("Datastore"):
        region, _ = place(scan.objects, moref)
        summary = v.get("summary") or {}
        scan.natives[moref] = f"datastore/{moref}"
        found = scan.add(f"datastore/{moref}", v["name"], "vsphere:datastore", None,
                         {"id": moref} | summary, region, "datastore")  # fmt: skip
        found.cells = {
            "size": round((summary.get("capacity") or 0) / 1024**3),
            "free": round((summary.get("freeSpace") or 0) / 1024**3),
            "volume_type": summary.get("type"),
        }


def _networks(scan: _Scan) -> None:
    switches = {}
    for moref, v in scan.of("VmwareDistributedVirtualSwitch"):
        region, path = place(scan.objects, moref)
        switches[moref] = f"switch/{moref}"
        found = scan.add(f"switch/{moref}", v["name"], "vsphere:switch", "network",
                         {"uuid": v.get("uuid"), "path": path}, region, "switch")  # fmt: skip
        found.cells = {"vpc": v.get("uuid")}
    for moref, v in scan.of("DistributedVirtualPortgroup"):
        region, path = place(scan.objects, moref)
        config = v.get("config") or {}
        vlan = ((config.get("defaultPortConfig") or {}).get("vlan") or {}).get("vlanId")
        switch = switches.get(_ref(config.get("distributedVirtualSwitch")) or "")
        native = f"portgroup/{moref}"
        scan.natives[moref] = scan.natives[str(v.get("key") or moref)] = native
        found = scan.add(native, v["name"], "vsphere:portgroup", "network",
                         {"path": path, "vlan_id": vlan if isinstance(vlan, int) else None,
                          "ports": config.get("numPorts"), "uses": [switch] if switch else []},
                         region, "uplink" if config.get("uplink") else None,
                         parent=switch)  # fmt: skip
        found.cells = {"path": path, "vlan": vlan if isinstance(vlan, int) else None}
    for moref, v in scan.of("Network"):
        region, path = place(scan.objects, moref)
        scan.natives[moref] = f"network/{moref}"
        scan.add(f"network/{moref}", v["name"], "vsphere:network", "network", {"path": path},
                 region, "network")  # fmt: skip


async def _machine(scan: _Scan, call, moref: str, v: dict) -> None:
    region, path = place(scan.objects, moref)
    hardware = v.get("config.hardware") or {}
    name = v.get("name") or moref
    if not hardware:  # inaccessible or orphaned: what it holds is unknown, not gone
        scan.unread.add(("vsphere:disk", region or "global"))
    disks, cards = devices(v)
    host = scan.objects.get(_ref(v.get("runtime.host")) or "") or {}
    state = v.get("runtime.powerState")
    managed = v.get("config.managedBy")
    why = "template" if v.get("config.template") else None if path else "vapp"
    why = why if hardware else "unreadable"
    stores = [_ref((d.get("backing") or {}).get("datastore")) for d in disks]
    uses = [scan.natives.get(_card_network(c) or "") for c in cards]
    uses += [scan.natives.get(s or "") for s in stores]
    props = {
        "moref": moref, "path": path, "guestId": v.get("config.guestId"),
        "numCPU": hardware.get("numCPU"), "memoryMB": hardware.get("memoryMB"),
        "firmware": v.get("config.firmware"), "host": host.get("name"),
        "resource_pool_id": _ref(v.get("resourcePool")),
        "uses": sorted({u for u in uses if u}),
    }  # fmt: skip
    native = f"vm/{moref}"
    found = scan.add(native, name, "vsphere:vm", "vm", props, region, why, state=state)
    if managed and not why:
        found.ownership = "elsewhere"
        found.reason = "A vCenter extension manages this VM."
    found.created_at = parse_time(v.get("config.createDate"))
    found.ips = [
        address
        for nic in v.get("guest.net") or []
        for address in nic.get("ipAddress") or []
        if "." in address
    ]
    cpu, memory = hardware.get("numCPU"), hardware.get("memoryMB") or 0
    if hardware:
        found.facts["disks"] = len(disks)
    if cpu and memory >= 1024:  # the size as Build writes it, for the drift check
        found.facts["size"] = f"{cpu}x{round(memory / 1024)}"
    if disks:
        found.facts["disk_gb"] = _gib(disks[0])
    ages = [age for s in snapshots(v) if (age := _age(s.get("createTime"))) is not None]
    if hardware:
        found.facts["snapshot_days"] = max(ages, default=0)
        found.facts["long_off"] = why != "template" and await _long_off(scan, call, moref, v)
    else:  # said out loud, or the sync would keep and judge what the last read saw
        found.facts |= {"snapshot_days": None, "long_off": None}
    found.cells = {k: value for k, value in {
        "path": path, "folder": _folder(scan.objects, v), "instance_type": f"{cpu} vCPU, {round(memory / 1024, 1):g} GiB" if cpu else None,
        "private_ip": ", ".join(found.ips) or None, "node": host.get("name"),
        "zone": host.get("name"), "snapshots": len(ages) or None,
    }.items() if value is not None}  # fmt: skip
    for number, disk in enumerate(disks, 1):
        store = scan.objects.get(stores[number - 1] or "") or {}
        child = scan.add(
            f"{native}/disks/{disk.get('key', number)}", f"{name} disk {number}",
            "vsphere:disk", "disk",
            {"size_gib": _gib(disk), "file": (disk.get("backing") or {}).get("fileName"),
             "thin": (disk.get("backing") or {}).get("thinProvisioned"), "uses": [native]},
            region, "disk", parent=native,
        )  # fmt: skip
        child.cells = {"size": _gib(disk), "volume_type": store.get("name"),
                       "attached_to": name}  # fmt: skip
        if found.ownership:
            child.ownership, child.reason = found.ownership, found.reason


async def _long_off(scan: _Scan, call, moref: str, v: dict) -> bool | None:
    """Off now, made more than 30 days ago and no power event since; None when events are refused."""
    age = _age(v.get("config.createDate"))  # absent on VMs made before vSphere 6.7: old ones
    if v.get("runtime.powerState") != "poweredOff" or (age is not None and age < LONG_OFF_DAYS):
        return False
    if ("vsphere:event", None) in scan.unread:
        return None
    try:
        return not await _off_recently(call, moref)
    except CloudError as exc:
        if exc.status != 403:
            raise
        scan.unread.add(("vsphere:event", None))
        scan.covered("vsphere:event", "global", "denied", 0, str(exc))
        return None


async def collect(ctx: Ctx) -> Collected:
    async def go():
        ctx.phase("Signing in to vCenter")
        async with onprem.vsphere_session(ctx.http, await ctx.creds()) as call:
            ctx.phase("Reading the inventory")
            objects = await _inventory(ctx, call)
            # a user with no role gets an empty inventory, not an error
            if not any(v["_type"] == "Datacenter" for v in objects.values()):
                raise CloudError(
                    "The vCenter user sees no datacenter. Give it the Read-only role on vCenter, "
                    "with Propagate to children."
                )
            scan = _Scan(ctx, objects)
            _places(scan)
            _networks(scan)
            machines = scan.of("VirtualMachine")
            for index, (moref, values) in enumerate(machines, 1):
                ctx.step("vsphere:vm", "global", "reading", index)
                await _machine(scan, call, moref, values)
            ctx.step("vsphere:vm", "global", "done", len(machines))
            return scan

    scan = await backoff(ctx, go)
    counts: dict[tuple[str, str], int] = {}
    for found in scan.out:
        counts[(found.type, found.region)] = counts.get((found.type, found.region), 0) + 1
    for (type_, region), count in counts.items():
        scan.covered(type_, region, "read", count)
    regions = [{"region": v.get("name"), "enabled": True} for _, v in scan.of("Datacenter")]
    return Collected(scan.out, 1, coverage=scan.coverage, unread=scan.unread, regions=regions)


_FIELDS = [("Guest operating system", "config.guestId"), ("Firmware", "config.firmware"),
           ("Power", "runtime.powerState")]  # fmt: skip


async def _network_names(ctx: Ctx, call, cards: list[dict]) -> dict[str, str]:
    """{network key: name} for the cards vCenter does not name itself."""
    names = {}
    for card in cards:
        key = _card_network(card)
        if not key or key in names or (card.get("backing") or {}).get("deviceName"):
            continue
        distributed = "port" in (card.get("backing") or {})
        type_ = "DistributedVirtualPortgroup" if distributed else "Network"
        ref = {"_typeName": "ManagedObjectReference", "type": type_, "value": key}
        spec = {"_typeName": "ObjectSpec", "obj": ref, "skip": False}
        try:
            read = await _properties(ctx, call, spec, {type_: []})
        except CloudError:  # gone or hidden: its id is shown instead
            continue
        if name := read.get(key, {}).get("name"):
            names[key] = name
    return names


async def detail(ctx: Ctx, found: Stored) -> Detail:
    family, _, moref = found.native_id.partition("/")
    if found.type != "vsphere:vm" or family != "vm":
        return Detail([], rich=False)  # the scan's facts are all there is
    ctx.phase(f"Reading {found.name}")
    ref = {"_typeName": "ManagedObjectReference", "type": "VirtualMachine", "value": moref}
    async with onprem.vsphere_session(ctx.http, await ctx.creds()) as call:
        read = {"VirtualMachine": _READ["VirtualMachine"]}
        spec = {"_typeName": "ObjectSpec", "obj": ref, "skip": False}
        values = (await _properties(ctx, call, spec, read)).get(moref)
        if values is not None:
            names = await _network_names(ctx, call, devices(values)[1])
    if values is None:
        raise CloudError("vCenter no longer has this VM. Refresh the account.", status=404)
    hardware = values.get("config.hardware") or {}
    disks, cards = devices(values)
    pairs = [("CPUs", hardware.get("numCPU")), ("Memory (MiB)", hardware.get("memoryMB")),
             *((label, values.get(key)) for label, key in _FIELDS),
             ("Resource pool ID", _ref(values.get("resourcePool")))]  # fmt: skip
    fields = [(label, shown) for label, value in pairs if (shown := text(value))]
    sections = []
    if disks:
        rows = [[str(i), f"{_gib(d)} GiB", (d.get("backing") or {}).get("fileName") or ""]
                for i, d in enumerate(disks, 1)]  # fmt: skip
        sections.append({"title": "Disks", "columns": ["Disk", "Size", "File"], "rows": rows})
    if cards:
        rows = [[str(i), c.get("macAddress") or "",
                 (c.get("backing") or {}).get("deviceName")
                 or names.get(_card_network(c)) or _card_network(c) or ""]
                for i, c in enumerate(cards, 1)]  # fmt: skip
        sections.append({"title": "Network cards", "columns": ["Card", "MAC", "Network"],
                         "rows": rows})  # fmt: skip
    if taken := snapshots(values):
        rows = [[s.get("name") or "", str(s.get("createTime") or "")[:10]] for s in taken]
        sections.append({"title": "Snapshots", "columns": ["Name", "Taken"], "rows": rows})
    return Detail(fields, sections)
