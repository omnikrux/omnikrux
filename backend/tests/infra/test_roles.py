"""Cloud's role table, and what a caller with only environment grants may see and do."""

from datetime import timedelta

import pytest_asyncio
from fastapi.routing import APIRoute
from sqlalchemy import select, update

from omnikrux.infra import api_v1, assistant_plan, code_edit, debug, roles
from omnikrux.infra.models import Account, Drift, Environment, Plan, Resource
from omnikrux.infra.routes import router

from .conftest import NOW, found, signed_in

WEB, DB = "/subs/sub/vms/web-stage", "/subs/sub/vms/db-prod"


def all_routes() -> set[tuple[str, str]]:
    """(method, path under /api/infra) of every Cloud route, subrouters and v1 (as `path_of` sees it) included."""

    def walk(routes, prefix=""):
        for route in routes:
            if isinstance(route, APIRoute):
                yield from (
                    (m, (prefix + route.path).removeprefix("/api/infra").removeprefix("/v1"))
                    for m in route.methods
                )
            else:
                yield from walk(route.original_router.routes, prefix)

    return set(
        walk(
            [
                *router.routes,
                *debug.router.routes,
                *api_v1.router.routes,
                *assistant_plan.router.routes,
            ]
        )
    )


def test_the_tables_name_only_real_routes():
    real = all_routes()
    for listed, methods in (
        (roles.SCOPED_READS, {"GET"}),
        (roles.VIEWER_WRITES, {"POST"}),
        (roles.OPERATOR_WRITES, {"POST", "PUT", "PATCH", "DELETE"}),
    ):
        assert {p for p in listed if not any((m, p) in real for m in methods)} == set()


def test_settings_and_state_backends_are_the_admins():
    for method, path in (
        ("PUT", "/drift/settings"),
        ("PUT", "/accounts/{account_id}/logins"),
        ("POST", "/accounts/{account_id}/state-bucket/plan"),
        ("POST", "/environments/{environment_id}/place/plan"),
        ("POST", "/place-moves/{move_id}/apply"),
    ):
        assert roles.role_for(method, path) == "admin"


@pytest_asyncio.fixture
async def two(infra):
    """A staging and a prod environment, each with one VM."""
    infra.readers["azure"].resources = [found(WEB), found(DB)]
    await infra.synced()
    async with infra.app.state.sessionmaker() as session:
        for env, native in (("stage", WEB), ("prod", DB)):
            session.add(Environment(
                id=env, service="shop", name=env, region="westeurope", protected=env == "prod",
                account_ids=["az1"], definitions=[], created_at=NOW - timedelta(days=1)))  # fmt: skip
            await session.execute(
                update(Resource).where(Resource.native_id == native).values(environment_id=env)
            )
        await session.commit()
    return infra


async def get(infra, path: str, *grants) -> tuple[int, str]:
    answer = await infra.client.get(f"/api/infra{path}", headers=signed_in(*grants))
    return answer.status_code, answer.text


async def test_an_environment_grant_never_shows_the_others(two):
    stage = ("viewer", "stage")
    async with two.app.state.sessionmaker() as session:
        ids = dict((await session.execute(select(Resource.name, Resource.id))).all())
    for path in ("/environments", "/overview", "/search?q=vm", "/inventory", "/map",
                 "/inventory/type.vm", "/grade", "/grade/findings", "/drift/decisions",
                 f"/resources/{ids['web-stage']}"):  # fmt: skip
        status, body = await get(two, path, stage)
        assert status == 200, (path, body)
        assert "db-prod" not in body and '"prod"' not in body, (path, body)
    for path in (f"/resources/{ids['db-prod']}", "/environments/prod", "/environments/prod/graph"):
        assert (await get(two, path, stage))[0] == 404, path
    status, body = await get(two, "/environments", stage)
    assert "stage" in body
    status, body = await get(two, "/search?q=db-prod", stage)
    assert ids["db-prod"] not in body


async def test_account_wide_routes_need_the_whole_app(two):
    for path in ("/coverage", "/scan", "/split", "/codify", "/questions", "/drift/settings",
                 "/drift/expected", "/accounts/az1/logins", "/accounts/az1/repo"):  # fmt: skip
        assert (await get(two, path, ("admin", "stage")))[0] == 403, path
    assert (await get(two, "/coverage", ("viewer", None)))[0] == 200


async def test_acting_needs_the_role_on_that_environment(two):
    held = signed_in(("operator", "stage"), ("viewer", "prod"))

    async def send(method, path, headers=held, **body):
        return await two.client.request(
            method, f"/api/infra{path}", headers=headers, json=body or None
        )

    assert (await send("PATCH", "/environments/stage", name="stage")).status_code != 403
    refused = await send("PATCH", "/environments/prod", name="prod")
    assert refused.status_code == 403
    assert refused.json()["detail"]["message"] == "You need Operator on shop/prod."
    assert (await send("POST", "/environments/prod/plans")).status_code == 403
    assert (await send("POST", "/refresh", account_id=None)).status_code == 403
    assert (await send("PUT", "/drift/settings", signed_in(("operator", None)))).status_code == 403
    unseen = signed_in(("operator", "stage"))
    assert (await send("POST", "/environments/prod/plans", unseen)).status_code == 404


async def test_no_grant_and_no_identity_are_refused(two):
    assert (await get(two, "/overview", ("member", None)))[0] == 403
    del two.client.headers["x-omnikrux-identity"]
    assert (await two.client.get("/api/infra/overview")).status_code == 401


async def test_one_environments_operator_cannot_reach_into_another(two):
    held = signed_in(("operator", "stage"))
    async with two.app.state.sessionmaker() as session:
        session.add(Drift(id="d1", environment_id="stage", key="web", provider="azure",
                          field="tags", seen_at=NOW,
                          outcome="pending", found_at=NOW,
                          resource_type="azurerm_linux_virtual_machine"))  # fmt: skip
        await session.commit()
    expect = await two.client.post(
        "/api/infra/drift/decisions/d1", headers=held, json={"choice": "expect"}
    )
    assert expect.status_code == 403, expect.text
    draft = {
        "key": "web",
        "type": "vm",
        "provider": "azure",
        "account_id": "az1",
        "adopted_from": "someone-elses",
    }
    saved = await two.client.put(
        "/api/infra/environments/stage/definitions", headers=held, json={"definitions": [draft]}
    )
    assert saved.status_code == 403, saved.text


async def test_a_scoped_caller_sees_only_accounts_that_hold_what_they_see(two):
    two.hub.accounts.append({"id": "az2", "provider": "azure", "name": "Elsewhere", "scope": "t"})
    two.app.state.hub_cloud._listed = None
    for grants, wanted in ((("viewer", "stage"), False), (("viewer", None), True)):
        status, body = await get(two, "/overview", grants)
        assert status == 200, body
        assert ("Elsewhere" in body) is wanted, (grants, body)
    status, body = await get(two, "/grade", ("viewer", "stage"))
    assert status == 200 and "Elsewhere" not in body


async def test_one_environments_operator_cannot_name_another_account(two):
    two.hub.accounts.append({"id": "az2", "provider": "azure", "name": "Elsewhere", "scope": "t"})
    two.app.state.hub_cloud._listed = None
    async with two.app.state.sessionmaker() as session:
        session.add(Account(id="az2", provider="azure", name="Elsewhere"))
        await session.commit()
    held, whole = signed_in(("operator", "stage")), signed_in(("operator", None))
    url = "/api/infra/environments/stage"

    def saved(account_id, headers, **extras):
        draft = {"key": "web", "type": "vm", "provider": "azure", "account_id": account_id,
                 "extras": extras}  # fmt: skip
        return two.client.put(f"{url}/definitions", headers=headers, json={"definitions": [draft]})

    assert (await saved("az1", held)).status_code == 200
    for extras in ({"_scope": "other"}, {"project": "other"}, {"compartment_id": "other"}):
        assert (await saved("az1", held, **extras)).status_code == 403, extras
    assert (await saved("az2", held)).status_code == 403
    assert (await saved("az1", held, _scope=["not", "text"])).status_code != 500
    for body in ({"account_id": "az2"}, {"account_id": "az2", "region": "northeurope"}):
        preview = await two.client.post(f"{url}/rebuild/preview", headers=held, json=body)
        assert preview.status_code == 403, preview.text
    assert (await saved("az2", whole)).status_code == 200
    assert (await saved("az2", held)).status_code == 200  # the environment's own account by now
    body = {"account_id": "az2"}
    preview = await two.client.post(f"{url}/rebuild/preview", headers=held, json=body)
    assert preview.status_code != 403, preview.text


async def test_one_environments_operator_cannot_edit_code_into_another_scope(two, monkeypatch):
    async def formatted(_runs, files):
        return files

    async def make_plan(*_args, **_kw):
        raise AssertionError("planned")

    monkeypatch.setattr(code_edit, "formatted", formatted)
    monkeypatch.setattr(code_edit, "make_plan", make_plan)
    code = 'resource "google_compute_disk" "a" {\n  project = "mine"\n}\n'
    async with two.app.state.sessionmaker() as session:
        (await session.get(Environment, "stage")).code = {"main.tf": code}
        await session.commit()
    held = signed_in(("operator", "stage"))
    url = "/api/infra/environments/stage/code"
    version = (await two.client.get(url, headers=held)).json()["version"]
    for edited in (code.replace("mine", "theirs"),
                   code + 'import {\n  to = google_compute_disk.a\n  id = "other"\n}\n',
                   code + 'resource "google_compute_disk" "b" {\n  /* */ project = "mine"\n}\n'):  # fmt: skip
        body = {"files": [{"name": "main.tf", "text": edited}], "version": version}
        answer = await two.client.post(f"{url}/plan", headers=held, json=body)
        assert answer.status_code == 403, (edited, answer.text)


async def test_an_environment_grant_prices_nothing_else(two):
    async with two.app.state.sessionmaker() as session:
        for env in ("stage", "prod"):
            session.add(Plan(id=f"plan-{env}", environment_id=env, status="ready", definitions=[],
                             code={}, changes=[], output=[], created_at=NOW))  # fmt: skip
        await session.commit()
    stage = ("viewer", "stage")
    for path, status in (("/environments/stage/cost", 200), ("/plans/plan-stage/cost", 200),
                         ("/environments/prod/cost", 404), ("/plans/plan-prod/cost", 404)):  # fmt: skip
        assert (await get(two, path, stage))[0] == status, path


async def test_spend_is_read_by_viewers_changed_by_operators_and_never_shown_per_environment(
    two, monkeypatch
):
    async def nothing(*_):
        return {}, "USD"

    monkeypatch.setattr(
        "omnikrux.infra.cost.spend.READERS", {"azure": nothing, "oci": nothing, "aws": nothing}
    )
    assert (await get(two, "/spend", ("viewer", None)))[0] == 200
    assert (await get(two, "/spend", ("viewer", "stage")))[0] == 403  # other environments' costs

    async def send(method, path, *grants, **body):
        return (
            await two.client.request(
                method, f"/api/infra{path}", headers=signed_in(*grants), json=body or None
            )
        ).status_code

    assert await send("POST", "/spend/refresh", ("viewer", None)) == 403
    assert await send("POST", "/spend/refresh", ("operator", "stage")) == 403
    assert await send("POST", "/spend/refresh", ("operator", None)) == 202
    aws = {"bucket": "bills", "region": "eu-west-1"}
    assert await send("PUT", "/spend/accounts/az1/aws", ("viewer", None), **aws) == 403
    assert await send("PUT", "/spend/accounts/az1/aws", ("operator", None), **aws) != 403
    # the limit follows the same rule: a whole-app operator only, never one environment's
    limit = {"amount": 50, "currency": "USD"}
    assert await send("PUT", "/spend/az1/limit", ("viewer", None), **limit) == 403
    assert await send("PUT", "/spend/az1/limit", ("operator", "stage"), **limit) == 403
    assert await send("DELETE", "/spend/az1/limit", ("operator", "stage")) == 403
    assert await send("PUT", "/spend/az1/limit", ("operator", None), **limit) != 403


async def test_an_environments_operator_cannot_copy_it_or_reach_another(two):
    held = signed_in(("operator", "stage"), ("viewer", "prod"))
    body = {"name": "copy", "account_id": "az1", "region": "northeurope"}
    # a copy is a new environment, which belongs to the whole app; prod is only readable
    for path in ("stage/copy", "prod/copy", "prod/copy/preview", "prod/rebuild"):
        answer = await two.client.post(f"/api/infra/environments/{path}", headers=held, json=body)
        assert answer.status_code == 403, path


async def test_templates_are_saved_used_and_deleted_only_by_the_whole_apps_operators(two):
    save = {"name": "T", "description": "", "params": [], "prefix": False}
    use = {"template_id": "static-site/azure", "service": "s", "name": "n",
           "account_id": "az1", "region": "northeurope"}  # fmt: skip
    calls = (("POST", "/environments/stage/template", save), ("POST", "/templates/use", use),
             ("POST", "/templates/use/preview", use), ("POST", "/templates/use/cost", use),
             ("DELETE", "/templates/x", None))  # fmt: skip
    for grants in (("viewer", None), ("operator", "stage"), ("viewer", "prod")):
        for method, path, body in calls:
            answer = await two.client.request(
                method, f"/api/infra{path}", headers=signed_in(grants), json=body
            )
            # an environment the caller cannot see is not found rather than refused
            assert answer.status_code in (403, 404 if "environments" in path else 403), (
                grants,
                method,
                path,
            )
    # a whole-app viewer may look, never change
    assert (await get(two, "/templates", ("viewer", None)))[0] == 200
    assert (await get(two, "/templates", ("viewer", "stage")))[0] == 403
