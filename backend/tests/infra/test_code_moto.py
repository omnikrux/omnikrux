"""Code and Interactive modes with a real OpenTofu against moto (a fake AWS on this machine):
Write the code imports a public bucket, then a code edit, a field edit and the grade fix each plan
and apply, and a literal secret is refused. Needs OpenTofu (OMNIKRUX_TOFU or PATH), which fetches
hashicorp/aws on first use (OMNIKRUX_TOFU_CACHE keeps it between runs)."""

# ruff: noqa: F811 (imported fixtures)

import asyncio
import json
from urllib.parse import quote

import pytest
from sqlalchemy import select

from omnikrux.infra.models import SplitMember, SplitState
from tests.infra.test_environments import TOFU, applied, ended
from tests.infra.test_moto import aws, aws_app, fake_aws, moto_urls, rows, split_ready  # noqa: F401
from tests.infra.test_places_moto import plan_of, unchanged

pytestmark = [
    pytest.mark.moto,
    pytest.mark.skipif(TOFU is None, reason="OpenTofu is not installed"),
]

BUCKET = "acme-public"
TAGS = [{"Key": "service", "Value": "shop"}, {"Key": "environment", "Value": "dev"}]
POLICY = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": "*",
          "Action": "s3:GetObject", "Resource": f"arn:aws:s3:::{BUCKET}/*"}]}  # fmt: skip


async def codified(cloud, state_id: str, seconds: float = 900) -> dict:
    answer = await cloud.client.post("/api/infra/codify", json={"state_ids": [state_id]})
    assert answer.status_code == 202, answer.text
    for _ in range(int(seconds * 5)):
        run = (await cloud.client.get(f"/api/infra/codify/{answer.json()['id']}")).json()
        if run["status"] != "running" and not cloud.app.state.codify.tasks:
            return run
        await asyncio.sleep(0.2)
    raise AssertionError("Write the code never ended")


async def edited(client, url: str, body: dict) -> dict:
    answer = await client.post(url, json=body)
    assert answer.status_code == 201, answer.text
    plan = await ended(client, answer.json()["id"])
    assert plan["status"] == "ready", plan["error"]
    return plan


async def test_written_code_edits_fields_and_a_grade_fix_apply_against_moto(tmp_path, fake_aws):
    async with aws_app(tmp_path, fake_aws) as cloud:
        client, state = cloud.client, cloud.app.state
        state.runs.tofu = TOFU
        aws(cloud, "s3", "create_bucket", Bucket=BUCKET)
        aws(cloud, "s3", "put_bucket_tagging", Bucket=BUCKET, Tagging={"TagSet": TAGS})
        aws(cloud, "s3", "put_bucket_policy", Bucket=BUCKET, Policy=json.dumps(POLICY))
        await cloud.synced(seconds=120)
        bucket = (await rows(cloud, "s3:bucket", BUCKET))[0]
        detail = await client.get(f"/api/infra/resources/{bucket['id']}/detail")
        assert detail.status_code == 200, detail.text  # reads whether it is public
        await cloud.synced(seconds=120)  # the next scan grades what the detail read

        await split_ready(cloud)
        answer = await client.post("/api/infra/split/accept", json={"all": True})
        assert answer.status_code == 200, answer.text
        async with state.sessionmaker() as session:
            member = await session.get(SplitMember, bucket["id"])
            st = await session.get(SplitState, member.state_id)
            state_id, env_id = st.id, st.environment_id
        run = await codified(cloud, state_id)
        assert run["status"] == "done", run
        assert [s["step"] for s in run["states"]] == ["done"], run
        async with state.sessionmaker() as session:
            address = await session.scalar(
                select(SplitMember.address).where(SplitMember.resource_id == bucket["id"])
            )
        assert address == "aws_s3_bucket.acme_public", address
        assert unchanged(await plan_of(client, env_id))  # imported: the code is the cloud

        # Code mode: a second bucket written into the bucket's file
        code = (await client.get(f"/api/infra/environments/{env_id}/code")).json()
        assert code["editable"], code
        files = {f["name"]: f["text"] for f in code["files"]}
        extra = '\nresource "aws_s3_bucket" "logs" {\n  bucket = "acme-logs"\n}\n'
        files["storage.tf"] += extra
        body = {"files": [{"name": n, "text": t} for n, t in files.items()],
                "version": code["version"]}  # fmt: skip
        plan = await edited(client, f"/api/infra/environments/{env_id}/code/plan", body)
        assert {(c["key"], c["action"]) for c in plan["changes"]} == {
            ("acme-public", "none"), ("logs", "create")}  # fmt: skip
        await applied(client, plan)
        assert aws(cloud, "s3", "head_bucket", Bucket="acme-logs")

        # the secret check: a literal password never reaches a plan
        code = (await client.get(f"/api/infra/environments/{env_id}/code")).json()
        secret = ('\nresource "aws_db_instance" "x" {\n  identifier = "x"\n'
                  '  password   = "hunter22"\n}\n')  # fmt: skip
        body = {"files": [{"name": f["name"], "text": f["text"] + secret * (f["name"] == "storage.tf")}
                          for f in code["files"]], "version": code["version"]}  # fmt: skip
        refused = await client.post(f"/api/infra/environments/{env_id}/code/plan", json=body)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "secret_in_code"

        # Interactive mode: a field of the imported bucket
        url = f"/api/infra/environments/{env_id}/resources/{quote(address)}"
        fields = (await client.get(f"{url}/fields")).json()
        tags = next(f for f in fields["fields"] if f["name"] == "tags")
        assert tags["editable"], tags
        wanted = {t["Key"]: t["Value"] for t in TAGS} | {"owner": "ops"}
        plan = await edited(client, f"{url}/edit", {"set": {"tags": wanted},
                                                     "version": fields["version"]})  # fmt: skip
        await applied(client, plan)
        got = aws(cloud, "s3", "get_bucket_tagging", Bucket=BUCKET)["TagSet"]
        assert {t["Key"]: t["Value"] for t in got} == wanted

        # the grade's Fix on the public bucket: Block Public Access, applied in moto
        findings = (await client.get("/api/infra/grade/findings")).json()["items"]
        public = next(f for f in findings
                      if f["resource_id"] == bucket["id"] and f["rule"] == "public-storage")  # fmt: skip
        assert public["fixable"], public
        answer = await client.post(f"/api/infra/grade/findings/{public['id']}/fix")
        assert answer.status_code == 201, answer.text
        plan = await ended(client, answer.json()["plan"]["id"])
        assert plan["status"] == "ready", plan["error"]
        await applied(client, plan)
        block = aws(cloud, "s3", "get_public_access_block", Bucket=BUCKET)
        assert all(block["PublicAccessBlockConfiguration"].values()), block
        assert unchanged(await plan_of(client, env_id))
        # the next detail read and scan close the finding
        detail = await client.get(f"/api/infra/resources/{bucket['id']}/detail")
        assert {"label": "Public", "value": "No"} in detail.json()["fields"], detail.text
        await cloud.synced(seconds=120)
        findings = (await client.get("/api/infra/grade/findings")).json()["items"]
        assert all(f["id"] != public["id"] or f["status"] != "open" for f in findings), findings


async def test_a_state_bucket_plan_applies_private_versioned_and_encrypted_in_moto(
    tmp_path, fake_aws
):
    async with aws_app(tmp_path, fake_aws) as cloud:
        cloud.app.state.runs.tofu = TOFU
        await cloud.synced(seconds=120)  # the scan records the account
        body = {"name": "acme-states", "region": "us-east-1"}
        answer = await cloud.client.post("/api/infra/accounts/aws1/state-bucket/plan", json=body)
        assert answer.status_code == 201, answer.text
        got = answer.json()
        assert got["place"] == {"kind": "s3", "bucket": "acme-states", "region": "us-east-1"}
        plan = await ended(cloud.client, got["plan"]["id"])
        assert plan["status"] == "ready", plan  # waits: a bucket costs money on a real cloud
        assert aws(cloud, "s3", "list_buckets")["Buckets"] == []
        await applied(cloud.client, plan)
        versioning = aws(cloud, "s3", "get_bucket_versioning", Bucket="acme-states")
        assert versioning["Status"] == "Enabled", versioning
        block = aws(cloud, "s3", "get_public_access_block", Bucket="acme-states")
        assert all(block["PublicAccessBlockConfiguration"].values()), block
        encryption = aws(cloud, "s3", "get_bucket_encryption", Bucket="acme-states")
        assert encryption["ServerSideEncryptionConfiguration"]["Rules"], encryption
