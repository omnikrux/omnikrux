"""A pushed change becomes a plan that waits, and a state moves into a bucket of moto (a fake
AWS on this machine) and back, encrypted there. Needs OpenTofu, git and moto; no network."""

# ruff: noqa: F811 (imported fixtures)

import asyncio
import io
import json
import shutil
import zipfile

import pytest

from omnikrux.infra import places
from omnikrux.infra.models import Account, Environment
from tests.infra.conftest import NOW
from tests.infra.test_environments import TOFU, applied, ended
from tests.infra.test_moto import KEYS, aws, aws_app, fake_aws, moto_urls  # noqa: F401  (fixtures)
from tests.infra.test_places import actions, bare, git, settled

pytestmark = [
    pytest.mark.moto,
    pytest.mark.skipif(TOFU is None, reason="OpenTofu is not installed"),
    pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed"),
]

# s3_use_path_style: a plan made against the fake AWS says so (aws.stale)
CODE = """locals {
  s3_use_path_style = true
}

resource "terraform_data" "note" {
  input = "%s"
}
"""


async def plan_of(client, env_id: str) -> dict:
    answer = await client.post(f"/api/infra/environments/{env_id}/plans")
    assert answer.status_code == 201, answer.text
    plan = await ended(client, answer.json()["id"])
    assert plan["status"] == "ready", plan
    return plan


async def moved(client, env_id: str, place: dict) -> dict:
    answer = await client.post(f"/api/infra/environments/{env_id}/place/plan", json=place)
    assert answer.status_code == 201, answer.text
    move = answer.json()
    assert all(c["ok"] for c in move["checks"]), move["checks"]
    answer = await client.post(f"/api/infra/place-moves/{move['id']}/apply")
    assert answer.status_code == 202, answer.text
    for _ in range(600):
        got = (await client.get(f"/api/infra/place-moves/{move['id']}")).json()
        if got["status"] in ("done", "failed"):
            assert (got["status"], got["error"]) == ("done", None), got
            return got
        await asyncio.sleep(0.1)
    raise AssertionError("a move never ended")


def unchanged(plan: dict) -> bool:
    return bool(plan["changes"]) and {c["action"] for c in plan["changes"]} == {"none"}


def held(state, environment: Environment) -> str:
    return state.box.decrypt(environment.state).decode()


async def test_a_push_waits_as_a_plan_and_the_state_moves_to_a_bucket_and_back(tmp_path, fake_aws):
    async with aws_app(tmp_path, fake_aws) as cloud:
        client, state = cloud.client, cloud.app.state
        state.runs.tofu, state.git_protocols = TOFU, "https:file"
        await cloud.synced(seconds=120)
        answer = await client.post("/api/infra/environments", json={
            "service": "shop", "name": "dev", "account_id": "aws1", "region": "us-east-1"})  # fmt: skip
        env_id = answer.json()["id"]
        async with state.sessionmaker() as session:
            (await session.get(Environment, env_id)).code = {"main.tf": CODE % "hello"}
            await session.commit()
        await applied(client, await plan_of(client, env_id))

        # a person pushes a change: one pull later it is a plan that waits, nothing applied
        repo, url = bare(tmp_path)
        answer = await client.put("/api/infra/accounts/aws1/repo", json={"url": url})
        assert answer.status_code == 200, answer.text
        await settled(cloud.app)
        work = tmp_path / "work"
        git(tmp_path, "clone", "-q", url, str(work))
        (work / "shop/dev/main.tf").write_text(CODE % "world")
        git(work, "commit", "-q", "-am", "Say world")
        git(work, "push", "-q", "origin", "main")
        await places.pull(state, "aws1")
        items = (await client.get(f"/api/infra/environments/{env_id}/incoming")).json()["items"]
        assert [(i["author"], i["message"]) for i in items] == [("Ana", "Say world")]
        plan = await ended(client, items[0]["plan_id"])
        assert plan["status"] == "ready"
        async with state.sessionmaker() as session:
            environment = await session.get(Environment, env_id)
            assert "hello" in held(state, environment) and "world" not in held(state, environment)
        await places.pull(state, "aws1")  # the same push is planned once
        assert (await client.get(f"/api/infra/plans/{plan['id']}")).json()["status"] == "ready"
        await applied(client, plan)
        await settled(cloud.app)
        assert (await client.get(f"/api/infra/environments/{env_id}/incoming")).json() == {
            "items": []
        }

        # into a bucket, encrypted there, and changes still apply
        aws(cloud, "s3", "create_bucket", Bucket="states")
        before = await plan_of(client, env_id)
        await moved(client, env_id, {"kind": "s3", "bucket": "states", "region": "us-east-1"})
        # a plan saved before the move would write to the old place
        assert (await client.get(f"/api/infra/plans/{before['id']}")).json()[
            "status"
        ] == "cancelled"
        stored = aws(cloud, "s3", "get_object", Bucket="states", Key="shop/dev.tfstate")
        body = stored["Body"].read()
        assert b"world" not in body and "encrypted_data" in json.loads(body)
        place = (await client.get(f"/api/infra/environments/{env_id}/place")).json()
        assert (place["kind"], place["bucket"], place["encrypted"]) == ("s3", "states", True)
        answer = await client.get(f"/api/infra/environments/{env_id}/code/archive")
        assert answer.status_code == 200, answer.text
        archive = zipfile.ZipFile(io.BytesIO(answer.content))
        assert archive.namelist() == ["shop/dev/backend.tf", "shop/dev/main.tf"]
        assert '"states"' in archive.read("shop/dev/backend.tf").decode()
        await settled(cloud.app)
        assert '"states"' in git(repo, "show", "main:shop/dev/backend.tf")
        assert unchanged(await plan_of(client, env_id))  # the bucket holds the same state
        answer = await client.post(f"/api/infra/environments/{env_id}/place/plan", json={
            "kind": "s3", "bucket": "states", "region": "us-east-1"})  # fmt: skip
        assert answer.status_code == 409  # it is there already

        async with state.sessionmaker() as session:
            (await session.get(Environment, env_id)).code = {"main.tf": CODE % "again"}
            await session.commit()
        await applied(client, await plan_of(client, env_id))
        body = aws(cloud, "s3", "get_object", Bucket="states", Key="shop/dev.tfstate")["Body"]
        assert b"again" not in body.read()

        # and back inside OmniKrux; the bucket's copy goes only once the new one is read back
        await moved(client, env_id, {"kind": "omnikrux"})
        async with state.sessionmaker() as session:
            environment = await session.get(Environment, env_id)
            assert environment.place is None and "again" in held(state, environment)
        for _ in range(100):  # the move says done once the state is back; the removal follows
            if aws(cloud, "s3", "list_objects_v2", Bucket="states").get("KeyCount", 0) == 0:
                break
            await asyncio.sleep(0.1)
        listed = aws(cloud, "s3", "list_objects_v2", Bucket="states")
        assert listed.get("KeyCount", 0) == 0
        await settled(cloud.app)
        assert "backend.tf" not in git(repo, "ls-tree", "-r", "--name-only", "main")
        assert actions(cloud.hub, "infra_state_move") == [("infra_state_move", "succeeded")] * 2
        lines = (await client.get(f"/api/infra/environments/{env_id}/history")).json()["items"]
        assert [(i["kind"], i["result"], i["message"]) for i in lines if i["kind"] == "move"] == [
            ("move", "done", "Moved the state into OmniKrux."),
            ("move", "done", "Moved the state to states."),
        ]
        plan = await plan_of(client, env_id)
        assert unchanged(plan)  # back inside, the same state
        await applied(client, plan)  # local state works again


async def test_an_oracle_state_moves_through_the_s3_compatible_endpoint_and_back(
    tmp_path, moto_urls
):
    """The Oracle bucket's S3-compatible endpoint is pointed at moto: the backend block, the
    Customer Secret Key in the env and the removal of the old copy, with a real OpenTofu."""
    moto_urls["oci_s3"] = moto_urls["aws_s3"]
    async with aws_app(tmp_path, json.dumps(moto_urls)) as cloud:
        client, state = cloud.client, cloud.app.state
        state.runs.tofu = TOFU

        async def session(_account_id):
            return {"tenancy": "ocid1.tenancy.oc1..shop", "region": "eu-frankfurt-1",
                    "fingerprint": "aa:bb", "token": "tok", "private_key": "pem"}  # fmt: skip

        cloud.hub.session = session
        cloud.hub.accounts = [{"id": "oci1", "provider": "oci", "name": "Shop",
                               "scope": "ocid1.tenancy.oc1..shop", "has_state_key": True}]  # fmt: skip
        cloud.hub.state_keys["oci1"] = KEYS
        async with state.sessionmaker() as session_:
            session_.add_all([
                Account(id="oci1", provider="oci", name="Shop", regions=[]),
                Environment(id="ora", service="shop", name="prod", account_ids=["oci1"],
                            definitions=[], code={"main.tf": CODE % "hello"}, created_at=NOW),
            ])  # fmt: skip
            await session_.commit()
        await applied(client, await plan_of(client, "ora"))

        aws(cloud, "s3", "create_bucket", Bucket="states")
        await moved(client, "ora", {"kind": "oci", "namespace": "axns", "bucket": "states",
                                    "region": "eu-frankfurt-1"})  # fmt: skip
        body = aws(cloud, "s3", "get_object", Bucket="states", Key="shop/prod.tfstate")["Body"]
        raw = body.read()
        assert b"hello" not in raw and "encrypted_data" in json.loads(raw)
        assert unchanged(await plan_of(client, "ora"))  # the bucket holds the same state

        await moved(client, "ora", {"kind": "omnikrux"})
        for _ in range(100):  # the move says done once the state is back; the removal follows
            if aws(cloud, "s3", "list_objects_v2", Bucket="states").get("KeyCount", 0) == 0:
                break
            await asyncio.sleep(0.1)
        else:
            raise AssertionError("the old copy in the Oracle bucket was never removed")
        async with state.sessionmaker() as session_:
            environment = await session_.get(Environment, "ora")
            assert environment.place is None and "hello" in held(state, environment)
