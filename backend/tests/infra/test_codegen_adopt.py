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
}


def row(provider, type_, name="old-thing", **more):
    return {
        "id": "r1",
        "account_id": "acc12345-6789",
        "provider": provider,
        "native_id": NATIVE[provider].format(id=name),
        "name": name,
        "type": type_,
        "scope": {"aws": "123456789012", "azure": "sub-1", "gcp": "proj-1"}.get(
            provider, "ocid1.compartment.oc1..aaa"
        ),
        "region": {"aws": "eu-central-1", "azure": "westeurope", "gcp": "europe-west3-b"}.get(
            provider, "eu-frankfurt-1"
        ),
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
        {"key": "web", "field": "size", "definition": "t3.small", "live": "t3.large"}
    ]
    changed = aws_vm()
    changed["extras"]["tags"] = {"owner": "dev"}
    assert [d["field"] for d in codegen.drift(definition, changed)] == ["extras.tags"]


def test_drift_ignores_what_is_not_a_change():
    wanted = {"key": "db", "core": {"version": "16", "public": False}, "extras": {}}
    now = {"core": {"version": "16.4"}, "extras": {}}
    assert codegen.drift(wanted, now) == []
