"""A small Hetzner project in the fake cloud, in the shapes the Cloud API answers."""

from tests.fakecloud import HETZNER_TOKEN

PROJECT = "Shop"
ANY = ["0.0.0.0/0", "::/0"]
SECRET = "hunter2-hetzner-secret"
FSN = {"name": "fsn1"}
CREATED = "2026-10-01T09:00:00+00:00"


def estate(cloud) -> None:
    h = cloud.hetzner
    h.lists["servers"] = [
        {"id": 11, "name": "web-1", "status": "running", "created": CREATED, "location": FSN,
         "server_type": {"name": "cx22"}, "image": {"id": 5, "name": "ubuntu-24.04"},
         "labels": {"service": "shop", "environment": "prod"}, "volumes": [21],
         "public_net": {"ipv4": {"ip": "203.0.113.7"}, "ipv6": {"ip": "2001:db8::/64"},
                        "firewalls": [{"id": 41, "status": "applied"}]},
         "private_net": [{"network": 31, "ip": "10.0.1.2", "alias_ips": []}]},
        {"id": 12, "name": "old-ci", "status": "off", "created": CREATED,
         "server_type": {"name": "cx22"}, "datacenter": {"location": {"name": "nbg1"}},
         "labels": {"managed-by": "terraform"}, "volumes": [], "public_net": {},
         "private_net": []},
    ]  # fmt: skip
    h.lists["volumes"] = [
        {"id": 21, "name": "web-data", "size": 20, "format": "ext4", "server": 11,
         "status": "available", "location": FSN, "labels": {}, "created": CREATED},
        {"id": 22, "name": "leftover", "size": 50, "format": "xfs", "server": None,
         "status": "available", "location": FSN, "labels": {}, "created": CREATED},
    ]  # fmt: skip
    h.lists["networks"] = [
        {"id": 31, "name": "shop-net", "ip_range": "10.0.0.0/16", "labels": {},
         "subnets": [{"type": "cloud", "ip_range": "10.0.1.0/24", "network_zone": "eu-central",
                      "gateway": "10.0.0.1"}], "routes": [], "created": CREATED},
    ]  # fmt: skip
    h.lists["firewalls"] = [
        {"id": 41, "name": "web-fw", "labels": {}, "created": CREATED,
         "rules": [
             {"direction": "in", "protocol": "tcp", "port": "22", "source_ips": ANY},
             {"direction": "in", "protocol": "tcp", "port": "443", "source_ips": ANY},
             {"direction": "out", "protocol": "udp", "port": "53", "destination_ips": ANY},
         ],
         "applied_to": [{"type": "server", "server": {"id": 11}}]},
    ]  # fmt: skip
    h.lists["load_balancers"] = [
        {"id": 51, "name": "shop-lb", "labels": {}, "location": FSN, "created": CREATED,
         "load_balancer_type": {"name": "lb11"}, "algorithm": {"type": "round_robin"},
         "public_net": {"enabled": True, "ipv4": {"ip": "203.0.113.20"}},
         "services": [{"protocol": "http", "listen_port": 80, "destination_port": 8080,
                       "proxyprotocol": False,
                       "http": {"cookie_name": "HCLBSTICKY", "cookie_lifetime": 300, "certificates": [],
                                "redirect_http": False, "sticky_sessions": False, "timeout_idle": 60},
                       "health_check": {"protocol": "http", "port": 8080, "interval": 15, "timeout": 10,
                                        "retries": 3, "http": {"domain": "", "path": "/",
                                        "response": "", "tls": False, "status_codes": ["2??"]}}}],
         "targets": [{"type": "server", "server": {"id": 11}, "use_private_ip": False}]},
    ]  # fmt: skip
    h.lists["certificates"] = [
        {"id": 61, "name": "shop-cert", "type": "managed", "domain_names": ["shop.example"],
         "not_valid_after": "2026-12-20T00:00:00+00:00", "labels": {}, "created": CREATED},
    ]  # fmt: skip
    h.lists["ssh_keys"] = [
        {"id": 71, "name": "deploy", "fingerprint": "aa:bb", "public_key": "ssh-ed25519 AAAA",
         "labels": {}, "created": CREATED},
    ]  # fmt: skip
    h.lists["primary_ips"] = [
        {"id": 81, "name": "primary-ip-81", "ip": "203.0.113.7", "assignee_id": 11,
         "assignee_type": "server", "auto_delete": True, "type": "ipv4", "labels": {},
         "datacenter": {"location": FSN}, "created": CREATED},
    ]  # fmt: skip
    h.lists["images"] = [
        {"id": 91, "name": None, "description": "web-1 before upgrade", "type": "snapshot",
         "status": "available", "labels": {}, "created": CREATED},
    ]  # fmt: skip


def lend(hub) -> None:
    hub.accounts = [{"id": "h1", "provider": "hetzner", "name": PROJECT, "scope": PROJECT}]
    hub.lend["h1"] = {"token": HETZNER_TOKEN}
