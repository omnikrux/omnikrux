"""A small Proxmox VE server: canned API answers served over HTTPS with its own certificate
authority, which is what a real install has. Loopback only; no real Proxmox was asked."""

import datetime as dt
import ipaddress
import ssl
from contextlib import asynccontextmanager

from aiohttp import web
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

TOKEN_ID = "omnikrux@pve!read"
TOKEN_SECRET = "11111111-2222-3333-4444-555555555555"
TOKEN = f"{TOKEN_ID}={TOKEN_SECRET}"
SECRET = "hunter2-proxmox-secret"


def _certificate(name, key, issuer, signer, *extensions):
    now = dt.datetime.now(dt.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()),
            critical=False,
        )
    )
    for extension, critical in extensions:
        builder = builder.add_extension(extension, critical=critical)
    return builder.sign(signer, hashes.SHA256())


def authority(label: str = "Proxmox test CA"):
    """(CA PEM, its name, its key)."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, label)])
    usage = x509.KeyUsage(False, False, False, False, False, True, True, False, False)
    cert = _certificate(
        name, key, name, key, (x509.BasicConstraints(True, None), True), (usage, True)
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode(), name, key


def server_context(tmp_path, ca_name, ca_key) -> ssl.SSLContext:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "pve")])
    address = x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
    cert = _certificate(name, key, ca_name, ca_key, (address, False))
    pem = tmp_path / "pve.pem"
    pem.write_bytes(
        cert.public_bytes(serialization.Encoding.PEM)
        + key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    return context


def answers() -> dict:
    node = "pve1"
    rule = {"type": "in", "action": "ACCEPT", "enable": 1}
    # fmt: off
    found = {
        "version": {"version": "8.4.1"},
        "cluster/resources": [
            {"type": "node", "node": node, "status": "online"},
            {"type": "storage", "node": node, "storage": "local-lvm", "status": "available"},
            {
                "type": "qemu",
                "node": node,
                "vmid": 100,
                "name": "web",
                "status": "running",
                "maxcpu": 2,
                "maxmem": 4 * 1024**3,
                "tags": "env:prod;service:shop",
            },
            {
                "type": "qemu",
                "node": node,
                "vmid": 9000,
                "name": "ubuntu-template",
                "status": "stopped",
                "template": 1,
                "maxcpu": 1,
                "maxmem": 1024**3,
            },
            {
                "type": "lxc",
                "node": node,
                "vmid": 101,
                "name": "cache",
                "status": "running",
                "maxcpu": 1,
                "maxmem": 1024**3,
                "tags": "env:prod;service:shop",
            },
        ],
        f"nodes/{node}/network": [
            {
                "type": "bridge",
                "iface": "vmbr0",
                "active": 1,
                "cidr": "192.168.1.10/24",
                "gateway": "192.168.1.1",
                "bridge_ports": "eno1",
            },
            {"type": "eth", "iface": "eno1", "active": 1},
        ],
        "cluster/sdn/vnets": [{"vnet": "shopnet", "zone": "shop", "alias": "shop-net"}],
        "cluster/sdn/vnets/shopnet/subnets": [
            {
                "subnet": "shop-10.0.0.0-24",
                "vnet": "shopnet",
                "cidr": "10.0.0.0/24",
                "gateway": "10.0.0.1",
            }
        ],
        "cluster/firewall/options": {"enable": 1},
        "cluster/firewall/rules": [rule | {"proto": "tcp", "dport": "8006"}],
        "cluster/firewall/groups": [{"group": "web"}],
        "cluster/firewall/groups/web": [
            rule | {"proto": "tcp", "dport": "22"},
            rule | {"proto": "tcp", "dport": "443"},
        ],
        "cluster/backup": [{"id": "backup-1", "vmid": "101", "enabled": 1}],
        f"nodes/{node}/qemu/100/config": {
            "name": "web",
            "cores": 2,
            "memory": "4096",
            "ostype": "l26",
            "onboot": 1,
            "scsi0": "local-lvm:vm-100-disk-0,size=32G",
            "ide2": "local-lvm:vm-100-cloudinit,media=cdrom",
            "scsihw": "virtio-scsi-pci",
            "net0": "virtio=BC:24:11:00:00:01,bridge=vmbr0",
            "cipassword": SECRET,
            "ipconfig0": "ip=192.168.1.20/24,gw=192.168.1.1",
            "tags": "env:prod;service:shop",
        },
        f"nodes/{node}/qemu/100/firewall/options": {"enable": 0},
        f"nodes/{node}/qemu/100/firewall/rules": [{"type": "group", "action": "web", "enable": 1}],
        f"nodes/{node}/lxc/101/firewall/options": {},
        f"nodes/{node}/lxc/101/firewall/rules": [],
        f"nodes/{node}/qemu/9000/config": {
            "name": "ubuntu-template",
            "scsi0": "local-lvm:base-9000-disk-0,size=8G",
        },
        f"nodes/{node}/qemu/9000/firewall/options": {},
        f"nodes/{node}/qemu/9000/firewall/rules": [],
        "pools": [],
        f"nodes/{node}/lxc/101/interfaces": [{"name": "eth0", "inet": "10.0.0.5/24"}],
        f"nodes/{node}/lxc/101/config": {
            "hostname": "cache",
            "ostype": "debian",
            "cores": 1,
            "memory": 1024,
            "unprivileged": 1,
            "rootfs": "local-lvm:vm-101-disk-0,size=8G",
            "net0": "name=eth0,bridge=shopnet,ip=10.0.0.5/24",
        },
    }
    # fmt: on
    # the provider also reads single items: each rule, VNet and subnet, and a guest's status
    for path, value in list(found.items()):
        if path.endswith("/rules") or path.startswith("cluster/firewall/groups/"):
            value = found[path] = [{"pos": i} | rule for i, rule in enumerate(value)]
            # the real API answers a number in the list and text for one rule
            found |= {f"{path}/{r['pos']}": r | {"pos": str(r["pos"])} for r in value}
        elif path == "cluster/sdn/vnets":
            found |= {f"{path}/{vnet['vnet']}": vnet for vnet in value}
        elif path.endswith("/subnets"):
            found |= {f"{path}/{subnet['subnet']}": subnet for subnet in value}
        elif path.endswith("/config"):
            guest = path.removesuffix("/config")
            vmid = int(guest.rsplit("/", 1)[1])
            found[f"{guest}/status/current"] = {"status": "running", "vmid": vmid}
    return found


class FakePve:
    def __init__(self) -> None:
        self.answers = answers()
        self.refused: set[str] = set()  # paths that answer 403
        self.silent: set[str] = set()  # paths of a node that stopped answering: 595
        self.tokens = {TOKEN}
        self.requests: list[tuple[str, str]] = []
        self.url = ""
        self.ca = ""

    async def handle(self, request: web.Request) -> web.Response:
        path = request.path.removeprefix("/api2/json/")
        self.requests.append((request.method, path))
        if request.headers.get("Authorization", "").removeprefix("PVEAPIToken=") not in self.tokens:
            return web.json_response({"data": None, "message": "no such token"}, status=401)
        if path in self.refused:
            return web.json_response(
                {"data": None, "message": "Permission check failed"}, status=403
            )
        if path in self.silent:
            return web.json_response({"data": None}, status=595)
        if path not in self.answers:
            return web.json_response({"data": None}, status=404)
        return web.json_response({"data": self.answers[path]})


@asynccontextmanager
async def serve(tmp_path):
    pve = FakePve()
    pve.ca, name, key = authority()
    app = web.Application()
    app.router.add_route("*", "/{path:.*}", pve.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    try:
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=server_context(tmp_path, name, key))
        await site.start()
        pve.url = f"https://127.0.0.1:{runner.addresses[0][1]}"
        yield pve
        assert {method for method, _ in pve.requests} <= {"GET"}, "a scan must only read"
    finally:
        await runner.cleanup()


def lend(hub, pve: FakePve) -> None:
    hub.accounts = [{"id": "p1", "provider": "proxmox", "name": "Lab", "scope": "127.0.0.1"}]
    hub.lend["p1"] = {"endpoint": pve.url, "token": TOKEN, "ca_cert": pve.ca}
