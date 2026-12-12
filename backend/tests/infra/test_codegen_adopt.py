"""Adopt (a live resource back into a definition, with its import block) and drift."""

import pytest

from omnikrux.infra import codegen
from omnikrux.infra.codegen import live
from tests.infra.test_codegen import check_golden

NATIVE = {
    "aws": "arn:aws:ec2:eu-central-1:123456789012:thing/{id}",
    "azure": "/subscriptions/sub-1/resourcegroups/app/providers/p/t/{id}",
    "gcp": "//compute.googleapis.com/projects/proj-1/zones/europe-west3-b/things/{id}",
    "oci": "ocid1.thing.oc1..{id}",
    "hetzner": "things/42",
    "digitalocean": "things/42",
    "cloudflare": "zones/42",
    "proxmox": "qemu/42",
    "vsphere": "vm/{id}",
}


def row(provider, type_, name="old-thing", **more):
    return {
        "id": "r1",
        "account_id": "acc12345-6789",
        "provider": provider,
        "native_id": NATIVE[provider].format(id=name),
        "name": name,
        "type": type_,
        "scope": {
            "aws": "123456789012",
            "azure": "sub-1",
            "gcp": "proj-1",
            "hetzner": "Shop",
            "digitalocean": "Shop",
            "proxmox": "pve.lan:8006",
            "vsphere": "vc.lan",
        }.get(provider, "ocid1.compartment.oc1..aaa"),
        "region": {
            "aws": "eu-central-1",
            "azure": "westeurope",
            "gcp": "europe-west3-b",
            "hetzner": "fsn1",
            "digitalocean": "fra1",
            "proxmox": "pve1",
            "vsphere": "Lab",
        }.get(provider, "eu-frankfurt-1"),
        "tags": {"owner": "ops", "aws:createdBy": "x"},
        "facts": {},
    } | more


def detail(*rules, **fields):
    return {
        "fields": [[k, v] for k, v in fields.items()],
        "sections": [{"title": "Firewall rules", "rows": list(rules)}] if rules else [],
    }


@pytest.mark.parametrize(
    ("provider", "native_type"),
    [(p, t) for p, types in live.TYPES.items() for t in types],
)
def test_every_mapped_type_adopts_and_renders(provider, native_type):
    zone = live.TYPES[provider][native_type] in ("dns_zone", "certificate")
    name = "example.com" if zone else "old-thing"
    definition = codegen.from_live(row(provider, native_type, name), None)
    assert definition["type"] == live.TYPES[provider][native_type]
    assert definition["adopted_from"] == "r1"
    # all that may be wrong is what could not be read, and it says so
    problems = codegen.validate(definition)
    if provider in ("proxmox", "vsphere"):  # Build creates there; taking over goes through Split
        assert [p["field"] for p in problems] == ["type"]
        return
    assert all(p["field"].startswith("extras.") for p in problems), problems
    for problem in problems:
        definition["extras"][problem["field"].removeprefix("extras.")] = "filled"
    files = codegen.render({"service": "s", "name": "e", "definitions": [definition]})
    assert "fix_the_problems" not in files["main.tf"]
    assert "imports.tf" in files
    assert "var." not in files["main.tf"].replace("var.scope_", "")  # no new password
    assert "managed-by" not in files["main.tf"]


def test_every_cloud_covers_the_ten_types():
    for provider, types in live.TYPES.items():
        # L1 lists App Service certificates, not the Key Vault ones OmniKrux creates
        missing = {"certificate"} if provider == "azure" else set()
        if provider == "cloudflare":  # it has only DNS and certificates
            missing = set(codegen.check.CORE) - {"dns_zone", "certificate"}
        if provider == "hetzner":  # it has no database, bucket, DNS or Kubernetes service
            missing = {"database", "bucket", "dns_zone", "kubernetes"}
        if provider == "proxmox":  # a disk is part of its guest
            missing = set(codegen.check.CORE) - {"vm", "network", "firewall"}
        if provider == "vsphere":  # a disk is part of its VM; vCenter has no firewall
            missing = set(codegen.check.CORE) - {"vm", "network"}
        assert set(types.values()) == set(codegen.check.CORE) - missing


@pytest.mark.parametrize(
    ("provider", "native_type"),
    [
        ("aws", "ec2:subnet"),
        ("azure", "microsoft.sql/servers"),
        ("azure", "microsoft.web/certificates"),
        ("oci", "AutonomousDatabase"),
    ],
)
def test_what_has_no_neutral_type_is_refused(provider, native_type):
    with pytest.raises(codegen.Unsupported):
        codegen.from_live(row(provider, native_type), None)


def test_another_database_engine_is_refused():
    with pytest.raises(codegen.Unsupported):
        codegen.from_live(row("aws", "rds:db"), detail(Engine="oracle-se2"))


def aws_vm(size="t3.small"):
    return codegen.from_live(
        row("aws", "ec2:instance", "web"),
        detail(**{"Instance type": size, "Image": "ami-1", "Public IP": "192.0.2.1",
                  "Subnet": "subnet-1"}),
    )  # fmt: skip


def test_adopted_vm():
    definition = aws_vm()
    assert definition["core"] == {"size": "t3.small", "image": "ami-1", "public_ip": True}
    assert definition["extras"]["tags"] == {"owner": "ops"}
    check_golden(
        "adopt-aws",
        codegen.render({"service": "shop", "name": "prod", "definitions": [definition]}),
    )


def test_adopted_oci_bucket_is_imported_by_name():
    definition = codegen.from_live(
        row("oci", "Bucket", "logs"), detail(Access="NoPublicAccess", Versioning="Enabled")
    )
    assert definition["core"] == {"public": False, "versioning": True}
    files = codegen.render({"service": "s", "name": "e", "definitions": [definition]})
    assert '.namespace}/b/logs"' in files["imports.tf"]


def test_firewall_rules_are_read_whole_or_not_at_all():
    group = {"Name": "web", "Description": "web", "VPC": "vpc-1"}
    read = codegen.from_live(
        row("aws", "ec2:security-group"),
        detail(
            ["In", "Allow tcp 80, 443 from anywhere"], ["Out", "Allow all to anywhere"], **group
        ),
    )
    assert [(r["direction"], r["protocol"], r["ports"]) for r in read["core"]["rules"]] == [
        ("in", "tcp", "80"),
        ("in", "tcp", "443"),
        ("out", "all", ""),
    ]
    partial = codegen.from_live(
        row("aws", "ec2:security-group"),
        detail(["In", "Allow tcp 80 from anywhere"], ["In", "Allow gre from anywhere"], **group),
    )
    assert "rules" not in partial["core"]


def test_drift_lists_the_exact_fields():
    definition = aws_vm()
    assert codegen.drift(definition, aws_vm()) == []
    assert codegen.drift(definition, aws_vm("t3.large")) == [
        {"key": "web", "field": "core.size", "definition": "t3.small", "live": "t3.large"}
    ]
    changed = aws_vm()
    changed["extras"]["tags"] = {"owner": "dev"}
    assert [d["field"] for d in codegen.drift(definition, changed)] == ["extras.tags"]


def test_drift_ignores_what_is_not_a_change():
    wanted = {"key": "db", "core": {"version": "16", "public": False}, "extras": {}}
    now = {"core": {"version": "16.4"}, "extras": {}}
    assert codegen.drift(wanted, now) == []
    disk = {"key": "data", "core": {"size_gb": 20, "disk_type": ""}, "extras": {}}
    assert codegen.drift(disk, {"core": {"size_gb": 20, "disk_type": "gp3"}}) == []
    assert codegen.drift(disk | {"core": {"disk_type": "gp3"}}, {"core": {"disk_type": None}}) == []


def test_only_what_is_not_in_state_yet_is_imported():
    environment = {"service": "s", "name": "e", "definitions": [aws_vm()]}
    assert "imports.tf" not in codegen.render(environment | {"imports": {}})
    files = codegen.render(environment | {"imports": {"web": "arn:aws:ec2:r:1:instance/i-9"}})
    assert 'id       = "i-9"' in files["imports.tf"]


def test_an_adopted_key_starts_with_a_letter():
    definition = codegen.from_live(row("aws", "s3:bucket", "2024-logs"), None)
    assert definition["key"] == "r-2024-logs"
    assert issubclass(codegen.Unsupported, ValueError)


def render_one(definition):
    return codegen.render({"service": "s", "name": "e", "definitions": [definition]})["main.tf"]


@pytest.mark.parametrize(
    ("provider", "native_type", "kept"),
    [
        ("aws", "rds:db", "[storage_encrypted, deletion_protection, tags]"),
        ("gcp", "compute.googleapis.com/Instance", "[tags]"),
        ("aws", "ec2:vpc", "[tags]"),
    ],
)
def test_what_was_not_read_is_left_as_it_is(provider, native_type, kept):
    definition = codegen.from_live(row(provider, native_type, tags={}), None)
    definition["extras"] |= (
        {"boot_disk": [{}], "network_interface": [{}]} if provider == "gcp" else {}
    )
    assert f"ignore_changes = {kept}" in render_one(definition)


def test_adopting_does_not_guess_or_weaken():
    balancer = codegen.from_live(row("aws", "elasticloadbalancing:loadbalancer"), None)
    assert "load_balancer_type" not in render_one(balancer)
    database = codegen.from_live(row("oci", "MysqlDbSystem"), None)
    database["extras"] |= {"availability_domain": "AD-1", "subnet_id": "ocid1.subnet.x"}
    assert "deletion_policy" not in render_one(database)
    bucket = codegen.from_live(row("aws", "s3:bucket", facts={"public": True}), None)
    assert "public_access_block" not in render_one(bucket)
    bucket["core"]["public"] = False
    assert "block_public_policy" in render_one(bucket)


def test_azure_rules_are_watched_but_not_taken_over():
    now = codegen.from_live(
        row("azure", "microsoft.network/networksecuritygroups"),
        detail(["In", "Allow tcp 22 from anywhere"]),
    )
    assert "rules" not in now["core"]
    wanted = {"key": "fw", "core": {"rules": []}, "extras": {}}
    assert [d["field"] for d in codegen.drift(wanted, now)] == ["core.rules"]


def test_drift_sees_a_new_open_rule_next_to_a_named_one():
    named = {"direction": "in", "protocol": "tcp", "ports": "443", "peer": "app", "action": "allow"}
    wanted = {"key": "fw", "core": {"rules": [named]}, "extras": {}}
    group = {
        "direction": "in",
        "protocol": "tcp",
        "ports": "443",
        "peer": "sg-1",
        "action": "allow",
    }
    assert codegen.drift(wanted, {"core": {"rules": [group]}}) == []
    opened = group | {"ports": "22", "peer": "0.0.0.0/0"}
    assert codegen.drift(wanted, {"core": {"rules": [group, opened]}})


def test_one_resource_and_one_account_per_environment():
    twice = [aws_vm(), aws_vm() | {"key": "again"}]
    files = codegen.render({"service": "s", "name": "e", "definitions": twice})
    assert "var.fix_the_problems_of_again" in files["main.tf"]
    assert files["imports.tf"].count("import {") == 1
    other = codegen.from_live(row("aws", "s3:bucket", account_id="other-account"), None)
    files = codegen.render({"service": "s", "name": "e", "definitions": [aws_vm(), other]})
    assert "one account per cloud" in files["main.tf"]


@pytest.mark.parametrize(
    ("provider", "native_type", "ignored"),
    [
        ("azure", "microsoft.compute/disks", "create_option, source_resource_id, source_uri, zone"),
        ("azure", "microsoft.compute/virtualmachines", "source_image_reference, source_image_id"),
        ("azure", "microsoft.storage/storageaccounts", "is_hns_enabled, nfsv3_enabled"),
        ("gcp", "compute.googleapis.com/Disk", "image, snapshot, description"),
    ],
)
def test_what_would_replace_an_adopted_resource_is_ignored(provider, native_type, ignored):
    definition = codegen.from_live(row(provider, native_type, tags={}), None)
    for problem in codegen.validate(definition):
        definition["extras"][problem["field"].removeprefix("extras.")] = "filled"
    assert ignored in render_one(definition)


def test_a_global_google_forwarding_rule():
    definition = codegen.from_live(
        row("gcp", "compute.googleapis.com/ForwardingRule", region="global"), None
    )
    main = render_one(definition)
    assert "google_compute_global_forwarding_rule" in main and "region" not in main
