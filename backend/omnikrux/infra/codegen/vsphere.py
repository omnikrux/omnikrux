"""VMware vSphere: neutral definitions as hashicorp/vsphere resources. The server, user and password
reach the provider as VSPHERE_SERVER, VSPHERE_USER and VSPHERE_PASSWORD, so no block names them.
A definition's region is the datacenter. A VM is a copy of a template, placed by the
`resource_pool_id` and `datastore_id` it is given. Build only creates: what exists is taken over
by Split and Write the code (check.py refuses adoption)."""

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident
from omnikrux.infra.codegen.hcl import Ref
from omnikrux.infra.codegen.proxmox import SIZE

SOURCE, VERSION = "hashicorp/vsphere", "2.18.0"


def provider(region: str, scope) -> dict:
    return {}


def vm(o: One) -> None:
    size = SIZE.fullmatch(str(o.core.get("size")))
    if not size:
        raise Broken(f"{o.key}: give the size as cores x GiB, such as 2x4")
    network = o.network()
    if not network:
        raise Broken(f"{o.key}: connect it to a port group")
    datacenter = o.data("vsphere_datacenter", {"name": o.region})
    template = o.data(
        "vsphere_virtual_machine",
        {"name": str(o.core.get("image")), "datacenter_id": Ref(f"{datacenter}.id")},
        suffix=f"_{o.n}",
    )
    disks = [{"label": "disk0", "unit_number": 0,
              "size": o.core.get("disk_gb") or Ref(f"{template}.disks[0].size"),
              "thin_provisioned": Ref(f"{template}.disks[0].thin_provisioned")}]  # fmt: skip
    mine = sorted(
        (
            d
            for d in o.doc.defs.values()
            if d.get("type") == "disk"
            and any(
                x.get("kind") == "attach" and x.get("to") == o.key for x in d.get("links") or []
            )
        ),
        key=lambda d: d["key"],
    )
    disks += [
        {
            "label": f"disk{number}",
            "unit_number": number + (number >= 7),  # 7 is the SCSI controller's own
            "size": (d.get("core") or {}).get("size_gb"),
        }
        for number, d in enumerate(mine, 1)
    ]
    o.resource("vsphere_virtual_machine", {
        "name": o.name(80),
        "num_cpus": int(size[1]),
        "memory": int(size[2]) * 1024,
        "guest_id": Ref(f"{template}.guest_id"),
        "scsi_type": Ref(f"{template}.scsi_type"),
        "firmware": Ref(f"{template}.firmware"),
        "clone": [{"template_uuid": Ref(f"{template}.id")}],
        "network_interface": [{
            "network_id": Ref(f"vsphere_distributed_port_group.{ident(network['key'])}.id"),
        }],
        "disk": disks,
    }, extras=True)  # fmt: skip


def disk(o: One) -> None:
    if not o.one("attach", "vm"):
        raise Broken(f"{o.key}: a VMware disk here lives inside a VM, attach it to one")


def network(o: One) -> None:
    o.resource("vsphere_distributed_port_group", {"name": o.name(80)}, extras=True)


TYPES = {f.__name__: f for f in (vm, disk, network)}


def import_id(type_: str, native: str) -> str:
    return native  # never used: Build does not adopt VMware resources


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    return {}  # the server is the account's own; a fake is just another address
