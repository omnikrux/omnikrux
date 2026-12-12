"""A small vCenter: canned VI JSON answers served over HTTPS with its own certificate authority.
Loopback only; no real vCenter was asked."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

from aiohttp import web

from tests.infra.pve_estate import authority, server_context

USER = "omnikrux@vsphere.local"
PASSWORD = "hunter2-vcenter-password"
SESSION = "session-51c0ffee"
BASE = "/sdk/vim25/8.0.1.0/"
ALLOWED = ("SessionManager/SessionManager/", "ViewManager/ViewManager/CreateContainerView",
           "PropertyCollector/propertyCollector/", "EventManager/EventManager/QueryEvents")  # fmt: skip


def ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ref(type_: str, value: str) -> dict:
    return {"_typeName": "ManagedObjectReference", "type": type_, "value": value}


def obj(type_: str, moref: str, name: str, parent: tuple[str, str] | None = None, **props) -> dict:
    props = {"name": name, **({"parent": ref(*parent)} if parent else {}), **props}
    return {
        "obj": ref(type_, moref),
        "propSet": [{"name": k, "val": v} for k, v in props.items()],
    }


def disk(key: int, unit: int, gib: int, name: str) -> dict:
    return {
        "_typeName": "VirtualDisk", "key": key, "controllerKey": 1000, "unitNumber": unit,
        "capacityInKB": gib * 1024**2,
        "backing": {"fileName": f"[fast] {name}.vmdk", "thinProvisioned": True,
                    "datastore": ref("Datastore", "datastore-1")},
    }  # fmt: skip


def card(key: int, backing: dict) -> dict:
    return {"_typeName": "VirtualVmxnet3", "key": key, "macAddress": f"00:50:56:00:00:{key % 100:02}",
            "backing": backing}  # fmt: skip


def vm(moref: str, name: str, *devices: dict, folder: str = "group-v3", cpu: int = 2,
       memory: int = 4096, power: str = "poweredOn", template: bool = False, created: int = 200,
       snapshot_days: int | None = None, ip: str | None = None, **more) -> dict:  # fmt: skip
    props = {
        "config.template": template,
        "config.guestId": "ubuntu64Guest",
        "config.firmware": "efi",
        "config.createDate": ago(created),
        "config.hardware": {"numCPU": cpu, "memoryMB": memory, "device": list(devices)},
        "runtime.powerState": power,
        "runtime.host": ref("HostSystem", "host-9"),
        "resourcePool": ref("ResourcePool", "resgroup-8"),
        **more,
    }
    if ip:
        props["guest.net"] = [{"ipAddress": [ip, "fe80::1"]}]
    if snapshot_days is not None:
        props["snapshot"] = {"rootSnapshotList": [
            {"name": "before upgrade", "createTime": ago(snapshot_days), "childSnapshotList": []}]}  # fmt: skip
    parent = ("Folder", folder) if folder else None
    return obj("VirtualMachine", moref, name, parent, **props)


def estate() -> list[dict]:
    on_shop = {"port": {"portgroupKey": "dvportgroup-21", "switchUuid": "50 2a"}}
    on_standard = {"network": ref("Network", "network-30")}
    return [
        obj("Datacenter", "datacenter-2", "Lab", ("Folder", "group-d1")),
        obj("Folder", "group-v3", "vm", ("Datacenter", "datacenter-2")),
        obj("Folder", "group-v40", "shop", ("Folder", "group-v3")),
        obj("Folder", "group-n4", "network", ("Datacenter", "datacenter-2")),
        obj("Folder", "group-h5", "host", ("Datacenter", "datacenter-2")),
        obj("Folder", "group-s6", "datastore", ("Datacenter", "datacenter-2")),
        obj("ClusterComputeResource", "domain-c7", "compute", ("Folder", "group-h5"),
            resourcePool=ref("ResourcePool", "resgroup-8"), summary={"numHosts": 1}),
        obj("HostSystem", "host-9", "esx1.lab.test", ("ClusterComputeResource", "domain-c7"),
            **{"summary.hardware": {"numCpuCores": 16, "memorySize": 128 * 1024**3},
               "runtime.connectionState": "connected"}),
        obj("Datastore", "datastore-1", "fast", ("Folder", "group-s6"),
            summary={"capacity": 2048 * 1024**3, "freeSpace": 1024 * 1024**3, "type": "VMFS"}),
        obj("VmwareDistributedVirtualSwitch", "dvs-20", "main-switch", ("Folder", "group-n4"),
            uuid="50 2a"),
        obj("DistributedVirtualPortgroup", "dvportgroup-21", "shop-net", ("Folder", "group-n4"),
            key="dvportgroup-21",
            config={"distributedVirtualSwitch": ref("VmwareDistributedVirtualSwitch", "dvs-20"),
                    "numPorts": 8, "uplink": False,
                    "defaultPortConfig": {"vlan": {"vlanId": 40}}}),
        obj("Network", "network-30", "VM Network", ("Folder", "group-n4")),
        vm("vm-100", "web", disk(2000, 0, 40, "web"), disk(2001, 1, 100, "web_1"),
           card(4000, on_shop), ip="192.168.1.20",
           folder="group-v40"),
        vm("vm-101", "db", disk(2000, 0, 60, "db"), card(4000, on_standard),
           snapshot_days=20, folder="group-v40"),
        vm("vm-102", "old", disk(2000, 0, 20, "old"), power="poweredOff"),
        vm("vm-103", "gold", disk(2000, 0, 20, "gold"), template=True, power="poweredOff"),
    ]  # fmt: skip


class FakeVc:
    def __init__(self) -> None:
        self.objects = estate()
        self.events: dict[str, list] = {}  # moref: power events vCenter still has
        self.no_events = False
        self.requests: list[str] = []
        self.ca = ""
        self.url = ""

    async def handle(self, request: web.Request) -> web.Response:
        assert request.method == "POST" and request.path.startswith(BASE), request.path
        path = request.path.removeprefix(BASE)
        assert path.startswith(ALLOWED), f"a scan must only read: {path}"
        self.requests.append(path)
        body = await request.json() if request.can_read_body else None
        if path.endswith("/Login"):
            if body != {"userName": USER, "password": PASSWORD}:
                return web.json_response({"_typeName": "InvalidLogin"}, status=500)
            return web.json_response({"key": "s"}, headers={"vmware-api-session-id": SESSION})
        if request.headers.get("vmware-api-session-id") != SESSION:
            return web.json_response({"_typeName": "NotAuthenticated"}, status=500)
        if path.endswith("/Logout"):
            return web.Response(status=204)
        if path.endswith("/CreateContainerView"):
            return web.json_response(ref("ContainerView", "session[1]view"))
        if path.endswith("/RetrievePropertiesEx"):
            asked = body["specSet"][0]["objectSet"][0]["obj"]
            found = [o for o in self.objects
                     if asked["type"] == "ContainerView" or o["obj"] == asked]  # fmt: skip
            if asked["type"] != "ContainerView":
                return web.json_response({"objects": found})
            return web.json_response({"objects": found[:3], "token": "more"})
        if path.endswith("/ContinueRetrievePropertiesEx"):
            return web.json_response({"objects": self.objects[3:]})
        if self.no_events:
            return web.json_response({"_typeName": "NoPermission"}, status=500)
        moref = body["filter"]["entity"]["entity"]["value"]
        return web.json_response(self.events.get(moref, []))


@asynccontextmanager
async def serve(tmp_path):
    vc = FakeVc()
    vc.ca, name, key = authority("vCenter test CA")
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", vc.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=server_context(tmp_path, name, key))
        await site.start()
        vc.url = f"https://127.0.0.1:{runner.addresses[0][1]}"
        yield vc
    finally:
        await runner.cleanup()


def lend(hub, vc: FakeVc) -> None:
    hub.accounts = [{"id": "v1", "provider": "vsphere", "name": "Lab", "scope": "127.0.0.1"}]
    hub.lend["v1"] = {"endpoint": vc.url, "username": USER, "password": PASSWORD,
                      "ca_cert": vc.ca}  # fmt: skip
