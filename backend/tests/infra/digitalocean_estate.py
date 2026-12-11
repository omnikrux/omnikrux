"""A small DigitalOcean team in the fake cloud, in the shapes the API answers."""

from tests.fakecloud import DO_TOKEN

TEAM = "Shop"
ANY = ["0.0.0.0/0", "::/0"]
CREATED = "2026-10-01T09:00:00Z"
FRA = {"slug": "fra1"}
VPC = "aaaa1111-0000-4000-8000-000000000001"
FW = "bbbb2222-0000-4000-8000-000000000002"
LB = "cccc3333-0000-4000-8000-000000000003"
DB = "dddd4444-0000-4000-8000-000000000004"
CERT = "eeee5555-0000-4000-8000-000000000005"
K8S = "ffff6666-0000-4000-8000-000000000006"
SECRET = "hunter2-do-secret"


def estate(cloud) -> None:
    d = cloud.digitalocean
    d.lists["droplets"] = [
        {
            "id": 11,
            "name": "web-1",
            "status": "active",
            "created_at": CREATED,
            "region": FRA,
            "size_slug": "s-1vcpu-1gb",
            "image": {"slug": "ubuntu-24-04-x64"},
            "vpc_uuid": VPC,
            "tags": ["service:shop", "environment:prod"],
            "volume_ids": ["vol-21"],
            "networks": {
                "v4": [
                    {"ip_address": "203.0.113.7", "type": "public"},
                    {"ip_address": "10.10.0.2", "type": "private"},
                ],
                "v6": [],
            },
        },
        {
            "id": 12,
            "name": "old-ci",
            "status": "off",
            "created_at": CREATED,
            "region": FRA,
            "size_slug": "s-1vcpu-1gb",
            "tags": ["managed-by:terraform"],
            "volume_ids": [],
            "networks": {},
        },
        {
            "id": 13,
            "name": "pool-node",
            "status": "active",
            "created_at": CREATED,
            "region": FRA,
            "size_slug": "s-2vcpu-4gb",
            "tags": ["k8s:" + K8S],
            "volume_ids": [],
            "networks": {},
        },
    ]
    d.lists["volumes"] = [
        {
            "id": "vol-21",
            "name": "web-data",
            "size_gigabytes": 20,
            "filesystem_type": "ext4",
            "droplet_ids": [11],
            "region": FRA,
            "tags": [],
            "created_at": CREATED,
        },
        {
            "id": "vol-22",
            "name": "leftover",
            "size_gigabytes": 50,
            "filesystem_type": "xfs",
            "droplet_ids": [],
            "region": FRA,
            "tags": [],
            "created_at": CREATED,
        },
    ]
    d.lists["vpcs"] = [
        {
            "id": VPC,
            "name": "shop-net",
            "ip_range": "10.10.0.0/20",
            "region": "fra1",
            "default": False,
            "created_at": CREATED,
        },
    ]
    d.lists["firewalls"] = [
        {
            "id": FW,
            "name": "web-fw",
            "status": "succeeded",
            "created_at": CREATED,
            "droplet_ids": [11],
            "tags": [],
            "inbound_rules": [
                {"protocol": "tcp", "ports": "22", "sources": {"addresses": ANY}},
                {"protocol": "tcp", "ports": "443", "sources": {"addresses": ANY}},
            ],
            "outbound_rules": [
                {"protocol": "udp", "ports": "53", "destinations": {"addresses": ANY}},
            ],
        },
    ]
    d.lists["databases"] = [
        {
            "id": DB,
            "name": "shop-db",
            "engine": "pg",
            "version": "16",
            "size": "db-s-1vcpu-1gb",
            "region": "fra1",
            "status": "online",
            "storage_size_mib": 10240,
            "num_nodes": 1,
            "private_network_uuid": VPC,
            "tags": [],
            "created_at": CREATED,
            "connection": {"uri": "postgres://doadmin:" + SECRET + "@db", "password": SECRET},
            "private_connection": {"password": SECRET},
            "users": [{"name": "doadmin", "password": SECRET}],
        },
    ]
    d.lists["domains"] = [{"name": "shop.example", "ttl": 1800}]
    d.lists["domains/shop.example/records"] = [
        {"id": 1, "type": "SOA", "name": "@", "data": "1800"},
        {"id": 2, "type": "A", "name": "www", "data": "203.0.113.7", "ttl": 3600},
    ]
    d.lists["load_balancers"] = [
        {
            "id": LB,
            "name": "shop-lb",
            "ip": "203.0.113.20",
            "status": "active",
            "region": FRA,
            "created_at": CREATED,
            "droplet_ids": [11],
            "vpc_uuid": VPC,
            "forwarding_rules": [
                {
                    "entry_protocol": "https",
                    "entry_port": 443,
                    "target_protocol": "http",
                    "target_port": 8080,
                    "certificate_id": CERT,
                }
            ],
        },
    ]
    d.lists["certificates"] = [
        {
            "id": CERT,
            "name": "shop-cert",
            "type": "lets_encrypt",
            "dns_names": ["shop.example"],
            "not_after": "2026-12-20T00:00:00Z",
            "state": "verified",
            "created_at": CREATED,
        },
    ]
    d.lists["kubernetes/clusters"] = [
        {
            "id": K8S,
            "name": "shop-k8s",
            "region": "fra1",
            "version": "1.31.1-do.0",
            "status": {"state": "running"},
            "tags": ["k8s", "k8s:" + K8S],
            "vpc_uuid": VPC,
            "created_at": CREATED,
        },
    ]
    d.lists["account/keys"] = [
        {"id": 71, "name": "deploy", "fingerprint": "aa:bb", "public_key": "ssh-ed25519 AAAA"},
    ]
    d.lists["reserved_ips"] = [{"ip": "203.0.113.50", "region": FRA, "droplet": None}]
    d.lists["snapshots"] = [
        {"id": "91", "name": "web-1 before upgrade", "regions": ["fra1"], "created_at": CREATED},
    ]


def lend(hub) -> None:
    hub.accounts = [{"id": "d1", "provider": "digitalocean", "name": TEAM, "scope": TEAM}]
    hub.lend["d1"] = {"token": DO_TOKEN}
