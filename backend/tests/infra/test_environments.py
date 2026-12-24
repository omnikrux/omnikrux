"""Building through the API with real OpenTofu runs of `terraform_data` only: no provider is
downloaded and no cloud is touched. A stand-in translator writes the code until the real one is
used. Skips when OpenTofu isn't installed (`OMNIKRUX_TOFU` or `tofu` on PATH)."""

import asyncio
import json
import os
import shutil
import uuid
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import pytest
from sqlalchemy import event, select

from omnikrux.infra import codegen
from omnikrux.infra.engine.creds import login_secrets
from omnikrux.infra.engine.runs import _forget_destroyed, scope_variables, sensitive_variables
from omnikrux.infra.engine.tofu import Run, TofuFailed
from omnikrux.infra.environments import (
    attached_places,
    definitions_version,
    live_definition,
    managed_ids,
)
from omnikrux.infra.models import (
    Account,
    Environment,
    Group,
    Plan,
    Resource,
    Secret,
    SplitMember,
    SplitState,
)
from omnikrux.infra.providers.base import Detail
from tests.infra.conftest import NOW, found
from tests.infra.pricefakes import Lists

TOFU = shutil.which(os.environ.get("OMNIKRUX_TOFU") or "tofu")
pytestmark = pytest.mark.skipif(TOFU is None, reason="OpenTofu is not installed")
AZURE = {"kind": "bearer", "token": "t", "expires_at": "2099-01-01T00:00:00+00:00",
         "tenant_id": "ten", "subscription_id": "sub"}  # fmt: skip


def ident(key: str) -> str:
    return key.replace("-", "_")


class StandIn:
    """`terraform_data` for every definition; a database gets a sensitive password variable."""

    removed: tuple[str, ...] | list[str] = ()

    def render(self, environment: dict) -> dict[str, str]:
        main, variables, imports = [], [], []
        self.removed = [d["key"] for d in environment.get("removed", [])]
        for account in sorted({d["account_id"] for d in environment["definitions"]}):
            variables.append(  # no default: the plan fails unless the engine passes the scope
                f'variable "scope_{account}" {{\n  type = string\n'
                f'  description = "scope:{account}"\n}}\n'
            )
        for d in environment["definitions"]:
            name = ident(d["key"])
            body = dict(d["core"])
            if d["type"] == "database":
                variables.append(
                    f'variable "{name}__password" {{\n  type = string\n  sensitive = true\n}}\n'
                )
                inputs = f"merge({json.dumps(body)}, {{ password = var.{name}__password }})"
            else:
                inputs = json.dumps(body)
            main.append(
                f'resource "terraform_data" "{name}" {{\n'
                + (f"  input = {inputs}\n" if body or d["type"] == "database" else "")
                + "}\n"
            )
        for key, native in environment.get("imports", {}).items():
            imports.append(
                f'import {{\n  to = terraform_data.{ident(key)}\n  id = "{native}"\n}}\n'
            )
        files = {
            "main.tf": "\n".join(main) or "# empty\n",
            "variables.tf": "\n".join(variables) or "# none\n",
        }
        if imports:
            files["imports.tf"] = "\n".join(imports)
        return files

    def validate(self, definition: dict, defs: dict | None = None) -> list[dict]:
        if definition["core"].get("size") == "huge":
            return [{"field": "core.size", "message": "No such size."}]
        return []

    def from_live(self, resource: dict, detail: dict | None) -> dict:
        if resource["kind"] == "bucket":
            raise ValueError("not yet")
        return {"key": resource["name"], "type": "firewall", "provider": resource["provider"],
                "account_id": resource["account_id"], "region": resource["region"] or "",
                "core": dict(resource["facts"].get("core") or {}), "extras": {}, "links": []}  # fmt: skip

    def drift(self, definition: dict, live: dict) -> list[dict]:
        names = sorted(set(definition["core"]) | set(live["core"]))
        return [
            {"key": definition["key"], "field": f"core.{n}", "definition": definition["core"].get(n),
             "live": live["core"].get(n)}
            for n in names if definition["core"].get(n) != live["core"].get(n)
        ]  # fmt: skip


@pytest.fixture
async def build(infra):
    infra.hub.lend["az1"] = AZURE
    await infra.synced()
    infra.app.state.codegen = StandIn()
    infra.app.state.runs.tofu = TOFU
    infra.app.state.runs.extra_env = {
        "HTTPS_PROXY": "http://127.0.0.1:9",
        "HTTP_PROXY": "http://127.0.0.1:9",
    }
    return infra


def vm(key: str, **core) -> dict:
    return {"key": key, "type": "vm", "provider": "azure", "account_id": "az1", "region": "westeurope",
            "core": core, "extras": {}, "links": []}  # fmt: skip


async def new_env(client, name="dev") -> dict:
    answer = await client.post("/api/infra/environments",
                               json={"service": "shop", "name": name, "account_id": "az1", "region": "westeurope"})  # fmt: skip
    assert answer.status_code == 201, answer.text
    return answer.json()


async def define(client, env_id: str, definitions: list[dict]) -> dict:
    answer = await client.put(
        f"/api/infra/environments/{env_id}/definitions", json={"definitions": definitions}
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


async def ended(client, plan_id: str, until=("ready", "applied", "failed", "cancelled")) -> dict:
    for _ in range(1200):
        plan = (await client.get(f"/api/infra/plans/{plan_id}")).json()
        if plan["status"] in until:
            return plan
        await asyncio.sleep(0.1)
    raise AssertionError(f"plan stuck in {plan['status']}")


async def planned(client, env_id: str) -> dict:
    answer = await client.post(f"/api/infra/environments/{env_id}/plans")
    assert answer.status_code == 201, answer.text
    plan = await ended(client, answer.json()["id"])
    assert plan["status"] == "ready", plan
    return plan


async def applied(client, plan: dict, **body) -> dict:
    answer = await client.post(f"/api/infra/plans/{plan['id']}/apply", json=body)
    assert answer.status_code == 200, answer.text
    done = await ended(client, plan["id"], ("applied", "failed", "cancelled"))
    assert done["status"] == "applied", done
    return done


def actions(hub) -> list[tuple[str, str]]:
    return [(r["action"], r["outcome"]) for r in hub.audit]


async def test_plan_apply_and_one_run_per_environment(build):
    client = build.client
    env = await new_env(client)
    assert env["status"] == "new" and env["protected"] is False and env["managed"] is True
    answer = await define(client, env["id"], [vm("web", size="s")])
    assert answer["problems"] == [] and "terraform_data" in answer["code"]["main.tf"]

    first = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert first.status_code == 201 and first.json()["status"] == "planning"
    again = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "run_going"
    plan = await ended(client, first.json()["id"])
    assert plan["status"] == "ready", plan
    assert plan["changes"] == [{"key": "web", "type": "vm", "action": "create", "note": None,
                                "fields": [{"name": "id", "before": None, "after": "(known after apply)"},
                                               {"name": "input.size", "before": None, "after": "s"},
                                           {"name": "output", "before": None, "after": "(known after apply)"}]}]  # fmt: skip
    assert plan["destructive"] is False and plan["needs_name"] is False
    env = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert env["plan_id"] == plan["id"] and env["status"] == "plan_waiting"
    await define(client, env["id"], env["definitions"])  # an unchanged save keeps the plan
    assert (await client.get(f"/api/infra/plans/{plan['id']}")).json()["status"] == "ready"

    started = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert started.status_code == 200 and started.json()["status"] == "applying"
    second = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert second.status_code == 409 and second.json()["detail"]["code"] == "plan_not_ready"
    busy = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert busy.status_code == 409 and busy.json()["detail"]["code"] == "run_going"
    done = await ended(client, plan["id"], ("applied", "failed"))
    assert done["status"] == "applied", done
    output = (await client.get(f"/api/infra/plans/{plan['id']}/output")).json()
    assert output["done"] is True and any("Apply complete" in line for line in output["lines"])
    tail = (
        await client.get(f"/api/infra/plans/{plan['id']}/output", params={"after": output["next"]})
    ).json()
    assert tail["lines"] == []

    env = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert env["status"] == "in_sync" and env["last_apply_at"] and env["plan_id"] is None
    again = await planned(client, env["id"])
    assert again["changes"] == [
        {"key": "web", "type": "vm", "action": "none", "fields": [], "note": None}
    ]
    assert actions(build.hub) == [("infra_environment_add", "succeeded"), ("infra_plan", "succeeded"),
                                  ("infra_apply", "succeeded"), ("infra_plan", "succeeded")]  # fmt: skip


async def test_saving_a_starter_unchanged_keeps_its_plan_and_it_ends_in_sync(build):
    client = build.client
    env = await new_env(client)
    await define(client, env["id"], [vm("web", size="s")])
    async with build.app.state.sessionmaker() as session:  # as a starter stores it
        row = await session.get(Environment, env["id"])
        row.definitions = [{k: v for k, v in d.items() if k != "adopted_from"}
                           for d in row.definitions]  # fmt: skip
        await session.commit()
    plan = await planned(client, env["id"])
    await define(client, env["id"], [vm("web", size="s")])  # what the editor saves
    await applied(client, plan)
    env = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert env["status"] == "in_sync"


async def test_state_plan_file_and_secrets_are_encrypted_at_rest(build):
    client = build.client
    env = await new_env(client)
    db = {**vm("orders-db", size="s"), "type": "database"}
    await define(client, env["id"], [db])
    plan = await planned(client, env["id"])
    async with build.app.state.sessionmaker() as session:
        secret = await session.scalar(select(Secret))
        value = build.app.state.box.decrypt(secret.value).decode()
        stored = await session.get(Plan, plan["id"])
        assert stored.planfile and not stored.planfile.startswith(b"PK")
    text = json.dumps(plan)
    assert value not in text and "(sensitive value)" in text
    await applied(client, plan)
    output = (await client.get(f"/api/infra/plans/{plan['id']}/output")).json()
    assert value not in json.dumps(output)

    async with build.app.state.sessionmaker() as session:
        row = await session.get(Environment, env["id"])
        assert b"terraform_data" not in row.state
        state = json.loads(build.app.state.box.decrypt(row.state))
        assert state["resources"][0]["type"] == "terraform_data"
        assert (await session.get(Plan, plan["id"])).planfile is None
    folder = build.app.state.settings.data_dir
    for path in folder.glob("omnikrux.db*"):
        assert value.encode() not in path.read_bytes(), path.name

    env = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert env["secrets"] == [{"id": secret.id, "key": "orders-db", "name": "password"}]
    shown = await client.post(f"/api/infra/secrets/{secret.id}/reveal")
    assert shown.json() == {"value": value}
    reveal = build.hub.audit[-1]
    assert (reveal["action"], reveal["outcome"]) == ("secret_reveal", "succeeded")
    assert value not in json.dumps(build.hub.audit)


async def test_a_delete_waits_ten_minutes_and_can_be_cancelled(build):
    client = build.client
    env = await new_env(client, "prod")
    assert env["protected"] is True
    await define(client, env["id"], [vm("web", size="s")])
    await applied(client, await planned(client, env["id"]))
    await define(client, env["id"], [])
    plan = await planned(client, env["id"])
    assert plan["changes"][0]["action"] == "delete" and build.app.state.codegen.removed == ["web"]
    assert plan["destructive"] is True and plan["needs_name"] is True

    wrong = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={"confirm_name": "dev"})
    assert wrong.status_code == 422 and wrong.json()["detail"]["code"] == "confirm_name"
    waiting = await client.post(
        f"/api/infra/plans/{plan['id']}/apply", json={"confirm_name": "prod"}
    )
    assert waiting.status_code == 200, waiting.text
    assert waiting.json()["status"] == "waiting"
    assert waiting.json()["apply_at"] == "2026-12-07T10:10:00+00:00"
    busy = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert busy.status_code == 409 and busy.json()["detail"]["code"] == "run_going"
    env_now = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert env_now["status"] == "waiting_delete"  # a confirmed delete counts down, not a plan

    cancelled = await client.post(f"/api/infra/plans/{plan['id']}/cancel")
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    assert actions(build.hub)[-2:] == [("infra_apply", "ended"), ("infra_cancel", "succeeded")]
    async with build.app.state.sessionmaker() as session:
        state = json.loads(
            build.app.state.box.decrypt((await session.get(Environment, env["id"])).state)
        )
    assert state["resources"], "nothing was deleted"
    env_now = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert env_now["status"] == "changed", "the delete is saved but was not applied"
    await define(client, env["id"], [vm("web", size="s")])
    env_now = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert env_now["status"] == "in_sync"
    again = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={"confirm_name": "prod"})
    assert again.status_code == 409


async def test_a_delete_applies_once_the_wait_is_over(build):
    client = build.client
    env = await new_env(client)
    await define(client, env["id"], [vm("web", size="s")])
    await applied(client, await planned(client, env["id"]))
    async with build.app.state.sessionmaker() as session:  # the scan sees what it made
        held = json.loads(
            build.app.state.box.decrypt((await session.get(Environment, env["id"])).state)
        )
    (made,) = managed_ids(held)["web"]
    tags = {"service": "shop", "environment": "dev"}
    build.readers["azure"].resources = [found(f"/subs/sub/x/{made}", tags=tags)]
    await build.synced()
    async with build.app.state.sessionmaker() as session:
        assert await session.scalar(select(Group).where(Group.service == "shop"))
    await define(client, env["id"], [])
    plan = await planned(client, env["id"])
    waits = []

    async def no_wait(seconds):
        waits.append(seconds)

    build.app.state.sleep = no_wait
    await applied(client, plan)
    assert waits == [600.0]
    gone = await client.delete(f"/api/infra/environments/{env['id']}")
    assert gone.status_code == 204, gone.text
    async with build.app.state.sessionmaker() as session:  # destroyed: not offered to adopt
        assert await session.scalar(select(Resource)) is None
    assert (await client.get("/api/infra/environments")).json()["suggested"] == []


async def test_a_failed_apply_keeps_state_and_plans_again(build):
    client = build.client
    env = await new_env(client)
    await define(client, env["id"], [vm("web", size="s")])
    plan = await planned(client, env["id"])
    async with build.app.state.sessionmaker() as session:  # the state moved on since this plan
        (await session.get(Plan, plan["id"])).planfile = build.app.state.box.encrypt(b"not a plan")
        await session.commit()
    await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    failed = await ended(client, plan["id"], ("applied", "failed"))
    assert failed["status"] == "failed" and failed["error"]["message"]
    assert "Traceback" not in failed["error"]["message"]
    assert (await client.get(f"/api/infra/environments/{env['id']}")).json()["status"] == "failed"
    assert actions(build.hub)[-1] == ("infra_apply", "failed")
    await applied(client, await planned(client, env["id"]))


async def test_a_secret_the_cloud_quotes_is_hidden_on_the_plan(build):
    client = build.client
    build.app.state.runs.extra_env["LOGIN_TOKEN"] = "login-token-value"
    env = await new_env(client)
    await define(client, env["id"], [{**vm("data"), "type": "database"}])
    said = []

    async def init(run):
        pass

    async def plan(run, *_more):
        password = run.env["TF_VAR_data__password"]
        said.extend([password, run.env["LOGIN_TOKEN"]])
        run.on_line(f"refused {password} with {run.env['LOGIN_TOKEN']}")
        raise TofuFailed(f"Invalid value {password} for {run.env['LOGIN_TOKEN']}")

    with mock.patch.object(Run, "init", init), mock.patch.object(Run, "plan", plan):
        started = await client.post(f"/api/infra/environments/{env['id']}/plans")
        failed = await ended(client, started.json()["id"])
    output = (await client.get(f"/api/infra/plans/{failed['id']}/output")).json()
    assert failed["status"] == "failed"
    assert failed["error"]["message"] == "Invalid value (secret) for (secret)"
    assert "refused (secret) with (secret)" in output["lines"]
    for value in said:
        assert value not in json.dumps([failed, output])


def test_logins_kept_in_files_count_as_secrets_and_key_ids_do_not(tmp_path):
    (tmp_path / ".oci").mkdir()
    (tmp_path / ".oci" / "session_token").write_text("oci-session-token")
    (tmp_path / ".oci" / "session_key.pem").write_text("-----BEGIN KEY-----\nkey-body-line\n")
    (tmp_path / "az-token.json").write_text('{"token": "azure-access-token"}')
    env = {"OMNIKRUX_AZ_TOKEN": str(tmp_path / "az-token.json"), "OCI_AUTH": "SecurityToken",
           "AWS_ACCESS_KEY_ID": "AKIDENTIFIER", "AWS_SECRET_ACCESS_KEY": "aws-secret"}  # fmt: skip
    found = login_secrets(env, tmp_path)
    assert {"azure-access-token", "oci-session-token", "key-body-line", "aws-secret"} <= found
    assert "AKIDENTIFIER" not in found


async def test_refusals_say_why(build):
    client = build.client
    env = await new_env(client)
    answer = await define(
        client,
        env["id"],
        [vm("web", size="huge"), {**vm("db"), "links": [{"to": "net", "kind": "network"}]}],
    )
    assert {(p["key"], p["field"]) for p in answer["problems"]} == {
        ("web", "core.size"),
        ("db", "links"),
    }
    read = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert read["problems"] == answer["problems"]
    refused = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "invalid"

    async with build.app.state.sessionmaker() as session:
        from omnikrux.infra.models import Account

        session.add(Account(id="oc1", provider="oci", name="Oracle"))
        await session.commit()
    await define(client, env["id"], [{**vm("web"), "provider": "oci", "account_id": "oc1"}])
    started = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert started.json().get("detail", {}).get("code") != "not_yet"  # Oracle Cloud plans now

    bad = await client.put(f"/api/infra/environments/{env['id']}/definitions",
                           json={"definitions": [{**vm("Bad_Key")}]})  # fmt: skip
    assert bad.status_code == 422
    taken = await client.post("/api/infra/environments",
                              json={"service": "shop", "name": "dev", "account_id": "az1"})  # fmt: skip
    assert taken.status_code == 409 and taken.json()["detail"]["code"] == "name_taken"

    build.hub.audit_down = True
    await define(client, env["id"], [vm("web")])
    down = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert down.status_code == 503 and down.json()["detail"]["code"] == "audit_unavailable"
    build.hub.audit_down = False
    assert (await client.post(f"/api/infra/environments/{env['id']}/plans")).status_code == 201


async def test_protection_and_name_are_audited(build):
    client = build.client
    env = await new_env(client)
    answer = await client.patch(
        f"/api/infra/environments/{env['id']}", json={"protected": True, "name": "stage"}
    )
    assert answer.status_code == 200 and answer.json()["protected"] is True
    assert answer.json()["name"] == "stage"
    assert actions(build.hub)[-2:] == [
        ("infra_environment_change", "succeeded"),
        ("infra_protect", "succeeded"),
    ]


async def test_adopt_imports_and_ends_in_sync_then_drift(build):
    client = build.client
    tags = {"service": "shop", "env": "dev"}
    build.readers["azure"].resources = [
        found("/subs/sub/vms/web-1", tags=tags),
        found("/subs/sub/vms/legacy", tags=tags | {"managed-by": "terraform"}),
        found("/subs/sub/b/logs", kind="bucket", tags=tags),
    ]
    await build.synced()
    listed = (await client.get("/api/infra/environments")).json()
    assert {"service": "shop", "environment": "dev", "resources": 3} in listed["suggested"]

    look = await client.post("/api/infra/environments/adopt",
                             json={"service": "shop", "environment": "dev", "preview": True})  # fmt: skip
    assert look.status_code == 200, look.text
    seen = {r["name"]: (r["include"], r["pickable"], r["reason"]) for r in look.json()["resources"]}
    assert seen["web-1"] == (True, True, None)
    assert seen["legacy"][:2] == (False, True) and "Another tool" in seen["legacy"][2]
    assert seen["logs"] == (False, False, "not yet")
    assert not (await client.get("/api/infra/environments")).json()["environments"]
    assert not [a for a in actions(build.hub) if a[0] == "infra_adopt"]

    answer = await client.post(
        "/api/infra/environments/adopt", json={"service": "shop", "environment": "dev"}
    )
    assert answer.status_code == 201, answer.text
    body = answer.json()
    assert {s["name"] for s in body["skipped"]} == {"legacy", "logs"}
    assert [d["key"] for d in body["environment"]["definitions"]] == ["web-1"]
    assert "import {" in body["plan"]["code"]["imports.tf"]
    plan = await ended(client, body["plan"]["id"], ("applied", "failed"))
    assert plan["status"] == "applied" and plan["changes"][0]["action"] == "import"
    env = (await client.get(f"/api/infra/environments/{body['environment']['id']}")).json()
    assert env["status"] == "in_sync" and env["adopted_from"] == {
        "service": "shop",
        "environment": "dev",
    }
    assert actions(build.hub)[-2:] == [("infra_adopt", "succeeded"), ("infra_apply", "succeeded")]
    assert build.hub.audit[-1]["details"] == {"plan": plan["id"]}  # the change log can find it
    rows = (await client.get(f"/api/infra/environments/{env['id']}/history")).json()["items"]
    assert [(r["kind"], r["imported"], r["changed"]) for r in rows] == [
        ("apply", 1, 0),
        ("plan", 1, 0),
    ]
    listed = (await client.get("/api/infra/environments")).json()
    assert listed["suggested"] == []

    build.readers["azure"].resources = [
        found("/subs/sub/vms/web-1", tags=tags, facts={"core": {"size": "big"}})
    ]
    await build.synced()
    env = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert env["status"] == "drift"
    url = f"/api/infra/environments/{env['id']}"
    drift = (await client.get(f"{url}/drift")).json()
    assert drift["items"] == [
        {"key": "web-1", "field": "core.size", "definition": None, "live": "big"}
    ]
    back = await client.post(f"{url}/drift/web-1", json={"choice": "revert"})
    build.app.state.clock = lambda: NOW + timedelta(minutes=5)
    await applied(
        client, await ended(client, back.json()["plan"]["id"])
    )  # Put it back: the copy read before says nothing
    assert (await client.get(f"{url}/drift")).json()["items"] == []
    assert (await client.get(url)).json()["status"] == "in_sync"

    build.app.state.clock = lambda: NOW + timedelta(minutes=10)
    await build.synced()  # the cloud still says big
    async with build.app.state.sessionmaker() as session:  # as a check found it
        (await session.get(Environment, env["id"])).drift = {"status": "drifted", "noticed": True}
        await session.commit()
    assert (await client.get(url)).json()["status"] == "drift"
    kept = await client.post(f"{url}/drift/web-1", json={"choice": "keep"})
    assert kept.status_code == 200 and kept.json()["plan"] is None
    assert kept.json()["environment"]["definitions"][0]["core"] == {"size": "big"}
    assert kept.json()["environment"]["status"] == "in_sync"
    assert kept.json()["environment"]["drift"]["status"] == "in_sync"
    rows = (await client.get(f"{url}/history")).json()["items"]
    assert (rows[0]["kind"], rows[0]["message"]) == ("decision", "Kept the live value of web-1.")

    build.app.state.clock = lambda: NOW + timedelta(minutes=15)
    build.readers["azure"].resources = []  # deleted in the cloud
    await build.synced()
    assert (await client.get(f"{url}/drift")).json()["items"] == [
        {"key": "web-1", "field": None, "definition": None, "live": None, "missing": True}
    ]
    assert (await client.get(url)).json()["status"] == "drift"
    refused = await client.post(f"{url}/drift/web-1", json={"choice": "keep"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "missing"


async def adopted(build, tags) -> dict:
    build.readers["azure"].resources = [found("/subs/sub/vms/web-1", tags=tags)]
    await build.synced()
    body = {"service": tags["service"], "environment": tags["env"]}
    answer = await build.client.post("/api/infra/environments/adopt", json=body)
    assert answer.status_code == 201, answer.text
    plan = await ended(build.client, answer.json()["plan"]["id"], ("applied", "failed"))
    assert plan["status"] == "applied", plan
    url = f"/api/infra/environments/{answer.json()['environment']['id']}"
    return (await build.client.get(url)).json()


async def test_keep_writes_core_fields_in_place_so_the_next_save_passes(build):
    """The real drift names core fields `core.<name>`: Keep must not write them at the top."""
    tags = {"service": "shop", "env": "keep"}
    open_rule = {"direction": "in", "protocol": "tcp", "ports": "443", "peer": "0.0.0.0/0",
                 "action": "allow"}  # fmt: skip
    build.readers["azure"].resources = [
        found("/subs/sub/vms/web-1", tags=tags,
              facts={"core": {"rules": [open_rule], "size_gb": 20, "disk_type": ""}})
    ]  # fmt: skip
    await build.synced()
    body = {"service": "shop", "environment": "keep"}
    answer = await build.client.post("/api/infra/environments/adopt", json=body)
    assert answer.status_code == 201, answer.text
    plan = await ended(build.client, answer.json()["plan"]["id"])
    if plan["status"] == "ready":  # the import shows fields, so it waits for a person
        await applied(build.client, plan)
    env = answer.json()["environment"]
    assert env["definitions"][0]["core"]["size_gb"] == 20
    build.app.state.codegen.drift = codegen.drift
    ssh = open_rule | {"ports": "22"}
    build.app.state.clock = lambda: NOW + timedelta(minutes=5)
    build.readers["azure"].resources = [
        found("/subs/sub/vms/web-1", tags=tags,
              facts={"core": {"rules": [open_rule, ssh], "size_gb": 40, "disk_type": "gp3"}})
    ]  # fmt: skip
    await build.synced()
    url = f"/api/infra/environments/{env['id']}"
    items = (await build.client.get(f"{url}/drift")).json()["items"]
    assert sorted(i["field"] for i in items) == ["core.rules", "core.size_gb"]  # empty type: none
    kept = await build.client.post(f"{url}/drift/web-1", json={"choice": "keep"})
    assert kept.status_code == 200, kept.text
    block = kept.json()["environment"]["definitions"][0]
    assert block["core"]["rules"] == [open_rule, ssh] and block["core"]["size_gb"] == 40
    assert "rules" not in block and "size_gb" not in block
    saved = await build.client.put(f"{url}/definitions", json={"definitions": [block]})
    assert saved.status_code == 200, saved.text


async def test_a_plan_made_before_a_save_is_refused(build):
    env = await new_env(build.client, "old")
    await define(build.client, env["id"], [vm("web-1", size="a")])
    plan = await planned(build.client, env["id"])
    async with build.app.state.sessionmaker() as session:
        row = await session.get(Environment, env["id"])
        row.definitions = [vm("web-1", size="b")]  # saved while the plan was being made
        await session.commit()
    answer = await build.client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "changed"


async def test_the_list_asks_no_more_for_more_resources(build):
    async def queries(keys: list[str]) -> int:
        env = await new_env(build.client, f"n{len(keys)}")
        async with build.app.state.sessionmaker() as session:
            row = await session.get(Environment, env["id"])
            row.applied = row.definitions = [vm(k) | {"adopted_from": k} for k in keys]
            row.last_apply_at = NOW
            await session.commit()
        seen = []
        engine = build.app.state.sessionmaker.kw["bind"].sync_engine

        def count(*args):
            seen.append(1)

        event.listen(engine, "before_cursor_execute", count)
        try:
            answer = await build.client.get(f"/api/infra/environments/{env['id']}")
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert answer.status_code == 200, answer.text
        return len(seen)

    assert await queries(["a"]) == await queries(["b", "c", "d", "e", "f"])


async def test_stop_managing_forgets_an_adopted_environment_and_keeps_the_cloud(build):
    env = await adopted(build, {"service": "shop", "env": "dev"})
    assert env["stop_managing"] is True and env["removable"] is True
    async with build.app.state.sessionmaker() as session:
        plans = len(list(await session.scalars(select(Plan))))
    audits = len(build.hub.audit)
    gone = await build.client.delete(f"/api/infra/environments/{env['id']}")
    assert gone.status_code == 204, gone.text
    assert actions(build.hub)[audits:] == [("infra_environment_remove", "succeeded")]  # no apply
    assert "stop_managing" in json.dumps(build.hub.audit[audits])
    async with build.app.state.sessionmaker() as session:  # no destroy ran: its plans are forgotten
        assert plans and not list(await session.scalars(select(Plan)))
        resource = await session.scalar(select(Resource))
        assert resource is not None and resource.environment_id is None
        assert resource.ownership == "codable"
        assert await session.get(Environment, env["id"]) is None
    assert build.readers["azure"].resources  # the cloud is as it was


async def test_a_restart_fails_what_ran_and_waits_again_for_what_waited(build):
    env = await new_env(build.client)
    state = build.app.state
    now = state.clock()

    def row(status):
        return Plan(id=uuid.uuid4().hex, environment_id=env["id"], status=status, definitions=[],
                    code={}, changes=[], output=[], adopt=False, created_at=now,
                    apply_at=now + timedelta(minutes=5) if status == "waiting" else None)  # fmt: skip

    ran, waited = row("applying"), row("waiting")
    async with state.sessionmaker() as session:
        session.add_all([ran, waited])
        await session.commit()
    await state.runs.recover()
    got = (await build.client.get(f"/api/infra/plans/{ran.id}")).json()
    assert got["status"] == "failed" and got["error"]["code"] == "stopped"
    assert waited.id in state.runs.tasks and env["id"] in state.runs.busy


async def test_keep_on_an_import_plan_writes_the_cloud_values_and_plans_again(build):
    client = build.client
    env = await new_env(client)
    await define(client, env["id"], [vm("web", size="s")])
    state = build.app.state
    first = Plan(id=uuid.uuid4().hex, environment_id=env["id"], status="ready", definitions=[],
                 code={}, changes=[{"key": "web", "action": "import", "note": None,
                                    "fields": [{"name": "size", "before": "B2s", "after": "B1s"}]}],
                 output=[], adopt=True, live={"web": {"size": "B2s"}},
                 created_at=state.clock())  # fmt: skip
    async with state.sessionmaker() as session:
        session.add(first)
        await session.commit()
    url = f"/api/infra/environments/{env['id']}/drift/web"
    back = await client.post(url, json={"choice": "revert"})
    assert back.status_code == 409 and back.json()["detail"]["code"] == "apply_the_plan"
    kept = await client.post(url, json={"choice": "keep"})
    assert kept.status_code == 200, kept.text
    body = kept.json()
    assert body["environment"]["definitions"][0]["extras"] == {"size": "B2s"}
    assert body["plan"]["adopt"] is True and body["plan"]["id"] != first.id
    await ended(client, body["plan"]["id"])
    assert (await client.get(f"/api/infra/plans/{first.id}")).json()["status"] == "cancelled"
    gone = await client.post(
        f"/api/infra/environments/{env['id']}/drift/other", json={"choice": "keep"}
    )
    assert gone.status_code == 404


async def test_the_real_translator_writes_what_the_engine_reads(infra):
    """Without OpenTofu: the code the API answers names the secret and the scope to pass."""
    infra.hub.lend["az1"] = AZURE
    await infra.synced()
    env = await new_env(infra.client)
    db = {"key": "db", "type": "database", "provider": "azure", "account_id": "az1",
          "region": "westeurope", "links": [], "core": {"engine": "postgres", "version": "16",
          "size": "B_Standard_B1ms", "storage_gb": 50, "backups_days": 7, "public": True},
          "extras": {}}  # fmt: skip
    answer = await define(infra.client, env["id"], [db])
    assert answer["problems"] == [], answer["problems"]
    code = answer["code"]
    assert sensitive_variables(code) == ["db__password"]
    assert scope_variables(code) == {"scope_az1": "az1"}
    assert "= var.db__password" in code["main.tf"]  # a reference, never a value


STANDIN_CODE = 'resource "terraform_data" "web" {\n  input = "a"\n}\n'


async def code_env(build) -> tuple[dict, str]:
    """An environment as Write the code leaves it: code, a state and one resource in it."""
    build.readers["azure"].resources = [found("/subs/sub/vms/web-1")]
    await build.synced()
    env = await new_env(build.client)
    state = build.app.state
    async with state.sessionmaker() as session:
        resource = await session.scalar(select(Resource))
        (await session.get(Environment, env["id"])).code = {"compute.tf": "# written\n"}
        session.add(SplitState(id="s1", account_id="az1", name="shop/dev", kind="service",
                               environment_id=env["id"], created_at=state.clock()))  # fmt: skip
        session.add(SplitMember(resource_id=resource.id, account_id="az1", state_id="s1",
                                type=resource.type, why="tags", status="in_code",
                                address="x.web_1"))  # fmt: skip
        await session.commit()
        return env, resource.id


async def ready_plan(build, env_id: str, changes: list) -> str:
    plan = Plan(id=uuid.uuid4().hex, environment_id=env_id, status="ready", definitions=[],
                code={}, changes=changes, output=[], adopt=False,
                created_at=build.app.state.clock())  # fmt: skip
    async with build.app.state.sessionmaker() as session:
        session.add(plan)
        await session.commit()
    return plan.id


async def test_code_from_the_cloud_is_shown_goes_out_of_date_and_can_be_forgotten(build):
    env, resource_id = await code_env(build)
    url = f"/api/infra/environments/{env['id']}"
    got = (await build.client.get(url)).json()
    assert got["status"] == "in_code" and got["from_cloud"] and got["removable"]
    assert (got["resource_count"], got["needs_you"], got["gone"]) == (1, 0, 0)
    assert got["code"] == {"compute.tf": "# written\n"}
    assert [(r["id"], r["address"], r["status"]) for r in got["resources"]] == [
        (resource_id, "x.web_1", "in_code")
    ]

    plan_id = await ready_plan(build, env["id"], [{"key": "web-1", "action": "none"}])
    got = (await build.client.get(url)).json()
    assert (got["status"], got["plan_id"]) == ("in_code", plan_id)

    build.readers["azure"].resources = []
    await build.synced()
    got = (await build.client.get(url)).json()
    assert (got["status"], got["gone"], got["plan_id"]) == ("drift", 1, plan_id)

    async with build.app.state.sessionmaker() as session:  # it holds resources in its state
        held = {"resources": [{"mode": "managed", "type": "x", "name": "web_1",
                               "instances": [{"attributes": {"id": "1"}}]}]}  # fmt: skip
        (await session.get(Environment, env["id"])).state = build.app.state.box.encrypt(
            json.dumps(held).encode()
        )
        await session.commit()
    assert (await build.client.delete(url)).status_code == 204
    async with build.app.state.sessionmaker() as session:
        member = await session.get(SplitMember, resource_id)
        assert (member.status, member.address) == ("not_yet", None)
        assert (await session.get(SplitState, "s1")).environment_id is None


async def test_a_check_of_code_from_the_cloud_that_finds_a_change_is_drift(build):
    env, _ = await code_env(build)
    build.hub.lend["az1"] = {
        "token": "t",
        "subscription_id": "sub",
        "tenant_id": "ten",
    }  # its own cloud
    async with build.app.state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).code = {"main.tf": STANDIN_CODE}
        await session.commit()
    await planned(build.client, env["id"])  # Check against the cloud
    got = (await build.client.get(f"/api/infra/environments/{env['id']}")).json()
    assert got["status"] == "drift" and got["drift"]["status"] == "drifted"
    assert got["drift"]["noticed"] and not build.hub.notices  # the user is looking at it


async def test_names_regions_and_a_second_plan_during_an_apply_are_refused(build):
    client = build.client
    for body in ({"service": "../Bad Svc!", "name": "dev"}, {"service": "shop", "name": "A b"}):
        answer = await client.post("/api/infra/environments", json=body | {"account_id": "az1"})
        assert answer.status_code == 422
    async with build.app.state.sessionmaker() as session:
        (await session.get(Account, "az1")).regions = [{"region": "westeurope", "enabled": True}]
        await session.commit()
    answer = await client.post("/api/infra/environments", json={
        "service": "shop", "name": "dev", "account_id": "az1", "region": "mars-1"})  # fmt: skip
    assert answer.json()["detail"]["message"] == "This account has no region mars-1."

    env = await new_env(client)
    plan_id = await ready_plan(build, env["id"], [])
    async with build.app.state.sessionmaker() as session:
        (await session.get(Plan, plan_id)).status = "applying"
        await session.commit()
    build.app.state.runs.claim(env["id"])
    refused = await client.post(f"/api/infra/environments/{env['id']}/plans")
    assert refused.json()["detail"]["message"].startswith("An apply is running.")
    build.app.state.runs.release(env["id"])


async def test_its_own_resources_are_not_suggested_and_removal_brings_the_group_back(build):
    client = build.client
    build.readers["azure"].resources = [
        found("/subs/sub/vms/web-1", tags={"service": "shop", "env": "dev"})
    ]
    await build.synced()
    env = await new_env(client)
    assert (await client.get("/api/infra/environments")).json()["suggested"] == []
    async with build.app.state.sessionmaker() as session:
        (await session.get(Group, ("shop", "dev"))).status = "adopted"
        (await session.get(Environment, env["id"])).adopted_from = {
            "service": "shop",
            "environment": "dev",
        }
        await session.commit()
    assert (await client.delete(f"/api/infra/environments/{env['id']}")).status_code == 204
    suggested = (await client.get("/api/infra/environments")).json()["suggested"]
    assert [(g["service"], g["environment"]) for g in suggested] == [("shop", "dev")]


async def test_adopt_reads_unopened_resources_and_fills_the_definition(infra):
    """The real translator on a detail saved the way the app saves it."""
    await infra.synced()
    tags = {"service": "shop", "env": "dev"}
    path = "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Compute"
    infra.readers["azure"].resources = [
        replace(found(f"{path}/disks/data", kind="disk", tags=tags),
                type="microsoft.compute/disks"),
        replace(found(f"{path}/virtualMachines/old", tags=tags),
                type="microsoft.compute/virtualmachines"),
    ]  # fmt: skip
    infra.readers["azure"].detail_answer = Detail([("Size (GiB)", "32"), ("SKU", "Premium_LRS")])
    await infra.synced()
    body = {"service": "shop", "environment": "dev", "preview": True}
    look = await infra.client.post("/api/infra/environments/adopt", json=body)
    assert look.status_code == 200, look.text
    seen = {r["name"]: (r["include"], r["reason"]) for r in look.json()["resources"]}
    assert seen["data"] == (True, None)
    assert seen["old"] == (
        False,
        "OmniKrux could not read its size. Use Split and Write the code for this one.",
    )
    async with infra.app.state.sessionmaker() as session:
        request = SimpleNamespace(app=infra.app)
        row = await session.scalar(select(Resource).where(Resource.name == "data"))
        definition = await live_definition(request, session, row)
    assert definition["core"] == {"size_gb": 32, "disk_type": "Premium_LRS"}


async def test_a_destroy_forgets_its_arn_only(build):
    """An EKS cluster's id is its bare name: other ARNs ending in that name stay."""
    gone = "arn:aws:eks:eu-west-1:1:cluster/prod"
    kept = ("arn:aws:iam::1:role/prod", "arn:aws:eks:us-east-1:1:cluster/prod")
    held = {"resources": [{"mode": "managed", "type": "aws_eks_cluster", "name": "prod",
                           "instances": [{"attributes": {"id": "prod", "arn": gone}}]}]}  # fmt: skip
    async with build.app.state.sessionmaker() as session:
        for native in (gone, *kept):
            session.add(Resource(id=native, account_id="aws1", provider="aws", native_id=native,
                                 name="prod", type="eks:cluster", scope="1", first_seen=NOW,
                                 last_seen=NOW))  # fmt: skip
        environment = SimpleNamespace(state=None, last_apply_at=NOW)
        owners = {"prod": ("aws1", "aws")}
        await _forget_destroyed(session, json.dumps(held).encode(), environment, owners, None)
        assert sorted(await session.scalars(select(Resource.id))) == sorted(kept)


async def test_a_plan_applies_while_the_price_list_is_down(build):
    client, lists = build.client, Lists()
    lists.down = True
    build.app.state.http.json = lists.json
    env = await new_env(client)
    await define(client, env["id"], [vm("web", size="Standard_B2s")])
    plan = await planned(client, env["id"])
    cost = (await client.get(f"/api/infra/plans/{plan['id']}/cost")).json()["cost"]
    assert cost["monthly_usd"] is None
    assert cost["reason"] == "the price list could not be reached"
    await applied(client, plan)


async def test_disks_stored_without_a_place_keep_theirs_and_a_browser_cannot_set_one(build):
    client = build.client
    env = await new_env(client)

    def disk(key, **extras):
        return vm(key) | {"type": "disk", "provider": "proxmox", "extras": extras,
                          "links": [{"to": "web", "kind": "attach"}]}  # fmt: skip

    machine = vm("web") | {"provider": "proxmox"}
    old = [machine, disk("b"), disk("data")]
    async with build.app.state.sessionmaker() as session:
        row = await session.get(Environment, env["id"])
        row.definitions, row.applied = old, old
        await session.commit()
    before = (await client.get(f"/api/infra/environments/{env['id']}")).json()

    saved = await define(client, env["id"], [machine, disk("data", _slot=1)])
    stored = (await client.get(f"/api/infra/environments/{env['id']}")).json()
    assert stored["definitions"][1]["extras"] == {}  # the place is the server's own
    async with build.app.state.sessionmaker() as session:
        row = await session.get(Environment, env["id"])
        assert row.definitions[1]["extras"] == {"_slot": 2}
    assert saved["version"] == definitions_version([machine, disk("data")])
    assert saved["version"] != before["version"]


async def test_a_plan_from_before_disks_kept_their_places_is_not_applied(build):
    client = build.client
    env = await new_env(client)
    await define(client, env["id"], [vm("web", size="s")])
    plan = await planned(client, env["id"])
    old = vm("data") | {"type": "disk", "links": [{"to": "web", "kind": "attach"}]}
    async with build.app.state.sessionmaker() as session:
        row = await session.get(Plan, plan["id"])
        row.definitions = [*row.definitions, old]
        saved = await session.get(Environment, env["id"])
        saved.definitions = [*saved.definitions, old]
        await session.commit()
    answer = await client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert answer.status_code == 200, answer.text
    done = await ended(client, plan["id"], ("applied", "failed"))
    assert done["status"] == "failed" and done["error"]["code"] == "old_plan", done


def test_the_state_says_where_an_attached_disk_is():
    def one(kind, name, **attributes):
        return {"type": kind, "name": name, "instances": [{"attributes": attributes}]}

    state = {"resources": [
        one("aws_volume_attachment", "data", device_name="/dev/sdg"),
        one("azurerm_virtual_machine_data_disk_attachment", "logs", lun=0),
        one("aws_instance", "vm"),
    ]}  # fmt: skip
    assert attached_places(state) == {"data": 2, "logs": 1}
