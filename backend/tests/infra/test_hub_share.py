"""What Cloud tells the hub's Today: the overview's needs-a-look rows, over what the person sees."""

import pytest_asyncio
from sqlalchemy import update

from omnikrux.cloud.http import CloudError
from omnikrux.hub.across import AttentionAnswer
from omnikrux.infra.models import Environment, Resource
from tests.infra.conftest import NOW, found, signed_in

WEB, DB = "/subs/sub/vms/web-stage", "/subs/sub/vms/db-prod"


@pytest_asyncio.fixture
async def two(infra):
    """A staging and a prod environment, each with one stopped VM (each still holds a disk)."""
    infra.readers["azure"].resources = [found(WEB, state="stopped"), found(DB, state="stopped")]
    await infra.synced()
    async with infra.app.state.sessionmaker() as session:
        for env, native in (("stage", WEB), ("prod", DB)):
            session.add(Environment(
                id=env, service="shop", name=env, region="westeurope", protected=env == "prod",
                account_ids=["az1"], definitions=[], created_at=NOW))  # fmt: skip
            await session.execute(
                update(Resource).where(Resource.native_id == native).values(environment_id=env)
            )
        await session.commit()
    return infra


async def ask(infra, *grants) -> dict:
    answer = await infra.client.get("/internal/hub/attention", headers=signed_in(*grants))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    AttentionAnswer.model_validate(body)
    return body


async def test_the_overviews_rows_are_shared(two):
    body = await ask(two, ("viewer", None))
    item = next(i for i in body["items"] if i["id"] == "waste")
    assert (item["id"], item["severity"], item["label"]) == ("waste", "warning", "Cloud")
    assert "stopped VMs" in item["title"] and item["detail"] == "db-prod"  # protected env first
    assert item["link"].startswith("#/infra/resource/") and body["partial"] == []


async def test_an_environment_grant_sees_only_its_own(two):
    body = await ask(two, ("viewer", "stage"))
    assert "db-prod" not in str(body) and "web-stage" in str(body)


async def test_nothing_for_a_person_without_cloud(two):
    assert await ask(two, ("viewer", None)) != {"items": [], "partial": []}
    answer = await two.client.get("/internal/hub/attention", headers=signed_in(("member", None)))
    assert answer.json() == {"items": [], "partial": []}


async def test_a_failing_account_is_critical_and_links_to_cloud(infra):
    infra.readers["azure"].resources = [found("/vm/a")]
    await infra.synced()
    infra.readers["azure"].fail = CloudError("Access denied.", status=403)
    await infra.synced("az1")
    body = await ask(infra, ("viewer", None))
    item = next(i for i in body["items"] if i["id"] == "accounts_failing")
    assert (item["severity"], item["link"], item["detail"]) == ("critical", "#/infra", "Contoso")


async def test_an_account_never_synced_is_a_gap(infra):
    body = await ask(infra, ("viewer", None))
    assert body["partial"] == [{"name": "Contoso", "why": "Not synced recently."}]


async def test_related_finds_the_resource_for_a_person_who_sees_it(two):
    from omnikrux.hub.across import RelatedAnswer

    url = f"/internal/hub/related?kind=cloud_resource&account=az1&resource={WEB}"
    answer = await two.client.get(url, headers=signed_in(("viewer", "stage")))
    body = answer.json()
    RelatedAnswer.model_validate(body)
    assert (
        body["items"][0]["link"].startswith("#/infra/resource/")
        and "web-stage" in body["items"][0]["title"]
    )
    hidden = await two.client.get(url, headers=signed_in(("viewer", "prod")))
    assert hidden.json() == {"items": [], "partial": []}
