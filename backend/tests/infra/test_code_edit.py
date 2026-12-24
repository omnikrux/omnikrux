"""Code and Interactive modes: an edit of written code, a field change, a drift Accept and a grade
fix, each as a plan that changes the stored code only once applied. OpenTofu is faked: `fmt`
gives the files back and a plan shows a fixed change, so no binary or cloud is needed."""

import asyncio
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from sqlalchemy import select

from omnikrux.infra import code_edit, grade, places, rules
from omnikrux.infra.code_edit import DROP, accepted, blocks, find, fmt_error, literal, with_fields
from omnikrux.infra.engine import tofu
from omnikrux.infra.environments import version_of
from omnikrux.infra.models import Drift, Environment, Plan, Secret, SplitMember, SplitState
from tests.infra.conftest import NOW
from tests.infra.grade_estate import GBUCKET, aws, gcp, oci
from tests.infra.test_places import REFUSED_EVERYWHERE, WRITTEN

AWS = {"id": "aws1", "provider": "aws", "name": "Acme", "scope": "111122223333"}
MAIN = """# the shop's buckets
resource "aws_s3_bucket" "logs" {
  bucket = "acme-public" # named in the console
  tags = {
    owner = "ops" # who pays
  }
  force_destroy = var.wipe

  versioning {
    enabled = true
  }
}

resource "aws_db_instance" "db" {
  identifier = "shop"
  password   = var.db_password
  policy     = <<-EOT
    { "a": "}" }
  EOT
}
"""
VARS = 'variable "db_password" {\n  type      = string\n  sensitive = true\n}\n'
CHANGE = {"resource_changes": [{"address": "aws_s3_bucket.logs", "type": "aws_s3_bucket",
                                "change": {"actions": ["update"], "before": {"bucket": "a"},
                                           "after": {"bucket": "b"}}}]}  # fmt: skip


# ---------------------------------------------------------------- reading and writing HCL


def test_blocks_read_top_level_fields_and_skip_a_brace_inside_a_heredoc():
    found = blocks("main.tf", MAIN)
    assert [b.address for b in found] == ["aws_s3_bucket.logs", "aws_db_instance.db"]
    logs, db = found
    assert [(i.name, i.value is None) for i in logs.items] == [
        ("bucket", False), ("tags", False), ("force_destroy", False), ("versioning", True)
    ]  # fmt: skip
    assert literal(logs.items[1].value) == {"owner": "ops"}
    assert [i.name for i in db.items] == ["identifier", "password", "policy"]


def test_literals_are_values_and_expressions_are_refused():
    assert literal('"a\\"b"') == 'a"b'
    assert literal('[1, 2.5, true, null, "x"]') == [1, 2.5, True, None, "x"]
    assert literal('{ "k" = "v", other: 3 }') == {"k": "v", "other": 3}
    assert literal('"$${keep}"') == "${keep}"
    for expression in ("var.x", '"${var.x}"', "merge({}, {})", '"a" "b"'):
        with pytest.raises(ValueError):
            literal(expression)


def test_an_edit_changes_only_its_lines_and_keeps_every_comment():
    code = {"main.tf": MAIN}
    changed = with_fields(code, "aws_s3_bucket.logs", {"bucket": "acme-logs", "acl": "private"})
    assert changed["main.tf"] == MAIN.replace(
        '  bucket = "acme-public" # named in the console\n', '  bucket = "acme-logs"\n'
    ).replace("  force_destroy = var.wipe\n", '  force_destroy = var.wipe\n  acl = "private"\n')
    dropped = with_fields(code, "aws_db_instance.db", {"identifier": DROP})
    assert '  identifier = "shop"\n' not in dropped["main.tf"] and "EOT" in dropped["main.tf"]
    tagged = with_fields(code, "aws_s3_bucket.logs", {"tags": {"service": "shop"}}, merge=True)
    assert '    owner = "ops" # who pays\n    "service" = "shop"\n  }\n' in tagged["main.tf"]
    one_line = {
        "main.tf": MAIN.replace('{\n    owner = "ops" # who pays\n  }', '{ owner = "ops" }')
    }
    tagged = with_fields(one_line, "aws_s3_bucket.logs", {"tags": {"service": "shop"}}, merge=True)
    assert '  tags = { "owner" = "ops", "service" = "shop" }\n' in tagged["main.tf"]
    for address, changes in (("aws_s3_bucket.logs", {"force_destroy": True}),
                             ("aws_s3_bucket.logs", {"versioning": {}}),
                             ("aws_db_instance.db", {"password": "x"})):  # fmt: skip
        with pytest.raises(ValueError):  # an expression or a nested block stays Code mode's
            with_fields(code, address, changes)
    with pytest.raises(ValueError):
        with_fields(code, "aws_s3_bucket.nope", {"bucket": "x"})


def test_a_heredoc_inside_a_call_is_one_argument_and_risky_code_is_counted():
    text = ('resource "aws_instance" "web" {\n  user_data = base64encode(<<-EOT\n    echo }\n'
            '  EOT\n  )\n  ami = "ami-1"\n}\n')  # fmt: skip
    assert [i.name for i in blocks("main.tf", text)[0].items] == ["user_data", "ami"]
    had = {"main.tf": 'provider "aws" {\n  region = "eu-west-1"\n}\n' + text}
    assert not code_edit.risky(had) - code_edit.risky(had)
    added = {"main.tf": had["main.tf"].replace('"ami-1"', 'file("/proc/1/environ")')}
    assert code_edit.risky(added) - code_edit.risky(had)
    other = {"main.tf": added["main.tf"].replace("/proc/1/environ", "/etc/passwd")}
    assert code_edit.risky(other) - code_edit.risky(added)  # another path is another read
    assert grade._fixer("public-storage", 'aws_s3_bucket.logs["a"]') is None


def test_code_that_already_holds_an_escape_or_a_provider_function_may_keep_it():
    had = {"main.tf": 'data "\\u0061ws_ami" "x" {\n  a = provider::aws::x("1")\n}\n'}
    kept = {"main.tf": had["main.tf"] + 'locals {\n  b = "2"\n}\n'}
    assert not code_edit.risky(kept) - code_edit.risky(had)
    other = {"main.tf": had["main.tf"].replace("u0061ws_ami", "u0065xternal")}
    assert code_edit.risky(other) - code_edit.risky(had)


@pytest.mark.parametrize("head", ["ovf_deploy /**/ {", 'dynamic "ovf_deploy" /**/ {'])
def test_a_comment_does_not_hide_an_ovf_deploy(head):
    hidden = 'locals {\n  a = "x${ /* " */ 1 }y"\n}\n' + head + "\n}\n"
    assert code_edit.risky({"main.tf": hidden})


def test_accept_writes_the_cloud_value_into_a_map_a_list_or_an_argument():
    code = {"main.tf": MAIN}
    owner = accepted(code, "logs", "aws_s3_bucket", "tags.owner", "dev")
    assert literal(find(owner, "aws_s3_bucket.logs").items[1].value) == {"owner": "dev"}
    gone = accepted(code, "logs", "aws_s3_bucket", "bucket", None)
    assert "acme-public" not in gone["main.tf"]
    for field in ("versioning[0].enabled", "force_destroy", "tags[0]"):
        with pytest.raises(ValueError):
            accepted(code, "logs", "aws_s3_bucket", field, True)


def test_fmt_errors_name_the_file_and_line():
    lines = ["", "Error: Argument or block definition required", "",
             '  on main.tf line 4:', "   4: }}"]  # fmt: skip
    assert fmt_error(lines) == ("main.tf", 4, "Argument or block definition required")
    assert fmt_error(["something broke"]) == (None, None, "OpenTofu can't read this code.")


# ---------------------------------------------------------------- through the API


class FakeRun:
    def __init__(self, shown):
        self.shown, self.env, self.lock_file, self.on_state, self.folder = (
            shown,
            {},
            None,
            None,
            ".",
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    async def init(self):
        pass

    async def plan(self):
        return self.shown, b"planfile"

    async def apply(self, planfile):
        pass


@pytest.fixture
async def written(infra, monkeypatch):
    """An AWS environment whose code Write the code wrote, the bucket a member of its state."""
    infra.hub.accounts = [AWS]
    bucket = aws("acme-public", "s3:bucket", facts={"public": True})
    infra.readers["aws"].resources = [bucket]
    await infra.synced("aws1")
    runs = infra.app.state.runs

    async def no_env(run, plan, environment, write=False):
        pass

    async def same(runs, files):
        return dict(files)

    monkeypatch.setattr(runs, "_run", lambda plan, environment: FakeRun(CHANGE))
    monkeypatch.setattr(runs, "_env", no_env)
    monkeypatch.setattr(code_edit, "formatted", same)
    async with infra.app.state.sessionmaker() as session:
        session.add(Environment(id="env1", service="shop", name="dev", account_ids=["aws1"],
                                definitions=[], code={"main.tf": MAIN, "variables.tf": VARS},
                                created_at=NOW))  # fmt: skip
        session.add(SplitState(id="st1", account_id="aws1", name="shop dev", kind="service",
                               service="shop", environment="dev", reasons=[],
                               environment_id="env1", created_at=NOW))  # fmt: skip
        session.add(SplitMember(resource_id=rules.resource_id("aws1", bucket.native_id),
                                account_id="aws1", state_id="st1", type=bucket.type, why="tags",
                                address="aws_s3_bucket.logs"))  # fmt: skip
        await session.commit()
    infra.resource_id = rules.resource_id("aws1", bucket.native_id)
    return infra


async def ended(infra, plan_id: str) -> dict:
    for _ in range(500):
        plan = (await infra.client.get(f"/api/infra/plans/{plan_id}")).json()
        if plan["status"] in ("ready", "applied", "failed", "cancelled"):
            return plan
        await asyncio.sleep(0.01)
    raise AssertionError("the plan never ended")


async def code_of(infra) -> dict:
    async with infra.app.state.sessionmaker() as session:
        return (await session.get(Environment, "env1")).code


async def test_a_code_edit_plans_then_applies_into_the_code_with_a_history_line(written):
    client = written.client
    got = (await client.get("/api/infra/environments/env1/code")).json()
    assert got["editable"] and got["why_not"] is None and got["updated_at"] is None
    assert [f["name"] for f in got["files"]] == ["main.tf", "variables.tf"]
    edited = MAIN.replace('"acme-public"', '"acme-logs"')
    answer = await client.post("/api/infra/environments/env1/code/plan", json={
        "files": [{"name": "main.tf", "text": edited}, {"name": "variables.tf", "text": VARS}],
        "version": got["version"]})  # fmt: skip
    assert answer.status_code == 201, answer.text
    plan = await ended(written, answer.json()["id"])
    assert plan["status"] == "ready" and plan["code"]["main.tf"] == edited
    assert plan["edit"] is True
    assert [c["key"] for c in plan["changes"]] == ["logs"]
    assert (await code_of(written))["main.tf"] == MAIN  # nothing changes before the apply
    assert any(a["action"] == "infra_plan" and a["details"].get("edit") == "Code edited: main.tf"
               for a in written.hub.audit)  # fmt: skip

    applied = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert applied.status_code == 200, applied.text
    assert (await ended(written, plan["id"]))["status"] == "applied"
    assert (await code_of(written))["main.tf"] == edited
    history = (await client.get("/api/infra/environments/env1/history")).json()["items"]
    assert (history[0]["kind"], history[0]["message"]) == ("apply", "Code edited: main.tf")
    after = (await client.get("/api/infra/environments/env1/code")).json()
    assert after["version"] != got["version"] and after["updated_at"] == NOW.isoformat()


async def test_an_edit_that_changes_no_resource_is_still_saved_by_applying_it(written):
    client = written.client
    got = (await client.get("/api/infra/environments/env1/code")).json()
    edited = "# our buckets\n" + MAIN
    answer = await client.post("/api/infra/environments/env1/code/plan", json={
        "files": [{"name": "main.tf", "text": edited}, {"name": "variables.tf", "text": VARS}],
        "version": got["version"]})  # fmt: skip
    plan = await ended(written, answer.json()["id"])
    assert plan["edit"] is True
    applied = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert applied.status_code == 200, applied.text
    assert (await ended(written, plan["id"]))["status"] == "applied"
    assert (await code_of(written))["main.tf"] == edited


async def test_a_code_edit_is_refused_when_stale_unchanged_unnamed_or_holding_a_secret(
    written, monkeypatch
):
    url = "/api/infra/environments/env1/code/plan"
    version = version_of(await code_of(written))

    async def plan(text, name="main.tf", at=version):
        return await written.client.post(url, json={
            "files": [{"name": name, "text": text}, {"name": "variables.tf", "text": VARS}],
            "version": at})  # fmt: skip

    stale = await plan(MAIN, at="old")
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "changed"
    same = await plan(MAIN)
    assert same.status_code == 422 and same.json()["detail"]["code"] == "no_change"
    bad = await plan(MAIN, name="../x.tf")
    assert bad.status_code == 422 and bad.json()["detail"]["code"] == "invalid_code"
    secret = await plan(MAIN.replace("var.db_password", '"hunter22"'))
    assert secret.status_code == 422 and secret.json()["detail"]["code"] == "secret_in_code"
    async with written.app.state.sessionmaker() as session:
        session.add(Secret(id="s1", environment_id="env1", variable="db_password",
                           value=written.app.state.box.encrypt(b"s3cret-value"), created_at=NOW))  # fmt: skip
        await session.commit()
    stored = await plan(MAIN.replace('identifier = "shop"', 'identifier = "s3cret-value"'))
    assert stored.json()["detail"]["code"] == "secret_in_code"
    for risky in (('resource "null_resource" "x" {\n  provisioner "local-exec" {\n'
                   '    command = "id"\n  }\n}\n'), 'data "external" "x" {\n}\n',
                  'module "m" {\n  source = "git::https://example.com/m"\n}\n',
                  'resource "proxmox_virtual_environment_file" "x" {\n}\n',
                  "resource proxmox_virtual_environment_file x {\n}\n",
                  "data external x {\n}\n"):  # fmt: skip
        refused = await plan(MAIN + risky)
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == "not_allowed"
    read = await plan(MAIN.replace('identifier = "shop"', 'identifier = file("/etc/passwd")'))
    assert read.json()["detail"]["code"] == "not_allowed"
    assert not any(a["action"] == "infra_plan" for a in written.hub.audit)

    async def bad_fmt(runs, files):
        raise code_edit.invalid("main.tf", 3, "Unclosed brace")

    monkeypatch.setattr(code_edit, "formatted", bad_fmt)
    broken = await plan(MAIN + "}")
    assert broken.status_code == 422 and broken.json()["detail"] == {
        "code": "invalid_code", "message": "Unclosed brace", "file": "main.tf", "line": 3}  # fmt: skip


async def test_a_design_shows_its_code_read_only(written):
    async with written.app.state.sessionmaker() as session:
        (await session.get(Environment, "env1")).code = None
        await session.commit()
    got = (await written.client.get("/api/infra/environments/env1/code")).json()
    assert not got["editable"] and got["why_not"] == code_edit.DESIGN
    answer = await written.client.post("/api/infra/environments/env1/code/plan", json={
        "files": [{"name": "main.tf", "text": "#"}], "version": got["version"]})  # fmt: skip
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "not_editable"


async def test_a_written_resource_names_its_environment_before_any_apply(written):
    got = (await written.client.get(f"/api/infra/resources/{written.resource_id}")).json()
    assert got["resource"]["ownership"]["environment_id"] == "env1"


async def test_fields_show_values_hide_secrets_and_an_edit_is_a_plan_dropped_with_it(written):
    client = written.client
    url = f"/api/infra/environments/env1/resources/{quote('aws_s3_bucket.logs')}"
    got = (await client.get(f"{url}/fields")).json()
    assert got["type"] == "aws_s3_bucket" and got["resource_id"] == written.resource_id
    fields = {f["name"]: f for f in got["fields"]}
    assert (fields["bucket"]["value"], fields["bucket"]["kind"], fields["bucket"]["editable"]) == (
        "acme-public", "string", True)  # fmt: skip
    assert fields["tags"]["kind"] == "map" and fields["tags"]["value"] == {"owner": "ops"}
    assert not fields["force_destroy"]["editable"] and fields["force_destroy"]["why_not"]
    assert fields["versioning"]["kind"] == "block" and not fields["versioning"]["editable"]
    db = await client.get("/api/infra/environments/env1/resources/aws_db_instance.db/fields")
    password = {f["name"]: f for f in db.json()["fields"]}["password"]
    assert password["sensitive"] and password["value"] is None and not password["editable"]

    async def edit(values, version=got["version"]):
        return await client.post(f"{url}/edit", json={"set": values, "version": version})

    for values, code in (({"force_destroy": True}, "not_editable"), ({"acl": "x"}, "not_editable"),
                         ({"bucket": 3}, "invalid_value"), ({"bucket": None}, "invalid_value")):  # fmt: skip
        refused = await edit(values)
        assert refused.status_code == 422 and refused.json()["detail"]["code"] == code, values
    assert (await edit({"bucket": "x"}, "old")).status_code == 409
    answer = await edit({"bucket": "acme-logs", "tags": {"owner": "web"}})
    assert answer.status_code == 201, answer.text
    plan = await ended(written, answer.json()["id"])
    assert '  bucket = "acme-logs" # named' not in plan["code"]["main.tf"]
    assert '  bucket = "acme-logs"\n  tags = { "owner" = "web" }\n' in plan["code"]["main.tf"]
    assert (await client.post(f"/api/infra/plans/{plan['id']}/cancel")).status_code == 200
    assert (await code_of(written))["main.tf"] == MAIN  # discarding the plan drops the edit


async def test_an_edit_plan_is_not_applied_over_code_that_changed_since(written):
    answer = await written.client.post(
        "/api/infra/environments/env1/resources/aws_s3_bucket.logs/edit",
        json={"set": {"bucket": "acme-logs"}, "version": version_of(await code_of(written))},
    )
    plan = await ended(written, answer.json()["id"])
    async with written.app.state.sessionmaker() as session:
        (await session.get(Environment, "env1")).code = {"main.tf": MAIN + "# more\n"}
        await session.commit()
    refused = await written.client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "changed"


async def test_accepting_drift_writes_the_cloud_value_into_the_code(written):
    async with written.app.state.sessionmaker() as session:
        (await session.get(Environment, "env1")).drift = {"status": "drifted",
                                                          "checked_at": NOW.isoformat()}  # fmt: skip
        session.add(Drift(id="d1", environment_id="env1", key="logs", resource_type="aws_s3_bucket",
                          provider="aws", field="tags.owner", code="ops", cloud="web",
                          found_at=NOW, seen_at=NOW, outcome="pending"))  # fmt: skip
        await session.commit()
    listed = (await written.client.get("/api/infra/drift/decisions")).json()["items"]
    assert [r["can_accept"] for r in listed] == [True]
    tiles = (await written.client.get("/api/infra/map")).json()["territories"][0]
    assert tiles["drift"] == 1 and tiles["tiles"][0]["drift"] == 1
    answer = await written.client.post("/api/infra/drift/decisions/d1", json={"choice": "accept"})
    assert answer.status_code == 200, answer.text
    assert answer.json()["decision"]["outcome"] == "accepted"
    code = await code_of(written)
    assert '  tags = { "owner" = "web" }\n' in code["main.tf"] and "# the shop's" in code["main.tf"]
    history = (await written.client.get("/api/infra/environments/env1/history")).json()["items"]
    assert history[0]["message"] == "Kept the live value of logs."


async def test_a_public_bucket_finding_is_fixed_by_a_plan_that_blocks_public_access(written):
    findings = (await written.client.get("/api/infra/grade/findings")).json()["items"]
    fixable = {f["rule"]: f for f in findings if f["resource_id"] == written.resource_id}
    public = fixable["public-storage"]
    assert public["fixable"]
    assert all(not f["fixable"] for f in findings if f["rule"] not in code_edit_fixes())
    answer = await written.client.post(f"/api/infra/grade/findings/{public['id']}/fix")
    assert answer.status_code == 201, answer.text
    assert answer.json()["environment_id"] == "env1"
    plan = await ended(written, answer.json()["plan"]["id"])
    main = plan["code"]["main.tf"]
    assert main.startswith(MAIN.rstrip("\n").rsplit('\n\nresource "aws_db_instance"', 1)[0])
    assert 'resource "aws_s3_bucket_public_access_block" "logs_bucket_access" {' in main
    assert "bucket                  = aws_s3_bucket.logs.id" in main
    assert "restrict_public_buckets = true" in main
    assert (await code_of(written))["main.tf"] == MAIN
    audit = [a for a in written.hub.audit if a["action"] == "infra_plan"]
    assert (
        audit[-1]["details"]["edit"]
        == "Grade fix: Storage open to the internet on aws_s3_bucket.logs"
    )

    async with written.app.state.sessionmaker() as session:  # not in written code: text only
        await session.delete(await session.get(SplitMember, written.resource_id))
        await session.commit()
    again = await written.client.post(f"/api/infra/grade/findings/{public['id']}/fix")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "no_code_fix"
    assert not [f for f in (await written.client.get("/api/infra/grade/findings")).json()["items"]
                if f["fixable"]]  # fmt: skip


NAMELESS = {"owner": "platform", "env": "dev"}  # no service tag: its Fix is tested too
GOOGLE_BUCKET = 'resource "google_storage_bucket" "logs" {\n  name     = "shop-public"\n  location = "EU"\n  labels = {\n    owner = "ops"\n  }\n}\n'
OCI_BUCKET = (
    'resource "oci_objectstorage_bucket" "logs" {\n  name           = "shop-public"\n'
    '  namespace      = "acme"\n  compartment_id = "ocid1.compartment.oc1..shop"\n'
    '  access_type    = "ObjectRead"\n  freeform_tags  = { owner = "ops" }\n}\n'
)


@pytest.mark.parametrize("account, found, code, fixed", [
    ({"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": "p1"},
     gcp("shop-public", GBUCKET, facts={"public": True}, tags=NAMELESS), GOOGLE_BUCKET,
     ('public_access_prevention = "enforced"', 'labels = { owner = "ops" "service" = "shop" }',
      "labels")),
    ({"id": "oci1", "provider": "oci", "name": "Shop", "scope": "ocid1.tenancy.oc1..shop"},
     oci("shop-public", "Bucket", facts={"public": True}, tags=NAMELESS), OCI_BUCKET,
     ('access_type = "NoPublicAccess"', '"service" = "shop"', "freeform_tags")),
])  # fmt: skip
async def test_a_google_or_oci_bucket_is_fixed_edited_accepted_and_put_back(infra, monkeypatch, account, found,
                                                                  code, fixed):  # fmt: skip
    """The same Fix as AWS: in place, written into the bucket's block. The OCI plan runs here
    because the environment has no OCI definitions; with them it stays not_yet until OCI plans
    are wired."""
    infra.hub.accounts = [account]
    infra.readers[account["provider"]].resources = [found]
    await infra.synced(account["id"])
    runs = infra.app.state.runs

    async def no_env(run, plan, environment, write=False):
        pass

    async def same(runs, files):
        return dict(files)

    monkeypatch.setattr(runs, "_run", lambda plan, environment: FakeRun(CHANGE))
    monkeypatch.setattr(runs, "_env", no_env)
    monkeypatch.setattr(code_edit, "formatted", same)
    rid = rules.resource_id(account["id"], found.native_id)
    async with infra.app.state.sessionmaker() as session:
        session.add(Environment(id="env1", service="shop", name="dev", account_ids=[account["id"]],
                                definitions=[], code={"main.tf": code}, created_at=NOW))  # fmt: skip
        session.add(SplitState(id="st1", account_id=account["id"], name="shop dev", kind="service",
                               service="shop", environment="dev", reasons=[],
                               environment_id="env1", created_at=NOW))  # fmt: skip
        session.add(SplitMember(resource_id=rid, account_id=account["id"], state_id="st1",
                                type=found.type, why="tags", address=code.split('"')[1] + ".logs"))  # fmt: skip
        await session.commit()
    findings = {
        f["rule"]: f for f in (await infra.client.get("/api/infra/grade/findings")).json()["items"]
    }
    assert findings["public-storage"]["fixable"]
    answer = await infra.client.post(
        f"/api/infra/grade/findings/{findings['public-storage']['id']}/fix"
    )
    assert answer.status_code == 201, answer.text
    main = (await ended(infra, answer.json()["plan"]["id"]))["code"]["main.tf"]
    assert fixed[0] in " ".join(main.split()), main
    tagged = await infra.client.post(
        f"/api/infra/grade/findings/{findings['no-service-tag']['id']}/fix"
    )
    assert tagged.status_code == 201, tagged.text
    main = (await ended(infra, tagged.json()["plan"]["id"]))["code"]["main.tf"]
    assert fixed[1] in " ".join(main.split()), main
    for done in (answer.json()["plan"]["id"], tagged.json()["plan"]["id"]):
        await infra.client.post(f"/api/infra/plans/{done}/cancel")

    # L24 for these providers: a field edit is a plan, and Accept writes the live value
    address, labels = code.split('"')[1] + ".logs", fixed[2]
    url = f"/api/infra/environments/env1/resources/{quote(address)}"
    got = (await infra.client.get(f"{url}/fields")).json()
    fields = {f["name"]: f for f in got["fields"]}
    assert fields["name"]["editable"] and fields[labels]["value"] == {"owner": "ops"}
    edit = await infra.client.post(f"{url}/edit", json={"set": {labels: {"owner": "web"}},
                                                        "version": got["version"]})  # fmt: skip
    assert edit.status_code == 201, edit.text
    main = (await ended(infra, edit.json()["id"]))["code"]["main.tf"]
    assert '"owner" = "web"' in main, main
    await infra.client.post(f"/api/infra/plans/{edit.json()['id']}/cancel")
    async with infra.app.state.sessionmaker() as session:
        (await session.get(Environment, "env1")).drift = {"status": "drifted",
                                                          "checked_at": NOW.isoformat()}  # fmt: skip
        session.add(Drift(id="d1", environment_id="env1", key="logs", resource_type=code.split('"')[1],
                          provider=account["provider"], field=f"{labels}.owner", code="ops",
                          cloud="sre", found_at=NOW, seen_at=NOW, outcome="pending"))  # fmt: skip
        session.add(Drift(id="d2", environment_id="env1", key="logs", resource_type=code.split('"')[1],
                          provider=account["provider"], field="name", code="shop-public",
                          cloud="shop-old", found_at=NOW, seen_at=NOW, outcome="pending",
                          sensitive=True))  # never accepted along with d1  # fmt: skip
        await session.commit()
    accepted = await infra.client.post("/api/infra/drift/decisions/d1", json={"choice": "accept"})
    assert accepted.status_code == 200, accepted.text
    async with infra.app.state.sessionmaker() as session:
        assert '"owner" = "sre"' in (await session.get(Environment, "env1")).code["main.tf"]
    back = await infra.client.post("/api/infra/drift/decisions/d2", json={"choice": "put_back"})
    assert back.status_code == 200 and back.json()["plan"]["id"], back.text


def code_edit_fixes() -> set[str]:
    from omnikrux.infra.grade import FIXES

    return set(FIXES)


async def test_the_map_marks_each_territory_and_tile_with_its_grade(written):
    body = (await written.client.get("/api/infra/map")).json()
    [territory] = body["territories"]
    [tile] = territory["tiles"]
    assert tile["grade"] in "BCDF" and territory["grade"] == tile["grade"]  # public: not an A
    assert tile["drift"] == 0 and territory["drift"] == 0
    async with written.app.state.sessionmaker() as session:
        plans = list(await session.scalars(select(Plan)))
    assert plans == []


async def test_only_one_run_at_a_time_and_an_unknown_block_is_not_found(written):
    url = "/api/infra/environments/env1/resources/aws_s3_bucket.nope/fields"
    missing = await written.client.get(url)
    assert missing.status_code == 404
    written.app.state.runs.claim("env1")
    answer = await written.client.post(
        "/api/infra/environments/env1/resources/aws_s3_bucket.logs/edit",
        json={"set": {"bucket": "x"}, "version": version_of(await code_of(written))},
    )
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "run_going"
    written.app.state.runs.release("env1")


@pytest.mark.parametrize(
    ("code", "address"),
    [
        (
            'resource "google_container_cluster" "k" {\n  resource_labels = {\n    a = "b"\n  }\n}\n',
            "google_container_cluster.k",
        ),
        (
            (
                'resource "google_sql_database_instance" "db" {\n  settings {\n    tier = "f1"\n'
                '    user_labels = {\n      a = "b"\n    }\n  }\n}\n'
            ),
            "google_sql_database_instance.db",
        ),
    ],
)
def test_tag_fix_writes_gke_and_cloud_sql_labels_where_google_keeps_them(code, address):
    new = grade._tag("service", "service")(
        {"main.tf": code}, address, SimpleNamespace(service="shop")
    )
    text = new["main.tf"]
    assert '"service" = "shop"' in text or 'service = "shop"' in text
    assert 'a = "b"' in text
    if "sql" in address:
        assert 'tier = "f1"' in text
        assert text.index("user_labels") < text.index("shop") < text.rindex("  }\n}")
    else:
        assert find(new, address).items[0].name == "resource_labels"


@pytest.mark.parametrize(
    "risky",
    [
        'data /**/ "external" "x" {\n}\n',
        'data"external" "x" {\n}\n',
        "data/* c */external x {\n}\n",
    ],
)
async def test_external_hidden_behind_comment_or_without_space_is_refused(written, risky):
    version = version_of(await code_of(written))
    refused = await written.client.post(
        "/api/infra/environments/env1/code/plan",
        json={"files": [{"name": "main.tf", "text": MAIN + risky},
                        {"name": "variables.tf", "text": VARS}], "version": version},
    )  # fmt: skip
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "not_allowed"


@pytest.mark.parametrize("risky", REFUSED_EVERYWHERE)
def test_an_edit_that_hides_or_uploads_a_file_is_refused(risky):
    had = {"main.tf": MAIN}
    assert code_edit.risky({"main.tf": MAIN + risky}) - code_edit.risky(had)


def test_an_edit_may_keep_what_the_code_had_but_not_change_a_worker():
    worker = 'resource "cloudflare_workers_script" "w" {\n  script_name = "a"\n}\n'
    had = {"main.tf": MAIN + worker + 'locals {\n  a = "b/data/*"\n}\n'}
    more = {"main.tf": had["main.tf"] + 'resource "aws_s3_bucket" "z" {\n}\n'}
    assert not code_edit.risky(more) - code_edit.risky(had)
    moved = {
        "main.tf": had["main.tf"].replace('"a"', '"a"\n  assets = {\n    directory = "/x"\n  }')
    }
    assert code_edit.risky(moved) - code_edit.risky(had)


async def test_a_hidden_read_makes_no_plan(written):
    version = version_of(await code_of(written))
    refused = await written.client.post(
        "/api/infra/environments/env1/code/plan",
        json={"files": [{"name": "main.tf", "text": MAIN + REFUSED_EVERYWHERE[0]},
                        {"name": "variables.tf", "text": VARS}], "version": version},
    )  # fmt: skip
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "not_allowed"
    async with written.app.state.sessionmaker() as session:
        assert not (await session.scalars(select(Plan))).all()


def test_an_edit_may_not_change_a_provider_or_terraform_block():
    head = 'terraform {\n}\nprovider "aws" {\n  region = "eu-west-1"\n}\n'
    had = {"main.tf": head + MAIN}
    for added in ('  shared_config_files = ["/x"]\n}\n', '  backend "http" {\n  }\n}\n'):
        old = 'region = "eu-west-1"\n}\n' if "shared" in added else "terraform {\n}\n"
        new = old[:-2] + added
        edited = {"main.tf": had["main.tf"].replace(old, new)}
        assert code_edit.risky(edited) - code_edit.risky(had), added


# a string inside `${ }` that puts the comment remover out of step for the rest of the text
OUT_OF_STEP = 'locals { a = "x${ /* " */ 1 }y" }\n'


@pytest.mark.parametrize(
    "name", ["source", "source_dir", "source_file", "filename", *tofu.FILE_ARGS.split("|")]
)
def test_a_comment_after_a_file_argument_does_not_pass_an_edit(name):
    for comment in ("/**/", "# c\n", "// c\n"):
        block = f'resource "x_y" "f" {{\n  {name} {comment} = "/x"\n}}\n'
        added = {"main.tf": MAIN + OUT_OF_STEP + block}
        assert code_edit.risky(added) - code_edit.risky({"main.tf": MAIN}), comment


@pytest.mark.parametrize("name", ["project", "compartment_id", "account_id", "import"])
def test_a_comment_after_a_name_that_points_elsewhere_does_not_pass_an_edit(name):
    line = "import /**/ {\n}\n" if name == "import" else f'locals {{\n  {name} /**/ = "other"\n}}\n'
    added = {"main.tf": MAIN + OUT_OF_STEP + line}
    assert code_edit._reach(added) - code_edit._reach({"main.tf": MAIN})


@pytest.mark.parametrize(
    "text",
    [
        'output "o" {\n  value = nonsensitive /**/ (var.x)\n}\n',
        'locals {\n  z = (provider\n/**/ ::aws::arn_parse("x"))\n}\n',
        'locals {\n  z = 1/provider/**/::aws::arn_parse("x")\n}\n',
        'locals {\n  z = (provider # c\n  ::aws::arn_parse("x"))\n}\n',
        'resource "x_y" "f" {\n  dynamic /**/ "ovf_deploy" {\n  }\n}\n',
        'resource "x_y" "f" {\n  dynamic ovf_deploy {\n  }\n}\n',
    ],
)
def test_the_same_comment_trick_does_not_pass_an_edit_elsewhere(text):
    added = {"main.tf": MAIN + OUT_OF_STEP + text}
    assert code_edit.risky(added) - code_edit.risky({"main.tf": MAIN})
    assert places.unsafe({**WRITTEN, "main.tf": OUT_OF_STEP + text}, WRITTEN)


@pytest.mark.parametrize(
    "text",
    [
        "# Configure the AWS provider\n# with the region of the team\n",
        "/* the provider */\n",
        "# the settings of the provider\n\n# the next part\n",
        'locals {\n  role = "arn:aws:iam::123:role/x"\n}\n',
    ],
)
def test_an_ordinary_comment_or_name_with_colons_passes(text):
    added = {"main.tf": MAIN + text}
    assert not code_edit.risky(added) - code_edit.risky({"main.tf": MAIN})
    assert not places.unsafe({**WRITTEN, "main.tf": text}, WRITTEN)
