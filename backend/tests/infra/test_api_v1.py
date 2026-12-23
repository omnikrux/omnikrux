"""The versioned API: the caller's roles and environment scopes, the typed-name rule, audit and
History, and its own OpenAPI schema. Callers carry the identity the hub would send."""

import asyncio

import httpx
import pytest
from sqlalchemy import select

from omnikrux.infra.models import History
from omnikrux.security.identity import HEADER, Grant, Identity
from tests.hub.split import KEY
from tests.infra.test_environments import TOFU, actions, build, vm  # noqa: F401 (build: fixture)

V1 = "/api/infra/v1"
tofu = pytest.mark.skipif(TOFU is None, reason="OpenTofu is not installed")


def token(*grants: tuple[str, str | None]) -> dict:
    """The header the hub sends for token "ci": these (role, environment id) grants on Cloud."""
    held = tuple(Grant(role, "infra", environment=env) for role, env in grants)
    return {HEADER: Identity("token", "t1", "ci", "token ci", "token", held).encode()}


OPERATOR = token(("operator", None))


@pytest.fixture
async def api(infra):
    await infra.synced()  # the account az1 is known
    return infra


async def add(client, name: str, headers=OPERATOR) -> dict:
    body = {"service": "shop", "name": name, "account_id": "az1", "region": "westeurope"}
    answer = await client.post(f"{V1}/environments", json=body, headers=headers)
    assert answer.status_code == 201, answer.text
    return answer.json()


def code(answer) -> str:
    return answer.json()["detail"]["code"]


async def test_no_caller_is_signed_out_and_a_viewer_only_reads(api):
    client = api.client
    async with httpx.AsyncClient(base_url=api.base, headers={"X-OmniKrux-Join-Key": KEY}) as bare:
        answer = await bare.get(f"{V1}/environments")  # the hub always sends who is calling
    assert answer.status_code == 401 and code(answer) == "signed_out"
    env = await add(client, "dev")
    viewer = token(("viewer", None))
    listed = await client.get(f"{V1}/environments", headers=viewer)
    assert [e["id"] for e in listed.json()] == [env["id"]]
    assert set(listed.json()[0]) == {
        "id", "service", "name", "region", "protected", "account_ids", "definitions", "version", "status",
        "plan_id", "last_apply_at", "from_cloud",
    }  # fmt: skip
    accounts = (await client.get(f"{V1}/accounts", headers=viewer)).json()
    assert [(a["id"], a["provider"], a["state"]) for a in accounts] == [("az1", "azure", "ok")]
    refused = await client.post(f"{V1}/environments/{env['id']}/plans", headers=viewer)
    assert refused.status_code == 403 and code(refused) == "forbidden"
    assert refused.json()["detail"]["role"] == "operator"
    body = {"service": "shop", "name": "qa", "account_id": "az1"}
    assert (await client.post(f"{V1}/environments", json=body, headers=viewer)).status_code == 403
    other_site = OPERATOR | {"Origin": "https://evil.example"}  # a browser's cross-site call
    assert code(await client.get(f"{V1}/environments", headers=other_site)) == "cross_origin"
    kubernetes_only = {HEADER: Identity("token", "t2", "k", "token k", "token").encode()}
    assert code(await client.get(f"{V1}/accounts", headers=kubernetes_only)) == "forbidden"


async def test_a_scoped_token_sees_and_changes_only_its_environment(api):
    client = api.client
    mine, other = await add(client, "dev"), await add(client, "qa")
    scoped = token(("operator", mine["id"]))
    listed = await client.get(f"{V1}/environments", headers=scoped)
    assert [e["id"] for e in listed.json()] == [mine["id"]]
    for method, path, body in [
        ("GET", f"/environments/{other['id']}", None),
        ("PUT", f"/environments/{other['id']}/definitions", {"definitions": []}),
        ("POST", f"/environments/{other['id']}/plans", None),
        ("DELETE", f"/environments/{other['id']}", None),
    ]:
        answer = await client.request(method, V1 + path, json=body, headers=scoped)
        assert answer.status_code == 404 and code(answer) == "not_found", (method, path)
    planned = await client.post(f"{V1}/environments/{other['id']}/plans", headers=OPERATOR)
    assert planned.status_code == 201, planned.text
    for how, path in [("GET", ""), ("POST", "/apply"), ("POST", "/cancel")]:
        answer = await client.request(
            how, f"{V1}/plans/{planned.json()['id']}{path}", headers=scoped
        )
        assert answer.status_code == 404 and code(answer) == "not_found", path
    accounts = await client.get(f"{V1}/accounts", headers=scoped)
    assert [a["id"] for a in accounts.json()] == ["az1"]  # the account of its environment
    elsewhere = token(("viewer", "gone"))
    assert (await client.get(f"{V1}/accounts", headers=elsewhere)).json() == []
    saved = await client.put(
        f"{V1}/environments/{mine['id']}/definitions",
        json={"definitions": [vm("web", size="s")]},
        headers=scoped,
    )
    assert saved.status_code == 200, saved.text
    body = {"service": "shop", "name": "uat", "account_id": "az1"}
    made = await client.post(f"{V1}/environments", json=body, headers=scoped)
    assert made.status_code == 403  # a new environment is the whole app's
    assert actions(api.hub)[-1] == ("infra_environment_change", "succeeded")
    assert {r["actor"] for r in api.hub.audit} == {"token ci"}


async def test_a_protected_environment_wants_its_name_to_unprotect_or_remove(api):
    client = api.client
    prod = await add(client, "prod")
    assert prod["protected"] is True
    path = f"{V1}/environments/{prod['id']}"
    off = await client.patch(path, json={"protected": False}, headers=OPERATOR)
    assert off.status_code == 422 and code(off) == "confirm_name"
    gone = await client.delete(path, headers=OPERATOR)
    assert gone.status_code == 422 and code(gone) == "confirm_name"
    wrong = await client.delete(path, params={"confirm_name": "dev"}, headers=OPERATOR)
    assert wrong.status_code == 422
    assert (await client.get(path, headers=OPERATOR)).json()["protected"] is True
    gone = await client.delete(path, params={"confirm_name": "prod"}, headers=OPERATOR)
    assert gone.status_code == 204, gone.text
    assert actions(api.hub)[-1] == ("infra_environment_remove", "succeeded")


async def test_no_one_creates_or_adopts_a_state_environment(api):
    """Places finds a state bucket's environment by service and name, so only Places makes one."""
    admin = token(("admin", None))
    body = {"service": "omnikrux-state", "name": "main", "account_id": "az1"}
    for path in (f"{V1}/environments", "/api/infra/environments"):
        answer = await api.client.post(path, json=body, headers=admin)
        assert answer.status_code == 422 and code(answer) == "reserved", path
    answer = await api.client.post(
        "/api/infra/environments/adopt", json={"service": "omnikrux-state"}, headers=admin
    )
    assert answer.status_code == 422 and code(answer) == "reserved"
    assert (await api.client.get(f"{V1}/environments", headers=admin)).json() == []


async def test_its_schema_lists_only_the_v1_routes(api):
    schema = (await api.client.get(f"{V1}/openapi.json", headers=OPERATOR)).json()
    assert schema["paths"] and all(p.startswith(V1 + "/") for p in schema["paths"])
    assert f"{V1}/openapi.json" not in schema["paths"]
    assert "post" in schema["paths"][f"{V1}/plans/{{plan_id}}/apply"]


async def ended(client, plan_id: str, until: tuple[str, ...]) -> dict:
    for _ in range(1200):
        plan = (await client.get(f"{V1}/plans/{plan_id}", headers=OPERATOR)).json()
        if plan["status"] in until:
            return plan
        await asyncio.sleep(0.1)
    raise AssertionError(f"plan stuck in {plan['status']}")


async def plan_and_apply(client, env_id: str, definitions: list[dict], **confirm) -> dict:
    saved = await client.put(
        f"{V1}/environments/{env_id}/definitions",
        json={"definitions": definitions},
        headers=OPERATOR,
    )
    assert saved.status_code == 200, saved.text
    made = await client.post(f"{V1}/environments/{env_id}/plans", headers=OPERATOR)
    assert made.status_code == 201, made.text
    plan = await ended(client, made.json()["id"], ("ready", "failed"))
    assert plan["status"] == "ready", plan
    if plan["needs_name"]:
        refused = await client.post(f"{V1}/plans/{plan['id']}/apply", headers=OPERATOR)
        assert refused.status_code == 422 and code(refused) == "confirm_name"
    answer = await client.post(f"{V1}/plans/{plan['id']}/apply", json=confirm, headers=OPERATOR)
    assert answer.status_code == 200, answer.text
    done = await ended(client, plan["id"], ("applied", "failed", "cancelled"))
    assert done["status"] == "applied", done
    return plan


@tofu
async def test_create_resize_and_delete_through_v1_each_a_plan_then_an_apply(build):  # noqa: F811
    client = build.client
    prod = await add(client, "prod")
    first = await plan_and_apply(client, prod["id"], [vm("web", size="s")])
    assert [c["action"] for c in first["changes"]] == ["create"]
    resized = await plan_and_apply(client, prod["id"], [vm("web", size="m")])
    assert [c["action"] for c in resized["changes"]] == ["update"]
    waits = []

    async def no_wait(seconds):
        waits.append(seconds)

    build.app.state.sleep = no_wait
    emptied = await plan_and_apply(client, prod["id"], [], confirm_name="prod")
    assert emptied["destructive"] and emptied["needs_name"] and waits == [600.0]
    gone = await client.delete(
        f"{V1}/environments/{prod['id']}", params={"confirm_name": "prod"}, headers=OPERATOR
    )
    assert gone.status_code == 204, gone.text

    applies = [r for r in build.hub.audit if r["action"] == "infra_apply"]
    assert [r["outcome"] for r in applies] == ["succeeded"] * 3
    assert {r["actor"] for r in build.hub.audit} == {"token ci"}


@tofu
async def test_history_says_through_the_api(build):  # noqa: F811
    client = build.client
    dev = await add(client, "dev")
    await plan_and_apply(client, dev["id"], [vm("web", size="s")])
    made = await client.post(f"{V1}/environments/{dev['id']}/plans", headers=OPERATOR)
    await ended(client, made.json()["id"], ("ready",))
    cancelled = await client.post(f"{V1}/plans/{made.json()['id']}/cancel", headers=OPERATOR)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "cancelled"
    # planned in the browser, applied through the API by the same caller
    body = {"definitions": [vm("web", size="m")]}
    saved = await client.put(
        f"{V1}/environments/{dev['id']}/definitions", json=body, headers=OPERATOR
    )
    assert saved.status_code == 200, saved.text
    in_ui = await client.post(f"/api/infra/environments/{dev['id']}/plans", headers=OPERATOR)
    assert in_ui.status_code in (200, 201), in_ui.text
    await ended(client, in_ui.json()["id"], ("ready",))
    applied = await client.post(f"{V1}/plans/{in_ui.json()['id']}/apply", headers=OPERATOR)
    assert applied.status_code == 200, applied.text
    await ended(client, in_ui.json()["id"], ("applied",))
    async with build.app.state.sessionmaker() as session:
        said = (await session.execute(select(History.kind, History.actor))).all()
    api = "token ci, through the API"
    assert sorted(said) == [("apply", api)] * 2 + [("plan", "token ci")] + [("plan", api)] * 2
    assert {r["actor"] for r in build.hub.audit} == {"token ci"}  # the audit: the caller only
