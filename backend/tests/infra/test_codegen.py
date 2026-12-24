"""The translator. Golden files are the `.tf` each cloud gets; after a deliberate change,
regenerate them with UPDATE_GOLDEN=1 and read the diff."""

import json
import os
import re
from pathlib import Path

import pytest

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra import codegen
from omnikrux.infra.codegen import check
from omnikrux.infra.codegen import disks as disk_places
from omnikrux.infra.codegen.check import field_label, secret_name, validate
from omnikrux.infra.codegen.hcl import quote

GOLDEN = Path(__file__).parent / "golden"

# cloud -> (region, vm size, image, disk type, db size, db version, node size)
CLOUDS = {
    "aws": ("eu-central-1", "t3.small", "ami-0abc", "gp3", "db.t4g.micro", "16", "t3.medium"),
    "azure": ("westeurope", "Standard_B2s", "Canonical:ubuntu-24_04-lts:server:latest",
              "Premium_LRS", "B_Standard_B1ms", "16", "Standard_D2s_v5"),
    "gcp": ("europe-west3", "e2-small", "debian-cloud/debian-12", "pd-balanced",
            "db-f1-micro", "16", "e2-medium"),
    "oci": ("eu-frankfurt-1", "VM.Standard.E4.Flex", "ocid1.image.oc1..aaa", None,
            "MySQL.Free", "8.4", "VM.Standard.E4.Flex"),
}  # fmt: skip
EXTRAS = {
    "azure": {
        "certificate": {
            "key_vault_id": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/net/providers/Microsoft.KeyVault/vaults/v",
            "issuer_name": "Self",
        },
        "database": {
            "delegated_subnet_id": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/net/providers/Microsoft.Network/virtualNetworks/n/subnets/db",
            "private_dns_zone_id": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/net/providers/Microsoft.Network/privateDnsZones/z.postgres.database.azure.com",
        },
    },
    "oci": {
        "certificate": {"issuer_certificate_authority_id": "ocid1.certificateauthority.oc1..aaa"},
        "kubernetes": {"node_image_id": "ocid1.image.oc1..node"},
    },
}


def make(cloud, key, type_, core, *links, **more):
    return {
        "key": key,
        "type": type_,
        "provider": cloud,
        "account_id": "acc12345-6789",
        "region": CLOUDS[cloud][0],
        "core": core,
        "extras": dict(EXTRAS.get(cloud, {}).get(type_, {})),
        "links": [{"to": to, "kind": kind} for to, kind in links],
        "adopted_from": None,
    } | more


def everything(cloud):
    _, size, image, disk_type, db_size, db_version, node = CLOUDS[cloud]
    rules = [
        {"direction": "in", "protocol": "tcp", "ports": "443", "peer": "0.0.0.0/0",
         "action": "allow"},
        {"direction": "in", "protocol": "tcp", "ports": "8000-8100", "peer": "10.0.0.0/16",
         "action": "allow"},
        {"direction": "out", "protocol": "all", "ports": "", "peer": "0.0.0.0/0",
         "action": "allow"},
    ]  # fmt: skip
    disk = {"size_gb": 100} | ({"disk_type": disk_type} if disk_type else {})
    engine = "mysql" if cloud == "oci" else "postgres"
    listeners = [
        {"port": 80, "protocol": "tcp" if cloud == "azure" else "http"},
        {"port": 443, "protocol": "tcp"}
        if cloud == "azure"
        else {"port": 443, "protocol": "https", "certificate_key": "cert"},
    ]

    def protect(type_):
        takes = {"database": ("aws",), "load_balancer": ("aws", "oci")}[type_]
        return [("web-fw", "firewall")] if cloud in takes else []

    return {
        "service": "shop",
        "name": "staging",
        "definitions": [
            make(cloud, "net", "network", {"cidr": "10.0.0.0/16", "subnets": [
                {"name": "front", "cidr": "10.0.1.0/24", "public": True},
                {"name": "back", "cidr": "10.0.2.0/24", "public": False},
            ]}),
            make(cloud, "web-fw", "firewall", {"rules": rules}, ("net", "network")),
            make(cloud, "web", "vm",
                 {"size": size, "image": image, "disk_gb": 30, "public_ip": True},
                 ("net", "network"), ("web-fw", "firewall")),
            make(cloud, "data", "disk", disk, ("web", "attach")),
            make(cloud, "db", "database",
                 {"engine": engine, "version": db_version, "size": db_size, "storage_gb": 50,
                  "backups_days": 7, "public": False},
                 ("net", "network"), *protect("database")),
            make(cloud, "files", "bucket",
                 {"public": False, "versioning": True, "encryption": True}),
            make(cloud, "cert", "certificate",
                 {"domains": ["shop.example.com"], "validation": "dns"}),
            make(cloud, "front", "load_balancer",
                 {"scheme": "tcp" if cloud == "azure" else "http", "listeners": listeners},
                 ("net", "network"), *protect("load_balancer"), ("web", "target")),
            make(cloud, "zone", "dns_zone",
                 {"domain": "example.com", "records": [
                     {"name": "shop", "type": "A", "ttl": 300, "values": ["192.0.2.10"]},
                 ]},
                 ("front", "record")),
            make(cloud, "cluster", "kubernetes",
                 {"version": "1.33",
                  "node_pools": [{"name": "main", "size": node, "min": 1, "max": 3}]},
                 ("net", "network")),
        ],
    }  # fmt: skip


def check_golden(folder, files):
    where = GOLDEN / folder
    if os.environ.get("UPDATE_GOLDEN"):
        where.mkdir(parents=True, exist_ok=True)
        for old in where.glob("*.tf"):
            old.unlink()
        for name, text in files.items():
            (where / name).write_text(text, encoding="utf-8", newline="\n")
    assert sorted(files) == sorted(p.name for p in where.glob("*.tf"))
    for name, text in files.items():
        assert text == (where / name).read_text(encoding="utf-8"), f"{folder}/{name}"


def hetzner_environment():
    def one(key, type_, core, *links, **more):
        return make("oci", key, type_, core, *links, **more) | {
            "provider": "hetzner",
            "region": "fsn1",
            "extras": {},
        }

    rules = [
        {"direction": "in", "protocol": "tcp", "ports": "443", "peer": "0.0.0.0/0",
         "action": "allow"},
        {"direction": "in", "protocol": "tcp", "ports": "443", "peer": "::/0", "action": "allow"},
        {"direction": "in", "protocol": "tcp", "ports": "8000-8100", "peer": "net",
         "action": "allow"},
        {"direction": "out", "protocol": "icmp", "ports": "", "peer": "0.0.0.0/0",
         "action": "allow"},
    ]  # fmt: skip
    return {
        "service": "shop",
        "name": "staging",
        "definitions": [
            one("net", "network",
                {"cidr": "10.0.0.0/16", "subnets": [{"name": "front", "cidr": "10.0.1.0/24"}]}),
            one("web-fw", "firewall", {"rules": rules}),
            one("web", "vm",
                {"size": "cx22", "image": "ubuntu-24.04", "public_ip": True},
                ("net", "network"), ("web-fw", "firewall")),
            one("data", "disk", {"size_gb": 100, "disk_type": "ext4"}, ("web", "attach")),
            one("cert", "certificate", {"domains": ["shop.example.com"]}),
            one("front", "load_balancer",
                {"scheme": "http", "listeners": [{"port": 443, "protocol": "https", "certificate_key": "cert"}]},
                ("net", "network"), ("web", "target")),
        ],
    }  # fmt: skip


def proxmox_environment():
    def one(key, type_, core, *links, **more):
        return make("oci", key, type_, core, *links, **more) | {
            "provider": "proxmox",
            "region": "pve1",
            "extras": {},
        }

    rules = [
        {"direction": "in", "protocol": "tcp", "ports": "443", "peer": "0.0.0.0/0",
         "action": "allow"},
        {"direction": "in", "protocol": "tcp", "ports": "8000-8100", "peer": "net",
         "action": "allow"},
        {"direction": "out", "protocol": "all", "ports": "", "peer": "0.0.0.0/0",
         "action": "deny"},
    ]  # fmt: skip
    return {
        "service": "shop",
        "name": "staging",
        "definitions": [
            one("net", "network",
                {"cidr": "10.0.0.0/16", "subnets": [{"name": "front", "cidr": "10.0.1.0/24"}]}),
            one("web-fw", "firewall", {"rules": rules}),
            one("web", "vm", {"size": "2x4", "image": "local:iso/noble.img", "disk_gb": 30},
                ("net", "network"), ("web-fw", "firewall")),
            one("copy", "vm", {"size": "1x2", "image": "9000"}),
            one("data", "disk", {"size_gb": 100, "disk_type": "raw"}, ("web", "attach")),
        ],
    }  # fmt: skip


def test_proxmox_types():
    environment = proxmox_environment()
    for d in environment["definitions"]:
        assert codegen.validate(d) == [], d["key"]
    check_golden("proxmox", codegen.render(environment))


def vsphere_environment():
    def one(key, type_, core, *links, **more):
        return make("oci", key, type_, core, *links, **({"extras": {}} | more)) | {
            "provider": "vsphere",
            "region": "Lab",
        }

    placed = {"resource_pool_id": "resgroup-8", "datastore_id": "datastore-1"}
    return {
        "service": "shop",
        "name": "staging",
        "definitions": [
            one("net", "network", {}, extras={"distributed_virtual_switch_uuid": "50 2a"}),
            one("web", "vm", {"size": "2x4", "image": "ubuntu-24", "disk_gb": 40},
                ("net", "network"), extras=placed),
            one("copy", "vm", {"size": "1x2", "image": "ubuntu-24"}, ("net", "network"),
                extras=placed),
            one("data", "disk", {"size_gb": 100}, ("web", "attach")),
        ],
    }  # fmt: skip


def test_vsphere_types():
    environment = vsphere_environment()
    for d in environment["definitions"]:
        assert codegen.validate(d) == [], d["key"]
    check_golden("vsphere", codegen.render(environment))


def test_vsphere_says_what_is_missing_in_plain_words():
    empty = [d | {"core": {}, "links": []} for d in proxmox_environment()["definitions"]]
    said = [
        p["message"]
        for d in vsphere_environment()["definitions"] + empty
        for p in codegen.validate(d | {"extras": {}})
    ]
    assert {"Resource pool is needed.", "Datastore is needed."} <= set(said)
    assert not [m for m in said if "_" in m]


def test_every_extra_a_cloud_asks_for_has_plain_words():
    asked = {n for names in check._NEW_EXTRAS.values() for n in names}
    assert asked | {"delegated_subnet_id", "private_dns_zone_id"} <= set(check._EXTRA_LABELS)


def test_a_vsphere_disk_without_a_vm_says_so():
    disk = make("oci", "data", "disk", {"size_gb": 10}) | {"provider": "vsphere", "extras": {}}
    assert {"field": "links", "message": "Attach this to a VM."} in codegen.validate(disk)


def test_hetzner_types():
    environment = hetzner_environment()
    for d in environment["definitions"]:
        assert codegen.validate(d) == [], d["key"]
    check_golden("hetzner", codegen.render(environment))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_all_ten_types(cloud):
    environment = everything(cloud)
    assert {d["type"] for d in environment["definitions"]} == set(codegen.check.CORE)
    for definition in environment["definitions"]:
        assert codegen.validate(definition) == [], definition["key"]
    files = codegen.render(environment)
    assert "fix_the_problems" not in files["main.tf"]
    check_golden(cloud, files)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_passwords_are_sensitive_variables(cloud):
    files = codegen.render(everything(cloud))
    assert 'variable "db__password"' in files["variables.tf"]
    assert "sensitive   = true" in files["variables.tf"]
    assert "var.db__password" in files["main.tf"]


def one(definition, **environment):
    return codegen.render({"service": "s", "name": "e", "definitions": [definition], **environment})


def test_text_can_never_become_code():
    assert quote('a"\n${file("/etc/passwd")} %{x}') == r'"a\"\n$${file(\"/etc/passwd\")} %%{x}"'
    bad = make("aws", "files", "bucket", {}, extras={"tags": {'a" = 1': "${var.db__password}"}})
    assert '"a\\" = 1" = "$${var.db__password}"' in one(bad)["main.tf"]


@pytest.mark.parametrize(
    "extras",
    [
        {"provisioner": [{"local_exec": "x"}]},
        {"lifecycle": [{"ignore_changes": []}]},
        {'x = file("/etc/passwd")\ny': 1},
        {"rule": [{"count": 2}]},
        {"rule": [{"a}\nb": 2}]},
        {"password": "hunter2"},
        {"admin_password": "hunter2"},
    ],
)
def test_extras_that_are_not_plain_arguments_stop_the_plan(extras):
    definition = make("aws", "files", "bucket", {}, extras=extras)
    assert codegen.validate(definition)
    main = one(definition)["main.tf"]
    assert "var.fix_the_problems_of_files" in main
    assert "resource" not in main
    assert not [line for line in main.splitlines() if "hunter2" in line]


def test_a_broken_link_stops_the_plan_instead_of_dropping_the_resource():
    definition = make(
        "aws", "web", "vm", {"size": "t3.small", "image": "ami-1"}, ("gone", "network")
    )
    assert "var.fix_the_problems_of_web" in one(definition)["main.tf"]


@pytest.mark.parametrize("cloud", ["azure", "gcp", "oci"])
def test_a_firewall_that_would_not_apply_is_refused(cloud):
    definition = make(cloud, "db", "database", {}, ("fw", "firewall"), adopted_from="x")
    assert "links" in [p["field"] for p in codegen.validate(definition)]


@pytest.mark.parametrize(
    ("cloud", "scheme", "protocol", "fits"),
    [("gcp", "tcp", "http", False), ("gcp", "http", "https", True), ("gcp", "tcp", "udp", False),
     ("oci", "tcp", "udp", False), ("oci", "tcp", "https", True)],
)  # fmt: skip
def test_a_listener_the_cloud_cannot_make_is_refused(cloud, scheme, protocol, fits):
    core = {"scheme": scheme, "listeners": [{"port": 80, "protocol": protocol}]}
    definition = make(cloud, "front", "load_balancer", core, ("net", "network"))
    assert ("core.listeners" not in [p["field"] for p in codegen.validate(definition)]) is fits


def test_a_private_google_database_needs_a_network():
    core = {"engine": "postgres", "version": "16", "size": "db-f1-micro", "storage_gb": 10}
    lone = make("gcp", "db", "database", core)
    assert "links" in [p["field"] for p in codegen.validate(lone)]
    lone["core"]["public"] = True
    assert "links" not in [p["field"] for p in codegen.validate(lone)]


def test_a_google_database_on_a_network_gets_no_public_address():
    core = {"engine": "postgres", "version": "16", "size": "db-f1-micro", "storage_gb": 10}
    net = make("gcp", "net", "network", {"cidr": "10.0.0.0/16"})
    db = make("gcp", "db", "database", core, ("net", "network"))
    main = codegen.render({"service": "s", "name": "e", "definitions": [net, db]})["main.tf"]
    assert re.search(r"ipv4_enabled\s+= false", main)


def test_names_read_back_to_the_key():
    environment = everything("aws")
    keys = {d["key"] for d in environment["definitions"]}
    main = codegen.render(environment)["main.tf"]
    names = [line.split('"')[3] for line in main.splitlines() if line.startswith("resource ")]
    assert {n.split("__")[0].replace("_", "-") for n in names} == keys


@pytest.mark.parametrize("key", ["1db", "a--b", "-a", "a-", "a" * 41])
def test_a_key_the_engine_could_not_read_back_is_refused(key):
    assert [p["field"] for p in codegen.validate(make("aws", key, "bucket", {}))] == ["key"]


def test_a_removed_definition_keeps_its_provider():
    gone = make("gcp", "files", "bucket", {})
    files = codegen.render({"service": "s", "name": "e", "definitions": [], "removed": [gone]})
    assert 'provider "google"' in files["providers.tf"]
    assert "resource" not in files["main.tf"]


@pytest.mark.parametrize(
    ("type_", "core", "field"),
    [
        ("network", {"cidr": "10.0.0.1"}, "core.cidr"),
        ("firewall", {"rules": [{"direction": "in", "protocol": "tcp", "ports": "9-1",
                                 "peer": "0.0.0.0/0", "action": "allow"}]}, "core.rules.0.ports"),
        ("firewall", {"rules": [{"direction": "in", "protocol": "all", "ports": "",
                                 "peer": "0.0.0.0/0", "action": "deny"}]}, "core.rules.0.action"),
        ("database", {"engine": "oracle"}, "core.engine"),
        ("dns_zone", {"domain": "not a domain"}, "core.domain"),
        ("bucket", {"public": "yes"}, "core.public"),
        ("bucket", {"colour": "red"}, "core.colour"),
        ("vm", {}, "core.size"),
    ],
)  # fmt: skip
def test_validate_names_the_field(type_, core, field):
    problems = codegen.validate(make("aws", "x", type_, core))
    assert field in [p["field"] for p in problems]
    assert all(p["message"] for p in problems)


@pytest.mark.parametrize("definition", [{}, {"key": None}, {"key": "a", "core": 3, "links": 1}])
def test_nonsense_never_raises(definition):
    assert codegen.validate(definition)
    assert "fix_the_problems" in one(definition)["main.tf"]


@pytest.mark.parametrize(
    ("type_", "core", "extras"),
    [
        ("bucket", {}, {"password": 12345678}),
        ("bucket", {}, {"_scope": {"x": 1}}),
        ("bucket", {}, {"_import_id": 5}),
        ("load_balancer", {"listeners": [{"port": 80, "protocol": "tcp", "certificate_key": []}]},
         {}),
    ],
)  # fmt: skip
def test_input_that_would_leak_or_crash_is_refused(type_, core, extras):
    definition = make("aws", "x", type_, core, extras=extras)
    assert codegen.validate(definition)
    assert "fix_the_problems" in one(definition)["main.tf"]


def test_aws_listeners_and_records_match_the_load_balancer():
    listeners = [{"port": 443, "protocol": "tcp", "certificate_key": "cert"}]
    environment = everything("aws")
    by_key = {d["key"]: d for d in environment["definitions"]}
    by_key["front"]["core"] = {"scheme": "tcp", "listeners": listeners}
    by_key["zone"]["core"]["records"] = [{"name": "@", "type": "A", "ttl": 60, "values": ["front"]}]
    main = codegen.render(environment)["main.tf"]
    assert '"TLS"' in main and "evaluate_target_health" in main
    by_key["front"]["core"]["scheme"] = "http"
    assert [p["field"] for p in codegen.validate(by_key["front"])] == ["core.listeners"]


def _fake_aws(url="http://127.0.0.1:5000", *left_out):
    names = [n for n in vars(CloudEndpoints()) if n.startswith("aws_") and n not in left_out]
    return CloudEndpoints.from_json(json.dumps(dict.fromkeys(names, url)))


def test_the_aws_provider_goes_local_only_with_an_endpoint_override():
    environment = {"definitions": [make("aws", "data", "disk", {"size_gb": 1, "disk_type": "gp3"})]}
    plain = codegen.render(environment)
    assert "endpoints" not in plain["providers.tf"]
    assert codegen.render(environment | {"endpoints": CloudEndpoints()}) == plain
    # another cloud's fake changes nothing for AWS
    azure_only = CloudEndpoints.from_json('{"azure_arm": "http://127.0.0.1:1"}')
    assert codegen.render(environment | {"endpoints": azure_only}) == plain
    assert codegen.aws.local_env(azure_only) == {}

    code = codegen.render(environment | {"endpoints": _fake_aws()})["providers.tf"]
    for service in ("acm", "ec2", "eks", "elbv2", "iam", "rds", "route53", "s3", "sts"):
        assert re.search(rf'\n    {service} += "http://127\.0\.0\.1:5000"', code), service
    for flag in ("skip_credentials_validation", "skip_requesting_account_id",
                 "skip_metadata_api_check", "s3_use_path_style"):  # fmt: skip
        assert re.search(rf'{flag} += "?true"?', code), flag
    assert codegen.aws.local_env(_fake_aws()) == {"AWS_ENDPOINT_URL": "http://127.0.0.1:5000"}


def test_a_half_set_aws_override_is_refused_so_nothing_reaches_the_real_cloud():
    environment = {"definitions": [make("aws", "data", "disk", {"size_gb": 1, "disk_type": "gp3"})]}
    half = _fake_aws("http://127.0.0.1:5000", "aws_rds")
    with pytest.raises(ValueError, match="aws_rds"):
        codegen.render(environment | {"endpoints": half})
    with pytest.raises(ValueError, match="aws_rds"):
        codegen.aws.local_env(half)


def test_a_plan_saved_before_the_override_changed_is_refused():
    environment = {"definitions": [make("aws", "data", "disk", {"size_gb": 1, "disk_type": "gp3"})]}
    off, on = CloudEndpoints(), _fake_aws()
    plain = codegen.render(environment)
    local = codegen.render(environment | {"endpoints": on})
    assert codegen.aws.stale(on, plain) and codegen.aws.stale(off, local)
    assert not codegen.aws.stale(on, local) and not codegen.aws.stale(off, plain)


@pytest.mark.parametrize("name", ["DbPassword", "db-password", "apiToken", "DB_PASSWORD"])
def test_a_secret_under_any_spelling_in_a_map_is_refused(name):
    assert secret_name(name)
    definition = {"key": "web", "type": "bucket", "provider": "aws", "account_id": "a",
                  "region": "eu-central-1", "extras": {"metadata": {name: "x"}}}  # fmt: skip
    assert [p["field"] for p in validate(definition)] == [f"extras.metadata.{name}"]


def test_the_usual_cloud_key_names_are_secret():
    names = ["AWS_SECRET_ACCESS_KEY", "secret_key", "SecretAccessKey", "primary_access_key",
             "connection_string", "private_key_pem"]  # fmt: skip
    assert all(map(secret_name, names))


def test_names_about_secrets_stay_visible():
    assert not any(
        map(
            secret_name,
            ["password_length", "kms_key_id", "secret_arn", "SecretArn", "access_key_id"],
        )
    )


def test_a_problem_reads_with_the_form_labels():
    network = make("aws", "app-net", "network", {"cidr": "10.0.0.0/16",
                   "subnets": [{"name": "a", "cidr": "nope", "zone": "", "public": False}]})  # fmt: skip
    main = one(network)["main.tf"]
    assert "# app-net: Subnet 1, Address range: " in main
    assert "core." not in main and "stop_" not in main
    assert "var.fix_the_problems_of_app_net" in main  # still no plan gets past it


@pytest.mark.parametrize(
    "subnets,expected", [([], ["web", "db"]), (["a"], ["db"]), (["a", "b"], [])]
)
def test_a_network_without_the_subnets_needed_is_a_problem(subnets, expected):
    listed = [
        {"name": z, "cidr": f"10.0.{i}.0/24", "zone": f"eu-west-1{z}"}
        for i, z in enumerate(subnets)
    ]
    network = make("aws", "net", "network", {"cidr": "10.0.0.0/16", "subnets": listed})
    link = [{"kind": "network", "to": "net"}]
    web = make("aws", "web", "vm", {"size": "t3.micro", "image": "ami-12345678"}, links=link)
    db = make(
        "aws",
        "db",
        "database",
        {"engine": "postgres", "version": "16", "size": "db.t3.micro", "storage_gb": 20},
        links=link,
    )
    defs = {d["key"]: d for d in (network, web, db)}
    got = [
        d["key"] for d in (web, db) if "links" in [p["field"] for p in codegen.validate(d, defs)]
    ]
    assert got == expected
    if len(subnets) == 2:  # a Local Zone is a zone of its own, not another "a"
        listed[1]["zone"] = "eu-west-1-bos-1a"
        assert codegen.validate(db, defs) == []


@pytest.mark.parametrize(
    "type_,core,field",
    [
        ("vm", {"size": "huge", "image": "ami-12345678"}, "core.size"),
        ("vm", {"size": "t3.micro", "image": "not-an-ami"}, "core.image"),
        ("database", {"engine": "postgres", "version": "abc", "size": "db.t3.micro",
                      "storage_gb": 20}, "core.version"),
        ("network", {"cidr": "10.0.0.0/16", "subnets": [{"name": "a", "cidr": "10.9.0.0/24"}]},
         "core.subnets.0.cidr"),
        ("network", {"cidr": "10.0.0.0/16", "subnets": [{"name": "a", "cidr": "10.0.0.0/24"},
                                                        {"name": "b", "cidr": "10.0.0.0/25"}]},
         "core.subnets.1.cidr"),
        ("network", {"cidr": "10.0.0.0/16",
                     "subnets": [{"name": "a", "cidr": "10.0.0.0/24", "zone": "zzz"}]},
         "core.subnets.0.zone"),
    ],
)  # fmt: skip
def test_a_value_the_cloud_would_refuse_is_a_problem_on_its_field(type_, core, field):
    made = make("aws", "x", type_, core)
    said = [p["field"] for p in codegen.validate(made) if p["field"] != "links"]
    assert said == [field]
    adopted = made | {"adopted_from": "r1"}  # the cloud already has what it has
    assert field not in [p["field"] for p in codegen.validate(adopted)]


def test_what_a_cloud_accepts_is_not_a_problem():
    net = {"cidr": "10.0.0.0/16", "subnets": [{"name": "a", "cidr": "192.168.0.0/24"}]}
    assert not codegen.validate(make("gcp", "n", "network", net))
    cluster = make("gcp", "k", "kubernetes", {"version": "latest"})
    assert "core.version" not in [p["field"] for p in codegen.validate(cluster)]


def digitalocean_environment():
    def one(key, type_, core, *links, **more):
        return make("oci", key, type_, core, *links, **more) | {
            "provider": "digitalocean",
            "region": "fra1",
            "extras": {},
        }

    rules = [
        {"direction": "in", "protocol": "tcp", "ports": "443", "peer": "0.0.0.0/0",
         "action": "allow"},
        {"direction": "in", "protocol": "tcp", "ports": "443", "peer": "::/0", "action": "allow"},
        {"direction": "in", "protocol": "tcp", "ports": "8000-8100", "peer": "net",
         "action": "allow"},
        {"direction": "out", "protocol": "icmp", "ports": "", "peer": "0.0.0.0/0",
         "action": "allow"},
    ]  # fmt: skip
    return {
        "service": "shop",
        "name": "staging",
        "definitions": [
            one("net", "network", {"cidr": "10.10.0.0/20"}),
            one("web-fw", "firewall", {"rules": rules}),
            one("web", "vm", {"size": "s-1vcpu-1gb", "image": "ubuntu-24-04-x64"},
                ("net", "network"), ("web-fw", "firewall")),
            one("data", "disk", {"size_gb": 100, "disk_type": "ext4"}, ("web", "attach")),
            one("db", "database",
                {"engine": "postgres", "version": "16", "size": "db-s-1vcpu-1gb",
                 "storage_gb": 10}, ("net", "network")),
            one("files", "bucket", {"public": False, "versioning": True}),
            one("zone", "dns_zone",
                {"domain": "shop.example.com",
                 "records": [{"name": "www", "type": "A", "values": ["203.0.113.7"], "ttl": 3600},
                             {"name": "@", "type": "MX", "values": ["10 mail.example.com."],
                              "ttl": 3600}]}),
            one("cert", "certificate", {"domains": ["shop.example.com"]}),
            one("front", "load_balancer",
                {"scheme": "http",
                 "listeners": [{"port": 443, "protocol": "https", "certificate_key": "cert"}]},
                ("net", "network"), ("web", "target")),
            one("kube", "kubernetes",
                {"version": "1.31.1-do.0",
                 "node_pools": [{"name": "main", "size": "s-2vcpu-4gb", "min": 2, "max": 2},
                                {"name": "burst", "size": "s-2vcpu-4gb", "min": 1, "max": 3}]},
                ("net", "network")),
        ],
    }  # fmt: skip


def test_digitalocean_types():
    environment = digitalocean_environment()
    for d in environment["definitions"]:
        assert codegen.validate(d) == [], d["key"]
    files = codegen.render(environment)
    check_golden("digitalocean", files)
    # a firewall's tags would pick droplets, and a database with no trusted sources answers anyone
    wall = files["main.tf"].split('resource "digitalocean_firewall"')[1].split("\nresource ")[0]
    assert "tags" not in wall and "digitalocean_database_firewall" in files["main.tf"]
    alone = next(d for d in environment["definitions"] if d["key"] == "db") | {"links": []}
    assert [p["field"] for p in codegen.validate(alone)] == ["links"]


def cloudflare_environment():
    def one(key, type_, core):
        return make("oci", key, type_, core) | {
            "provider": "cloudflare",
            "region": "global",
            "extras": {},
        }

    return {
        "service": "shop",
        "name": "staging",
        "definitions": [
            one("zone", "dns_zone",
                {"domain": "shop.example.com",
                 "records": [{"name": "www", "type": "A", "values": ["203.0.113.7"], "ttl": 3600},
                             {"name": "@", "type": "MX", "values": ["10 mail.example.com."],
                              "ttl": 3600}]}),
            one("cert", "certificate", {"domains": ["shop.example.com"]}),
        ],
    }  # fmt: skip


def test_cloudflare_types():
    environment = cloudflare_environment()
    for d in environment["definitions"]:
        assert codegen.validate(d) == [], d["key"]
    files = codegen.render(environment)
    check_golden("cloudflare", files)
    assert "cloudflare_dns_record" in files["main.tf"] and "api_token" not in files["main.tf"]


def test_a_missing_extra_is_named_in_plain_words():
    assert field_label("extras.resource_pool_id") == "Resource pool"
    assert field_label("extras.datastore_id") == "Datastore"


@pytest.mark.parametrize("cloud", ["aws", "azure", "cloudflare", "digitalocean", "gcp", "oci"])
def test_an_apex_and_a_wildcard_record_both_get_written(cloud):
    def written(*names):
        records = [{"name": n, "type": "A", "values": ["192.0.2.1"], "ttl": 300} for n in names]
        zone = {"key": "zone", "type": "dns_zone", "provider": cloud, "account_id": "acc12345-6789",
                "region": CLOUDS.get(cloud, ("fra1",))[0], "links": [], "extras": {},
                "core": {"domain": "example.com", "records": records}}  # fmt: skip
        got = codegen.render({"service": "shop", "name": "prod", "definitions": [zone]})
        return [line for line in got["main.tf"].splitlines() if "__" in line
                and line.startswith("resource ")]  # fmt: skip

    alone = written("*")
    assert len(written("@", "*")) == 2
    both = written("*", "@")
    assert len(both) == 2 and both[0] == alone[0]


# Which place each data disk takes on its machine, read back from the code. Sizes tell them apart.
_PLACE = {
    "proxmox": r'interface\s*=\s*"scsi([1-9]\d*)"\s*size\s*=\s*(\d+)',
    "vsphere": r'label\s*=\s*"disk([1-9]\d*)"\s*unit_number\s*=\s*\d+\s*size\s*=\s*(\d+)',
    "aws": r'device_name\s*=\s*"/dev/sd([f-p])"\s*volume_id\s*=\s*aws_ebs_volume\.(\w+)\.id',
    "azure": r"managed_disk_id\s*=\s*azurerm_managed_disk\.(\w+)\.id[^}]*?lun\s*=\s*(\d+)",
}
_SIZES = {"b": 11, "data": 22, "a": 33, "c": 44, "e": 55}


def _disk_env(cloud, names):
    if cloud in ("proxmox", "vsphere"):
        base = proxmox_environment() if cloud == "proxmox" else vsphere_environment()
    else:
        base = everything(cloud)
    others = [d for d in base["definitions"] if d["type"] != "disk"]
    machine = next(d for d in others if d["type"] == "vm")
    disk = next(d for d in base["definitions"] if d["type"] == "disk")
    disks = [
        disk | {"key": n, "links": [{"to": machine["key"], "kind": "attach"}],
                "core": disk["core"] | {"size_gb": _SIZES[n]}}
        for n in names
    ]  # fmt: skip
    return base | {"definitions": others + disks}


def _places(cloud, definitions):
    base = _disk_env(cloud, [])
    text = codegen.render(base | {"definitions": definitions})["main.tf"]
    found = re.findall(_PLACE[cloud], text)
    if cloud == "aws":
        return {name: letter for letter, name in found}
    if cloud == "azure":
        return {name: lun for name, lun in found}
    by_size = {str(size): name for name, size in _SIZES.items()}
    return {by_size[size]: place for place, size in found}


@pytest.mark.parametrize("cloud", ["proxmox", "vsphere", "aws", "azure"])
def test_no_disk_that_exists_changes_its_place(cloud):
    one_first = cloud in ("aws", "azure")  # before the fix these could attach only one
    was = _disk_env(cloud, ["data"] if one_first else ["b", "data"])["definitions"]
    today = _places(cloud, was)  # stored without a place: rendered as before
    stored = disk_places.place(was, was)
    assert _places(cloud, stored) == today

    added = _disk_env(cloud, ["a", "b", "data"])["definitions"]
    added = disk_places.place(added, stored)
    after_add = _places(cloud, added)
    assert len(set(after_add.values())) == 3, after_add
    assert {k: after_add[k] for k in today} == today

    removed = [d for d in added if d["key"] != "b"]
    removed = disk_places.place(removed, added)
    assert _places(cloud, removed) == {k: v for k, v in after_add.items() if k != "b"}


@pytest.mark.parametrize("cloud", ["proxmox", "vsphere"])
def test_the_first_change_after_the_fix_removes_a_disk(cloud):
    was = _disk_env(cloud, ["b", "data"])["definitions"]
    today = _places(cloud, was)
    now = disk_places.place([d for d in was if d["key"] != "b"], was)
    assert _places(cloud, now) == {"data": today["data"]}


def test_what_is_applied_decides_the_place_not_an_unapplied_draft():
    applied = _disk_env("proxmox", ["b", "data"])["definitions"]
    draft = _disk_env("proxmox", ["data"])["definitions"]  # saved before the fix, never applied
    again = _disk_env("proxmox", ["a", "data"])["definitions"]
    placed = disk_places.place(again, applied, draft)
    assert _places("proxmox", placed) == {"data": "2", "a": "3"}  # b still holds its place


def test_a_twelfth_aws_disk_is_refused():
    environment = _disk_env("aws", ["data"])
    environment["definitions"][-1]["extras"] = {"_slot": 12}
    main = codegen.render(environment)["main.tf"]
    assert "eleven data disks" in main and "var.fix_the_problems_of_data" in main


def test_a_disk_a_failed_apply_left_keeps_its_place():
    def disks(cloud, *names):
        return _disk_env(cloud, list(names))["definitions"]

    def at(definitions):
        return {key: slot for (_, key), slot in disk_places.slots(definitions).items()}

    one = disk_places.place(disks("proxmox", "data"), None)
    # an apply added c and failed: c's place is not given to another disk
    two = disk_places.place(disks("proxmox", "c", "data"), one)
    now = disk_places.place(disks("proxmox", "data", "e"), one, one, [(two, [])])
    assert at(now) == {"data": 1, "e": 3}
    # the first apply failed, the disks were deleted and brought back
    two = disk_places.place(disks("proxmox", "data"), None)
    two = disk_places.place(disks("proxmox", "b", "data"), None, two)
    assert at(disk_places.place(disks("proxmox", "b", "data"), [], [], [(two, [])])) == at(two)
    # before the update: the failed apply numbered by name, if it got as far as the machine
    applied, failed = disks("proxmox", "data"), disks("proxmox", "b", "data")
    machine = next(m for m, _ in disk_places.slots(failed))
    for done, expected in (([machine], {"b": 1, "data": 2}), ([], {"b": 2, "data": 1})):
        assert at(disk_places.place(failed, applied, failed, [(failed, done)])) == expected
    # AWS: the attached disk keeps the first place, saved or not
    both = disk_places.place(disks("aws", "a", "data"), None)
    assert at(disk_places.place(both, [], both, attached={"data": 1})) == {"a": 2, "data": 1}
