"""The engine's pure parts: reading a plan (with its secrets hidden), secrets, credentials per
cloud and the Azure CLI stand-in. No OpenTofu and no cloud needed."""

import base64
import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from unittest import mock

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra.engine import creds, tofu
from omnikrux.infra.engine.changes import SENSITIVE, UNKNOWN, changes, destructive, kept_values
from omnikrux.infra.engine.runs import (
    accounts_of,
    new_secret,
    scope_variables,
    sensitive_variables,
)
from omnikrux.infra.engine.tofu import Run, TofuFailed, key_of
from omnikrux.infra.environments import managed_ids, other_iac, put

AZ = creds.BIN / "az"


def test_key_of_maps_addresses_back_to_definition_keys():
    assert key_of("aws_db_instance.orders_db") == "orders-db"
    assert key_of("aws_subnet.orders_net__public_a") == "orders-net"
    assert key_of("module.x.aws_instance.web[0]") == "web"
    assert key_of('aws_instance.web["a"]') == "web"
    assert key_of("nonsense") is None


def change(address, actions, before=None, after=None, **more):
    return {"address": address, "mode": "managed", "type": address.split(".")[0],
            "change": {"actions": actions, "before": before, "after": after, **more}}  # fmt: skip


def test_changes_hide_sensitive_values_and_name_the_action():
    shown = {
        "resource_changes": [
            change(
                "terraform_data.orders_db",
                ["update"],
                before={"input": {"size": "s", "password": "old-secret"}},
                after={"input": {"size": "m", "password": "new-secret"}},
                before_sensitive={"input": {"password": True}},
                after_sensitive={"input": {"password": True}},
                after_unknown={"output": True},
            ),
            change(
                "terraform_data.web",
                ["delete", "create"],
                before={"input": "a"},
                after={"input": "b"},
            ),
            change("terraform_data.old", ["delete"], before={"input": "x"}),
            change(
                "terraform_data.kept",
                ["no-op"],
                before={"input": "x"},
                after={"input": "x"},
                importing={"id": "abc"},
            ),
            change(
                "terraform_data.whole", ["create"], after={"input": "hidden"}, after_sensitive=True
            ),
            {"address": "data.x.y", "mode": "data", "change": {"actions": ["read"]}},
        ]
    }
    listed = {c["key"]: c for c in changes(shown, {"old": "database"})}
    assert "old-secret" not in json.dumps(listed) and "new-secret" not in json.dumps(listed)
    assert "hidden" not in json.dumps(listed)
    db = listed["orders-db"]
    assert db["action"] == "update"
    assert {"name": "input.password", "before": SENSITIVE, "after": SENSITIVE} in db["fields"]
    assert {"name": "input.size", "before": "s", "after": "m"} in db["fields"]
    assert {"name": "output", "before": None, "after": UNKNOWN} in db["fields"]
    assert listed["web"]["action"] == "replace"
    assert listed["old"]["action"] == "delete"
    assert listed["old"]["note"].startswith("No final snapshot")
    assert listed["kept"] == {"key": "kept", "type": "terraform_data", "action": "import",
                              "fields": [], "note": None}  # fmt: skip
    assert listed["old"]["type"] == "database"  # a deleted block's type comes from the applied
    assert listed["whole"]["fields"] == [{"name": "input", "before": None, "after": SENSITIVE}]
    assert set(listed) == {"orders-db", "web", "old", "kept", "whole"}
    assert destructive(shown)
    assert not destructive({"resource_changes": [shown["resource_changes"][0]]})


def test_a_secret_by_name_is_hidden_even_without_a_mask():
    shown = {"resource_changes": [change("terraform_data.db", ["delete"],
             before={"output": {"password": "plain", "admin_password": ["p"], "size": "s",
                                "disable_password": True}})]}  # fmt: skip
    fields = {f["name"]: f["before"] for f in changes(shown, {})[0]["fields"]}
    assert "plain" not in json.dumps(fields) and '"p"' not in json.dumps(fields)
    assert fields == {"output.password": SENSITIVE, "output.admin_password[0]": SENSITIVE,
                      "output.size": "s", "output.disable_password": True}  # fmt: skip


def test_a_secret_name_is_hidden_whatever_its_case():
    secrets = ("DB_PASSWORD", "API_TOKEN", "Client_Secret", "passwd", "APIKEY", "PRIVATE_KEY",
               "credentials")  # fmt: skip
    plain = ("password_length", "kms_key_id", "secret_arn", "token_validity")
    variables = {name: f"value-of-{name}" for name in (*secrets, *plain)}
    shown = {"resource_changes": [change("aws_lambda_function.fn", ["update"],
             before={"environment": [{"variables": [variables]}], "enable_password": True},
             after={"environment": [{"variables": [dict.fromkeys(variables, "new")]}],
                    "enable_password": False})]}  # fmt: skip
    fields = {f["name"]: (f["before"], f["after"]) for f in changes(shown, {})[0]["fields"]}
    for name in secrets:
        assert fields[f"environment[0].variables[0].{name}"] == (SENSITIVE, SENSITIVE)
    for name in plain:
        assert fields[f"environment[0].variables[0].{name}"] == (f"value-of-{name}", "new")
    assert fields["enable_password"] == (True, False)


def test_an_import_that_must_replace_is_a_replace():
    shown = {"resource_changes": [change("aws_instance.web", ["delete", "create"],
             before={"ami": "a"}, after={"ami": "b"}, importing={"id": "i-1"})]}  # fmt: skip
    assert changes(shown, {})[0]["action"] == "replace"
    assert destructive(shown)


def test_several_blocks_of_one_definition_make_one_change():
    shown = {
        "resource_changes": [
            change("aws_vpc.net", ["update"], before={"cidr": "a"}, after={"cidr": "b"}),
            change(
                "aws_subnet.net__a",
                ["delete"],
                before={"cidr": "c"},
            ),
            change(
                "aws_db_instance.db",
                ["delete"],
                before={"final_snapshot_identifier": "db-final", "skip_final_snapshot": False},
            ),
        ]
    }
    listed = {c["key"]: c for c in changes(shown, {"db": "database"})}
    assert listed["net"]["action"] == "replace"
    assert {f["name"] for f in listed["net"]["fields"]} == {
        "aws_vpc.net.cidr",
        "aws_subnet.net__a.cidr",
    }
    assert listed["db"]["note"] == "A final snapshot named db-final is taken before the delete."


def test_sensitive_variables_and_generated_secrets():
    files = {
        "variables.tf": 'variable "orders_db__password" {\n  type = string\n  sensitive = true\n}\n'
        'variable "region" {\n  type = string\n}\n'
        'variable "web__token" { sensitive=true }\n'
    }
    assert sensitive_variables(files) == ["orders_db__password", "web__token"]
    files["scope.tf"] = 'variable "scope_az1" {\n  description = "scope:az1"\n}\n'
    assert scope_variables(files) == {"scope_az1": "az1"}
    value = new_secret()
    assert len(value) == 36
    assert any(c.islower() for c in value) and any(c.isupper() for c in value)
    assert any(c.isdigit() for c in value) and "_" in value
    assert new_secret() != value


def test_one_account_per_cloud():
    assert accounts_of([{"account_id": "a", "provider": "aws"}], None) == {"a": "aws"}
    with pytest.raises(TofuFailed) as failed:
        accounts_of(
            [{"account_id": "a", "provider": "aws"}], [{"account_id": "b", "provider": "aws"}]
        )
    assert failed.value.code == "accounts"


class Lender:
    def __init__(self, lent=None, error=None):
        self.lent, self.error = lent, error

    async def creds(self, account_id):
        if self.error:
            raise self.error
        return self.lent

    async def session(self, account_id):
        return await self.creds(account_id)

    def drop(self, account_id):
        pass


ORACLE = {"token": "UPST", "private_key": "THROWAWAY", "fingerprint": "ab:01",
          "tenancy": "ocid1.tenancy.oc1..shop", "region": "eu-frankfurt-1"}  # fmt: skip


async def test_credentials_per_cloud(tmp_path):
    aws = {"access_key_id": "AK", "secret_access_key": "SK", "session_token": "ST"}
    env = await creds.cloud_env(Lender(aws), {"a": "aws"}, tmp_path)
    assert env == {
        "AWS_ACCESS_KEY_ID": "AK",
        "AWS_SECRET_ACCESS_KEY": "SK",
        "AWS_SESSION_TOKEN": "ST",
    }
    env = await creds.cloud_env(Lender({"token": "GT", "project": "p"}), {"g": "gcp"}, tmp_path)
    assert env == {"GOOGLE_OAUTH_ACCESS_TOKEN": "GT", "GOOGLE_PROJECT": "p"}
    azure = {"token": "AT", "tenant_id": "t", "subscription_id": "s", "expires_at": None}
    env = await creds.cloud_env(Lender(azure), {"z": "azure"}, tmp_path)
    assert env["ARM_SUBSCRIPTION_ID"] == "s" and env["ARM_TENANT_ID"] == "t"
    assert env["PATH"].startswith(str(creds.BIN))
    assert json.loads((tmp_path / "az-token.json").read_text())["token"] == "AT"
    env = await creds.cloud_env(Lender(ORACLE), {"o": "oci"}, tmp_path)
    assert env == {"TF_HOME_OVERRIDE": str(tmp_path), "OCI_AUTH": "SecurityToken",
                   "OCI_CONFIG_FILE_PROFILE": "DEFAULT", "OCI_REGION": "eu-frankfurt-1",
                   "OMNIKRUX_OCI_TENANCY": "ocid1.tenancy.oc1..shop"}  # fmt: skip
    home = tmp_path / ".oci"
    key, token = home / "session_key.pem", home / "session_token"
    assert key.read_text() == "THROWAWAY" and token.read_text() == "UPST"
    assert (home / "config").read_text() == (
        "[DEFAULT]\ntenancy=ocid1.tenancy.oc1..shop\nregion=eu-frankfurt-1\nfingerprint=ab:01\n"
        f"key_file={key}\nsecurity_token_file={token}\n"
    )
    if os.name == "posix":
        assert {(p.stat().st_mode & 0o777) for p in home.iterdir()} == {0o600}
    for bad in (
        {"region": "eu-frankfurt-1\nkey_file=/x"},
        {"token": "a\nb"},
        {"fingerprint": "zz"},
    ):
        with pytest.raises(TofuFailed) as failed:
            await creds.cloud_env(Lender({**ORACLE, **bad}), {"o": "oci"}, tmp_path / "other")
        assert failed.value.code == "cloud_login"
    with pytest.raises(TofuFailed) as failed:
        await creds.cloud_env(Lender(error=CloudError("The login expired.", code="cloud_login")),
                              {"a": "aws"}, tmp_path)  # fmt: skip
    assert failed.value.message == "The login expired."


def az(tmp_path, *args, lent_token="AT"):
    token = tmp_path / "token.json"
    lent = {"token": lent_token, "tenant_id": "t", "subscription_id": "s",
            "expires_at": "2026-12-07T11:00:00+00:00"}  # fmt: skip
    token.write_text(json.dumps(lent))
    return subprocess.run(
        [sys.executable, str(AZ), *args],
        check=False,
        env={"OMNIKRUX_AZ_TOKEN": str(token), "SYSTEMROOT": "C:\\Windows"},
        capture_output=True,
        text=True,
        timeout=30,
    )


def test_the_azure_cli_stand_in_answers_a_resource_manager_token(tmp_path):
    done = az(tmp_path, "account", "get-access-token",
              "--resource=https://management.core.windows.net/", "-o=json")  # fmt: skip
    assert done.returncode == 0, done.stderr
    answer = json.loads(done.stdout)
    assert answer["accessToken"] == "AT" and answer["tenant"] == "t"
    assert answer["expires_on"] == int(datetime(2026, 12, 7, 11, tzinfo=UTC).timestamp())
    done = az(
        tmp_path, "account", "get-access-token", "--scope", "https://management.azure.com//.default"
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(az(tmp_path, "account", "show", "-o=json").stdout)["id"] == "s"
    assert [a["id"] for a in json.loads(az(tmp_path, "account", "list", "-o=json").stdout)] == ["s"]
    assert json.loads(az(tmp_path, "version", "-o=json").stdout)["azure-cli"]
    refused = az(tmp_path, "account", "get-access-token", "--resource=https://storage.azure.com/")
    assert refused.returncode == 1 and "Resource Manager" in refused.stderr
    assert az(tmp_path, "login").returncode == 1


def test_azurerm_gets_the_lent_claims_for_graph_never_a_graph_token(tmp_path):
    """azurerm 5.x asks for a Microsoft Graph token only to read its tenant and object id."""

    def part(value) -> str:
        return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()

    arm = f"{part({'alg': 'RS256'})}.{part({'aud': 'https://management.azure.com', 'tid': 't', 'oid': 'o'})}.SIGNATURE"
    graph = "--scope=https://graph.microsoft.com/.default"
    done = az(tmp_path, "account", "get-access-token", graph, lent_token=arm)
    assert done.returncode == 0, done.stderr
    head, claims, signature = json.loads(done.stdout)["accessToken"].split(".")
    assert json.loads(base64.urlsafe_b64decode(head + "=="))["alg"] == "none" and signature == ""
    claims = json.loads(base64.urlsafe_b64decode(claims + "=="))
    assert claims == {"aud": "https://graph.microsoft.com", "tid": "t", "oid": "o"}
    assert "SIGNATURE" not in done.stdout  # the lent token itself never goes to Graph
    refused = az(tmp_path, "account", "get-access-token", graph)  # not a token it can read
    assert refused.returncode == 1 and "AT" not in refused.stderr


def test_a_run_writes_only_tf_files(tmp_path):
    with pytest.raises(ValueError), Run("tofu", tmp_path, {"../x.tf": ""}):
        pass


def test_a_run_writes_the_code_byte_for_byte(tmp_path):
    with Run("tofu", tmp_path, {"main.tf": "a\r\nb\n"}) as run:
        assert run.read("main.tf") == b"a\r\nb\n"


def test_plain_output_is_kept_without_init(tmp_path):
    # fmt and state push run without init(), and say their lines plainly
    with Run("tofu", tmp_path, {"main.tf": ""}) as run:
        assert run._line("main.tf", True) is None
        assert run.plain == ["main.tf"]


def test_a_run_leaves_no_provider_copy_behind(tmp_path):
    with Run("tofu", tmp_path, {"main.tf": ""}) as run:
        (run.folder / ".terraform" / "providers").mkdir(parents=True)
        (run.folder / ".terraform" / "providers" / "plugin").write_bytes(b"x")
    assert not run.folder.exists()


def test_helpers_for_drift_and_adopt():
    state = {"resources": [
        {"mode": "managed", "type": "aws_instance", "name": "web",
         "instances": [{"attributes": {"id": "i-ABC", "arn": "arn:x"}}]},
        {"mode": "data", "type": "aws_ami", "name": "img", "instances": [{"attributes": {"id": "a"}}]},
    ]}  # fmt: skip
    assert managed_ids(state) == {"web": {"i-abc", "arn:x"}}
    assert other_iac({"managed-by": "Terraform"}) and other_iac(
        {"aws:cloudformation:stack-name": "x"}
    )
    assert not other_iac({"service": "shop"})
    target = {"core": {"subnets": [{"cidr": "a"}]}}
    put(target, "core.subnets[0].cidr", "b")
    put(target, "core.size", "m")
    assert target == {"core": {"subnets": [{"cidr": "b"}], "size": "m"}}


def test_an_import_plan_names_the_values_keep_can_write():
    shown = {"resource_changes": [
        change("azurerm_linux_virtual_machine.web", ["update"], importing={"id": "x"},
               before={"size": "B2s", "tags": {"a": "1"}, "pw": "secret", "disk": [{"id": "d"}],
                       "zone": "1", "ip": "1.2.3.4", "same": 1, "admin_password": "p",
                       "disable_password": True, "Bad": 1, "ports": [],
                       "app_settings": {"DB_PASSWORD": "p"}},
               after={"size": "B1s", "tags": {}, "pw": "other", "disk": [], "zone": None,
                      "same": 1, "admin_password": "q", "disable_password": False, "Bad": 2,
                      "ports": [80]},
               before_sensitive={"pw": True}, after_unknown={"ip": True}),
        change("azurerm_subnet.web__a", ["update"], importing={"id": "y"},
               before={"cidr": "a"}, after={"cidr": "b"}),
        change("azurerm_linux_virtual_machine.db", ["no-op"], importing={"id": "z"},
               before={"size": "a"}, after={"size": "a"}),
    ]}  # fmt: skip
    assert kept_values(shown) == {
        "web": {"size": "B2s", "tags": {"a": "1"}, "zone": "1", "disable_password": True}
    }


SNAPSHOT = "A final snapshot of this disk is taken before the delete."
BACKUP = "A final backup of this database is taken before the delete."
NONE = "No final snapshot is taken: the data on this {} is gone once it is deleted."


@pytest.mark.parametrize(
    ("resource", "kind", "before", "note"),
    [
        ("aws_ebs_volume", "disk", {"final_snapshot": True}, SNAPSHOT),
        ("aws_ebs_volume", "disk", {"final_snapshot": False}, NONE.format("disk")),
        (
            "aws_db_instance",
            "database",
            {"final_snapshot_identifier": "db-final", "skip_final_snapshot": False},
            "A final snapshot named db-final is taken before the delete.",
        ),
        ("google_compute_disk", "disk", {"create_snapshot_before_destroy": True}, SNAPSHOT),
        (
            "google_sql_database_instance",
            "database",
            {"settings": [{"final_backup_config": [{"enabled": True, "retention_days": 7}]}]},
            BACKUP[:-1] + " and kept for 7 days.",
        ),
        ("azurerm_managed_disk", "disk", {"disk_size_gb": 10}, NONE.format("disk")),
        ("azurerm_postgresql_flexible_server", "database", {}, NONE.format("database")),
        ("azurerm_mysql_flexible_server", "database", {}, NONE.format("database")),
        ("oci_core_volume", "disk", {"size_in_gbs": "50"}, NONE.format("disk")),
        (
            "oci_mysql_mysql_db_system",
            "database",
            {"deletion_policy": [{"final_backup": "REQUIRE_FINAL_BACKUP"}]},
            BACKUP,
        ),
        ("oci_psql_db_system", "database", {}, NONE.format("database")),
    ],
)
def test_a_delete_says_what_is_kept(resource, kind, before, note):
    shown = {"resource_changes": [change(f"{resource}.x", ["delete"], before=before)]}
    assert changes(shown, {"x": kind})[0]["note"] == note


def test_a_cloud_error_drops_the_request_ids_from_the_summary():
    from omnikrux.infra.engine.tofu import _plain

    said = (
        "Error: creating S3 Bucket (l18e-shop): operation error S3: CreateBucket, https response "
        "error StatusCode: 409, RequestID: 1B2C3D4E5F6A7B8C, HostID: "
        "Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9v==, "
        "BucketAlreadyOwnedByYou: Your previous request to create the named bucket succeeded "
        "and you already own it."
    )
    assert _plain(said) == (
        "creating S3 Bucket (l18e-shop): operation error S3: CreateBucket, "
        "BucketAlreadyOwnedByYou: Your previous request to create the named bucket succeeded "
        "and you already own it."
    )


BLOCK = """provider "registry.opentofu.org/hashicorp/aws" {
  version     = "6.73.0"
  constraints = "6.73.0"
  hashes = [
    "h1:abc=",
  ]
}
"""
ASKS = {"providers.tf": 'aws = {\n  source = "hashicorp/aws"\n  version = "6.73.0"\n}\n'}


def test_a_run_with_no_lock_gets_the_one_a_past_run_verified(tmp_path):
    with tofu.Run("tofu", tmp_path, dict(ASKS)) as run:
        run.lock_file = BLOCK
        run._remember()
    with tofu.Run("tofu", tmp_path, dict(ASKS)) as run:
        assert [p.read_text() for p in run._saved()] == [BLOCK]
    other = {"providers.tf": ASKS["providers.tf"].replace("6.73.0", "7.0.0")}
    with tofu.Run("tofu", tmp_path, other) as run:
        assert not any(p.exists() for p in run._saved())


@pytest.mark.parametrize(
    "why, code",
    [("dial tcp: no such host", "no_provider"), ("no version 6.73.0 is available", None)],
)
async def test_only_a_network_failure_is_said_as_a_download_problem(tmp_path, why, code):
    with tofu.Run("tofu", tmp_path, dict(ASKS)) as run:
        run.lock_file = BLOCK
        run._remember()

    async def refuse(self, *args, **kwargs):
        self.plain += ["Error: Failed to query available provider packages", why]
        raise tofu.TofuFailed("OpenTofu stopped with an error. The output says why.")

    with tofu.Run("tofu", tmp_path, dict(ASKS)) as run, mock.patch.object(tofu.Run, "_run", refuse):
        with pytest.raises(tofu.TofuFailed) as failed:
            await run.init()
        assert failed.value.code == (code or tofu.TofuFailed("x").code)
        assert not any(p.exists() for p in run._saved())  # the entry it was given is dropped


def test_the_quoted_keys_of_generated_files_are_read_too():
    text = '"source" = "hashicorp/aws"\n      "version" = "6.73.0"'
    assert tofu._WANTED.findall(text) == [("hashicorp/aws", "6.73.0")]


async def test_a_state_that_cannot_be_saved_is_saved_again(tmp_path, monkeypatch):
    saved, fails = [], 3  # the look mid-run, then the first two tries of the last save

    async def save(state):
        nonlocal fails
        if fails:
            fails -= 1
            raise OSError("database is locked")
        saved.append(state)

    async def apply(self, *args):
        self.write(tofu.STATE, b'{"serial": 1}')
        await self._state_changed()

    monkeypatch.setattr(tofu.asyncio, "sleep", mock.AsyncMock())
    with tofu.Run("tofu", tmp_path, {"main.tf": ""}) as run:
        run.on_state = save
        with mock.patch.object(tofu.Run, "_run", apply):
            await run.apply(b"plan")
    assert saved == [b'{"serial": 1}']
