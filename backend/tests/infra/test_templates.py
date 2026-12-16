"""Templates and starters: the pure instantiate first, then the routes on the stand-in translator,
then every starter on every cloud through real `tofu validate`."""

import asyncio
import os
import shutil

import pytest
from sqlalchemy import select

from omnikrux.infra import codegen, templates
from omnikrux.infra.models import Template
from tests.infra.test_environments import (  # noqa: F401  (build is a fixture)
    build,
    define,
    ended,
    new_env,
    vm,
)

needs_tofu = pytest.mark.skipif(
    shutil.which(os.environ.get("OMNIKRUX_TOFU") or "tofu") is None, reason="no OpenTofu"
)
AZURE = {"account_id": "az1", "provider": "azure", "region": "northeurope"}
PICKS = {"image": "Canonical:ubuntu-24_04-lts:server:latest", "extras": "x", "domain": "a.test",
         "domains": "www.a.test",
         "key_vault_id": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/g/providers/Microsoft.KeyVault/vaults/v",
         "delegated_subnet_id": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/g/providers/Microsoft.Network/virtualNetworks/n/subnets/s",
         "private_dns_zone_id": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/g/providers/Microsoft.Network/privateDnsZones/p.postgres.database.azure.com"}  # fmt: skip


def fill(definitions, rows):
    """The values a user would type for what is still missing."""
    picks = PICKS | ({"image": "ami-12345678"} if definitions[0]["provider"] == "aws" else {})
    return {f"{r['key']}:{r['path']}": picks.get(r["path"].rsplit(".", 1)[-1], "x")
            for r in rows if r["missing"]}  # fmt: skip


def test_every_starter_has_four_clouds_and_each_asks_only_for_what_it_lacks():
    assert len(templates.starters()) == 16
    for item in templates.starters():
        definitions, params, _ = templates.starter(item["id"])
        target = {"account_id": "a1", "provider": item["cloud"], "region": "r1"}
        made, rows = templates.instantiate(definitions, params, target, {})
        assert {d["region"] for d in made.definitions} == {"r1"}
        assert all(d["account_id"] == "a1" for d in made.definitions)
        values = fill(made.definitions, rows)
        made, rows = templates.instantiate(definitions, params, target, values)
        assert not [r for r in rows if r["missing"]], item["id"]
        problems = [p for d in made.definitions for p in codegen.validate(
            d, {x["key"]: x for x in made.definitions})]  # fmt: skip
        assert problems == [], (item["id"], problems)
    assert templates.starter("nope/aws") is None and templates.starter("web-service/x") is None


def test_parameters_are_the_only_values_a_use_can_set_and_a_prefix_follows_the_links():
    definitions, params, _ = templates.starter("web-service/azure")
    target = {"account_id": "a1", "provider": "azure", "region": "northeurope"}
    values = {"web:core.size": "Standard_B2s", "web:core.disk_gb": "64", "web:core.public_ip": False,
              "web:extras.admin": "x"}  # fmt: skip
    made, rows = templates.instantiate(definitions, params, target, values, "shop")
    web = next(d for d in made.definitions if d["key"] == "shop-web")
    assert web["core"]["size"] == "Standard_B2s" and web["core"]["disk_gb"] == 64
    assert web["core"]["public_ip"] is True and "admin" not in web["extras"]
    assert {lk["to"] for lk in web["links"]} == {"shop-net", "shop-web-fw"}
    assert not [r for r in rows if r["missing"]]


def test_a_template_of_another_cloud_asks_for_the_picks_a_move_needs():
    definitions, params, _ = templates.starter("postgres/aws")
    target = {"account_id": "a1", "provider": "azure", "region": "westeurope"}
    made, rows = templates.instantiate(definitions, params, target, {})
    assert {r["path"] for r in rows if r["missing"]} == {
        "extras.delegated_subnet_id", "extras.private_dns_zone_id"}  # fmt: skip
    assert next(d for d in made.definitions if d["type"] == "database")["core"]["size"] == (
        "B_Standard_B1ms")  # fmt: skip


@needs_tofu
async def test_save_as_template_use_it_elsewhere_and_delete_it(build):  # noqa: F811
    client = build.client
    env = await new_env(client, "prod")
    await define(client, env["id"], [vm("web", size="Standard_B2s", image="img", disk_gb=40)])
    form = (await client.get(f"/api/infra/environments/{env['id']}/template")).json()
    assert {f["path"] for f in form["fields"]} >= {"core.size", "core.image", "core.disk_gb"}
    one = {"name": " Web  ", "description": "d", "params": [{"key": "web", "path": "core.size"}]}
    bad = await client.post(f"/api/infra/environments/{env['id']}/template",
                            json=one | {"params": [{"key": "web", "path": "extras.x"}]})  # fmt: skip
    assert bad.status_code == 422
    blank = await client.post(
        f"/api/infra/environments/{env['id']}/template", json=one | {"name": "  "}
    )
    assert blank.status_code == 422
    saved = await client.post(f"/api/infra/environments/{env['id']}/template", json=one)
    assert saved.status_code == 201, saved.text
    tid = saved.json()["template"]["id"]
    again = await client.post(f"/api/infra/environments/{env['id']}/template", json=one)
    assert again.status_code == 409
    listed = (await client.get("/api/infra/templates")).json()
    assert [t["name"] for t in listed["templates"]] == ["Web"] and len(listed["starters"]) == 16

    use = {"template_id": tid, "service": "shop", "name": "staging", "account_id": "az1",
           "region": "northeurope", "values": {"web:core.size": "Standard_B1ms"}}  # fmt: skip
    peek = (await client.post("/api/infra/templates/use/preview", json=use)).json()
    assert [r["path"] for r in peek["rows"]] == ["core.size"] and peek["problems"] == []
    taken = await client.post("/api/infra/templates/use", json=use | {"name": "prod"})
    assert taken.status_code == 409
    made = await client.post("/api/infra/templates/use", json=use)
    assert made.status_code == 201, made.text
    new = made.json()["environment"]
    assert (new["name"], new["region"]) == ("staging", "northeurope")
    assert new["definitions"][0]["core"]["size"] == "Standard_B1ms"
    plan = await ended(client, made.json()["plan"]["id"])
    assert {c["action"] for c in plan["changes"]} == {"create"}
    kinds = {r["action"] for r in build.hub.audit}
    assert {"infra_template_save", "infra_environment_add"} <= kinds

    assert (await client.delete(f"/api/infra/templates/{tid}")).status_code == 204
    assert (await client.delete(f"/api/infra/templates/{tid}")).status_code == 404
    assert "infra_template_remove" in {r["action"] for r in build.hub.audit}
    async with build.app.state.sessionmaker() as session:
        assert (await session.scalars(select(Template))).all() == []


async def test_a_starter_asks_for_what_is_missing_and_nothing_is_made_until_it_is_given(build):  # noqa: F811
    client = build.client
    use = {"template_id": "static-site/azure", "service": "site", "name": "dev",
           "account_id": "az1", "region": "northeurope"}  # fmt: skip
    peek = (await client.post("/api/infra/templates/use/preview", json=use)).json()
    # the certificate and zone never start with a made-up domain
    assert {r["path"] for r in peek["rows"] if r["missing"]} == {
        "extras.key_vault_id",
        "core.domains",
        "core.domain",
    }
    refused = await client.post("/api/infra/templates/use", json=use)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "pick_needed"
    assert (await client.get("/api/infra/environments")).json()["environments"] == []


@needs_tofu
@pytest.mark.parametrize("cloud", templates.CLOUDS)
@pytest.mark.parametrize("starter", templates.STARTERS)
async def test_every_starter_renders_valid_code_on_every_cloud(starter, cloud, tmp_path):
    from tests.infra.test_real_validate import validate

    definitions, params, _ = templates.starter(f"{starter}/{cloud}")
    target = {"account_id": "a1", "provider": cloud, "region": templates._C[cloud][0]}
    _, rows = templates.instantiate(definitions, params, target, {})
    made, _ = templates.instantiate(definitions, params, target, fill(definitions, rows))
    files = codegen.render({"service": "s", "name": "e", "definitions": made.definitions})
    await asyncio.to_thread(validate, files, tmp_path / "starter")


async def test_a_prefix_must_make_valid_resource_names(build):  # noqa: F811
    client = build.client
    use = {"template_id": "postgres/azure", "service": "site", "name": "dev",
           "account_id": "az1", "region": "northeurope"}  # fmt: skip
    assert (
        await client.post("/api/infra/templates/use/preview", json=use | {"prefix": "1a"})
    ).status_code == 422
    assert (
        await client.post("/api/infra/templates/use/preview", json=use | {"prefix": "a--b"})
    ).status_code == 422
