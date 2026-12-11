"""Copy, rebuild and move: the pure `clone` first, then the routes on the stand-in translator
(real OpenTofu runs of `terraform_data` only, so skipped when OpenTofu is not installed)."""

import os
import shutil
from datetime import timedelta

import pytest
from sqlalchemy import select

from omnikrux.infra.models import Environment, Secret
from omnikrux.infra.replicate import convert, map_size
from tests.infra.conftest import NOW
from tests.infra.test_environments import (  # noqa: F401  (build is a fixture)
    applied,
    build,
    define,
    ended,
    new_env,
    planned,
    vm,
)

AWS = {"account_id": "aws1", "provider": "aws", "region": "eu-west-1"}


def aws_web(**core):
    return {"key": "web", "type": "vm", "provider": "aws", "account_id": "a", "region": "us-east-1",
            "core": {"size": "t3.medium", "image": "ami-1", "disk_gb": 40} | core,
            "extras": {"monitoring": True}, "links": [], "adopted_from": "r1"}  # fmt: skip


def test_sizes_map_to_the_nearest_and_unknown_has_none():
    assert map_size("vm", "t3.medium", "aws", "azure") == "Standard_B2s"
    assert map_size("vm", "Standard_B2s", "azure", "hetzner") == "cx32"
    assert map_size("database", "db.t3.small", "aws", "gcp") == "db-g1-small"
    assert map_size("vm", "x1e.32xlarge", "aws", "azure") is None


def test_move_aws_to_azure_maps_sizes_and_lists_what_stays_behind():
    net = {"key": "net", "type": "network", "provider": "aws", "account_id": "a",
           "region": "us-east-1", "extras": {},
           "core": {"cidr": "10.0.0.0/16", "subnets": [{"name": "a", "cidr": "10.0.1.0/24", "zone": "us-east-1a"}]},
           "links": []}  # fmt: skip
    target = {"account_id": "az", "provider": "azure", "region": "westeurope"}
    result = convert([aws_web(), net], target)
    web = result.definitions[0]
    assert (web["provider"], web["region"], web["account_id"]) == ("azure", "westeurope", "az")
    assert web["core"]["size"] == "Standard_B2s" and "image" not in web["core"]
    assert web["extras"] == {} and "adopted_from" not in web
    assert [f["label"] for f in result.unresolved] == ["Image"]
    what = {n["what"] for n in result.not_carried}
    assert any(w.startswith("native settings") for w in what) and "subnet zones" in what
    assert "zone" not in result.definitions[1]["core"]["subnets"][0]


def test_no_equivalent_size_must_be_picked_and_a_pick_resolves_it():
    target = {"account_id": "az", "provider": "azure", "region": "westeurope"}
    odd = aws_web(size="x1e.32xlarge")
    first = convert([odd], target)
    assert {f["path"] for f in first.unresolved} == {"size", "image"}
    picked = convert(
        [odd], target, {"web": {"size": "Standard_D4s_v5", "image": "Canonical:u:s:latest"}}
    )
    assert picked.unresolved == [] and picked.definitions[0]["core"]["size"] == "Standard_D4s_v5"


def test_same_cloud_other_region_keeps_sizes_and_asks_for_an_aws_image():
    result = convert([aws_web()], AWS)
    assert result.definitions[0]["region"] == "eu-west-1"
    assert result.definitions[0]["core"]["size"] == "t3.medium"
    assert [f["path"] for f in result.unresolved] == ["image"]
    azure = {"key": "v", "type": "vm", "provider": "azure", "account_id": "a", "region": "westeurope",
             "core": {"size": "Standard_B2s", "image": "i"}, "extras": {"tags": {"a": "b"}}, "links": []}  # fmt: skip
    kept = convert([azure], {"account_id": "b", "provider": "azure", "region": "northeurope"})
    assert kept.unresolved == [] and kept.definitions[0]["extras"] == {"tags": {"a": "b"}}


def test_hetzner_has_no_database_and_links_to_it_are_cut():
    db = {"key": "db", "type": "database", "provider": "aws", "account_id": "a", "region": "r",
          "core": {"engine": "postgres", "version": "16", "size": "db.t3.micro", "storage_gb": 20},
          "extras": {}, "links": []}  # fmt: skip
    web = aws_web() | {
        "adopted_from": None,
        "extras": {},
        "links": [{"to": "db", "kind": "target"}],
    }
    made = convert([db, web], {"account_id": "h", "provider": "hetzner", "region": "nbg1"})
    done, left = made.definitions, made.not_carried
    assert [d["key"] for d in done] == ["web"] and done[0]["links"] == []
    assert left[0]["key"] == "db" and "no database" in left[0]["reason"]


def test_several_clouds_need_a_target_among_them():
    other = aws_web() | {"provider": "gcp"}
    with pytest.raises(ValueError):
        convert([aws_web(), other], {"account_id": "x", "provider": "oci", "region": "r"})


needs_tofu = pytest.mark.skipif(
    shutil.which(os.environ.get("OMNIKRUX_TOFU") or "tofu") is None, reason="no OpenTofu"
)


async def made(client, env_id, **more):
    body = {"name": "staging", "account_id": "az1", "region": "northeurope"} | more
    return await client.post(f"/api/infra/environments/{env_id}/copy", json=body)


@needs_tofu
async def test_copy_makes_a_new_environment_with_a_plan_of_creates(build):  # noqa: F811
    client = build.client
    env = await new_env(client, "prod")
    await define(client, env["id"], [vm("web", size="Standard_B2s", image="img"),
                                     {"key": "db", "type": "database", "provider": "azure",
                                      "account_id": "az1", "region": "westeurope",
                                      "core": {"engine": "postgres", "version": "16", "size": "B_Standard_B1ms", "storage_gb": 20},
                                      "extras": {}, "links": []}])  # fmt: skip
    await applied(client, await planned(client, env["id"]))
    async with build.app.state.sessionmaker() as session:
        before = len((await session.scalars(select(Secret))).all())

    clash = await made(client, env["id"], name="prod")
    assert clash.status_code == 409 and clash.json()["detail"]["message"] == (
        "An environment named prod already exists."
    )
    peek = await client.post(
        f"/api/infra/environments/{env['id']}/copy/preview",
        json={"name": "staging", "account_id": "az1", "region": "northeurope"},
    )
    assert peek.status_code == 200 and peek.json()["unresolved"] == []

    answer = await made(client, env["id"])
    assert answer.status_code == 201, answer.text
    body = answer.json()
    new = body["environment"]
    assert (new["name"], new["region"], new["protected"]) == ("staging", "northeurope", False)
    assert {d["region"] for d in new["definitions"]} == {"northeurope"}
    plan = await ended(client, body["plan"]["id"])
    assert plan["status"] == "ready" and {c["action"] for c in plan["changes"]} == {"create"}
    async with build.app.state.sessionmaker() as session:
        secrets = (await session.scalars(select(Secret))).all()
        assert len(secrets) == before + 1 and {s.environment_id for s in secrets} >= {new["id"]}
        source = await session.get(Environment, env["id"])
        assert {d["region"] for d in source.definitions} == {"westeurope"}


@needs_tofu
async def test_copy_refuses_a_failing_account_and_missing_picks_before_making_anything(build):  # noqa: F811
    client = build.client
    env = await new_env(client)
    await define(client, env["id"], [vm("web", size="Standard_B2s", image="i")])
    build.hub.accounts.append({"id": "aws1", "provider": "aws", "name": "Main", "scope": "s"})
    await build.synced()
    cross = await made(client, env["id"], account_id="aws1", region="eu-west-1")
    assert cross.status_code == 422 and cross.json()["detail"]["code"] == "pick_needed"
    gone = await made(client, env["id"], account_id="nope")
    assert gone.status_code == 404
    listed = (await client.get("/api/infra/environments")).json()["environments"]
    assert [e["name"] for e in listed] == ["dev"]
    where = f"/api/infra/environments/{env['id']}/rebuild/preview"
    elsewhere = await client.post(where, json={"region": "northeurope"})
    assert elsewhere.status_code == 200 and elsewhere.json()["unresolved"] == []


@needs_tofu
async def test_gone_resources_offer_rebuild_and_remove_the_state(build):  # noqa: F811
    client = build.client
    env = await new_env(client)
    url = f"/api/infra/environments/{env['id']}"
    web = vm("web-1", size="Standard_B2s", image="i")
    await define(client, env["id"], [web])
    plan = await applied(client, await planned(client, env["id"]))
    assert plan["status"] == "applied"
    nothing = await client.post(f"{url}/rebuild", json={})
    assert nothing.status_code == 409 and nothing.json()["detail"]["code"] == "nothing_gone"
    alive = await client.post(f"{url}/rebuild", json={"region": "northeurope"})
    assert alive.status_code == 409  # a move is not for what still runs

    build.app.state.clock = lambda: NOW + timedelta(minutes=15)
    build.readers["azure"].resources = []
    await build.synced()
    got = (await client.get(url)).json()
    assert got["vanished"] == ["web-1"] and got["all_vanished"] and got["removable"]
    rebuilt = await client.post(f"{url}/rebuild", json={})
    assert rebuilt.status_code == 201, rebuilt.text
    plan = await ended(client, rebuilt.json()["plan"]["id"])
    assert {c["action"] for c in plan["changes"]} == {"create"}
    cancel = await client.post(f"/api/infra/plans/{plan['id']}/cancel")
    assert cancel.status_code == 200
    assert (await client.delete(url)).status_code == 204  # Remove the state


@needs_tofu
async def test_a_region_the_scan_failed_on_is_unknown_not_gone(build):  # noqa: F811
    client = build.client
    env = await new_env(client)
    url = f"/api/infra/environments/{env['id']}"
    north = vm("web-2", size="Standard_B2s", image="i") | {"region": "northeurope"}
    await define(client, env["id"], [vm("web-1", size="Standard_B2s", image="i"), north])
    assert (await applied(client, await planned(client, env["id"])))["status"] == "applied"

    build.app.state.clock = lambda: NOW + timedelta(minutes=15)
    build.readers["azure"].resources = []
    build.readers["azure"].coverage = [{"service": "vm", "region": "northeurope",
                                        "status": "failed", "count": 0, "action": None,
                                        "message": "timed out"}]  # fmt: skip
    await build.synced()
    got = (await client.get(url)).json()
    assert got["vanished"] == ["web-1"] and not got["all_vanished"] and not got["removable"]
    moved = await client.post(f"{url}/rebuild", json={"region": "swedencentral"})
    assert moved.status_code == 409 and moved.json()["detail"]["code"] == "still_there"
    assert "northeurope" in moved.json()["detail"]["message"]
    after = (await client.get(url)).json()
    assert after["last_apply_at"] is not None  # nothing was forgotten


def test_a_move_to_digitalocean_maps_sizes_and_drops_what_it_sets_itself():
    made = convert(
        [aws_web(disk_gb=40, public_ip=False)],
        {"provider": "digitalocean", "account_id": "do1", "region": "fra1"},
    )
    web = made.definitions[0]
    assert web["core"]["size"] == "s-2vcpu-4gb" and "disk_gb" not in web["core"]
    assert "public_ip" not in web["core"] and web["region"] == "fra1"
    assert {"system disk"} <= {n["what"] for n in made.not_carried}
