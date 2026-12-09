"""The code writer against recorded provider output: hashicorp/aws 6.73.0 read the fake estate
(`tests/infra/codify/`): `generated.tf` is what `plan -generate-config-out` wrote, `differs.json`
what the first plan of the least code changed, `written.tf` the code whose plan then had 18
imports and 0 changes (`plan.json`)."""

import json
import re
from pathlib import Path

from omnikrux.infra.codegen import imported as m
from omnikrux.infra.codify import gate
from omnikrux.infra.codify_routes import question_out
from omnikrux.infra.models import Question, Resource
from tests.infra.estate import SECRET

HERE = Path(__file__).parent / "codify"
GENERATED = m.parse((HERE / "generated.tf").read_text())
SCHEMA = m.schema_of(
    json.loads((HERE / "schema.json").read_text()), {a.split(".")[0] for a in GENERATED}
)


def written(put: dict[str, list[str]]) -> tuple[str, list[str]]:
    """What the pipeline writes for the recording: least code, fix rules, put back, secrets."""
    blocks, variables = [], []
    for address, items in GENERATED.items():
        tf, name = address.split(".")
        piece = m.Piece("r", "", tf, name, "", "us-east-1", generated=items)
        piece.items = m.least(tf, items, SCHEMA[tf], "us-east-1")
        m.fix(piece)
        piece.put_back(set(put.get(address, [])), SCHEMA[tf])
        for found in m.secrets(piece.items):
            variable = f"{name}__{re.sub(r'[^a-z0-9]+', '_', found.label.lower())}"
            m.to_variable(found, variable)
            variables.append(variable)
        blocks.append(piece.text())
    return "\n".join(blocks), variables


def test_the_recording_parses_whole():
    assert len(GENERATED) == 18
    db = {item.name: item for item in GENERATED["aws_db_instance.db_acme_orders"]}
    assert db["identifier"].value == '"acme-orders"'
    assert db["password"].empty()  # `null # sensitive`: the cloud never gives it back


def test_least_code_then_put_back_is_the_code_that_planned_clean():
    put = json.loads((HERE / "differs.json").read_text())
    text, variables = written(put)

    def aligned(code: str) -> str:  # `tofu fmt` lines up the `=` signs; the run formats it
        return re.sub(r" +=", " =", code)

    assert aligned(text) == aligned((HERE / "written.tf").read_text())
    assert SECRET not in text
    assert variables == [
        "f_acme_payments_webhook__environment_variables_db_password",
        "f_acme_payments_webhook__environment_variables_db_url",
    ]
    shown = json.loads((HERE / "plan.json").read_text())
    assert gate(shown) is None
    assert sum(1 for r in shown["resource_changes"] if r["change"]["importing"]) == 18


def test_least_code_leaves_out_defaults_and_conflicting_pairs():
    text, _ = written({})
    instance = text[text.index('resource "aws_instance"') :].split("\n}\n")[0]
    assert "security_groups" not in instance.replace("vpc_security_group_ids", "")
    assert "= null" not in text.replace("publish  = null", "")
    assert 'region = "us-east-1"' not in text  # the provider's region is not repeated


def test_a_secret_and_every_line_holding_its_value_are_found():
    items = GENERATED["aws_lambda_function.f_acme_payments_webhook"]
    found = m.secrets(m.least("aws_lambda_function", items, SCHEMA["aws_lambda_function"], "x")
                      + [m.full("aws_lambda_function", i, {}) for i in items
                         if i.name == "environment"])  # fmt: skip
    assert [f.label for f in found] == [
        "environment.variables.DB_PASSWORD",
        "environment.variables.DB_URL",
    ]
    assert found[0].path == 'environment[0].variables["DB_PASSWORD"]'
    assert all(f.line is not None for f in found)


def test_an_unmovable_secret_has_no_line():
    item = m.Item("user_data", ["  user_data = <<-EOT", '    password = "hunter2hunter2"', "  EOT"])
    found = m.secrets([m.Item("password", ['  password = "hunter2hunter2"']), item])
    assert [(f.label, f.line is None) for f in found] == [("password", False), ("user_data", True)]


def test_differs_names_top_level_arguments_and_skips_unknowns():
    change = {"before": {"a": 1, "b": {"x": 1}, "c": None},
              "after": {"a": 1, "b": {"x": 2}, "c": None, "d": "x"},
              "after_unknown": {"d": True}}  # fmt: skip
    assert m.differs(change) == {"b"}


def test_references_and_lookups_replace_raw_ids():
    refs = m.referable("aws_vpc", "aws_vpc.main", "vpc-6a8195675ea0737c2", "arn:aws:ec2:::vpc/x")
    items = m.references(GENERATED["aws_subnet.subnet_82de"], refs)
    assert "  vpc_id                                         = aws_vpc.main.id" in [
        line for item in items for line in item.lines
    ]
    text, found = m.lookup("aws_iam_role", "acme_app", "acme-app",
                           "arn:aws:iam::123456789012:role/acme-app")  # fmt: skip
    assert 'data "aws_iam_role" "acme_app"' in text and 'name = "acme-app"' in text
    assert found == {"arn:aws:iam::123456789012:role/acme-app": "data.aws_iam_role.acme_app.arn"}


def test_names_files_and_import_ids():
    used: set[str] = set()
    assert [m.name_of(n, used) for n in ("Web__1", "web 1", "9lives")] == [
        "web_1",
        "web_1_2",
        "r_9lives",
    ]
    assert m.file_of("ec2:vpc") == "networking.tf"
    assert m.import_id("ec2:vpc", "arn:aws:ec2:us-east-1:1:vpc/vpc-1") == "vpc-1"
    piece = m.Piece("r", "ec2:vpc", "aws_vpc", "main", "vpc-1", "eu-west-1")
    assert 'id = "vpc-1@eu-west-1"' in m.import_block(piece, "us-east-1")


def test_the_gate_refuses_any_real_change():
    def plan(actions, after=None, before=None, type_="aws_db_instance"):
        return {"resource_changes": [{"address": f"{type_}.x", "type": type_, "mode": "managed",
                "change": {"actions": actions, "before": before or {}, "after": after or {},
                           "importing": {"id": "x"}}}]}  # fmt: skip

    assert gate(plan(["no-op"])) is None
    assert gate(plan(["update"], {"apply_immediately": False})) is None  # state only
    assert "update" in gate(plan(["update"], {"engine_version": "17"}))
    assert "create" in gate(plan(["create"]))
    assert "replace" in gate(plan(["delete", "create"]))


def test_least_code_keeps_what_a_load_balancer_and_a_certificate_need():
    items = [m.Item("subnets", ['  subnets = ["subnet-1"]']),
             m.Item("domain_name", ['  domain_name = "shop.example.com"'])]  # fmt: skip
    for tf, name in (("aws_lb", "subnets"), ("aws_acm_certificate", "domain_name")):
        assert name in [i.name for i in m.least(tf, items, {}, "us-east-1")]


def test_a_node_group_question_names_its_cluster_and_region():
    row = Resource(type="eks:nodegroup", name="system", region="eu-west-1",
                   native_id="arn:aws:eks:eu-west-1:1:nodegroup/platform/system/ab12")  # fmt: skip
    q = Question(choices=[], created_at=None)
    out = question_out(q, row, {}, [])
    assert (out["cluster"], out["region"]) == ("platform", "eu-west-1")
