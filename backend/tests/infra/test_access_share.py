"""G4: the Cloud app shares the IAM principals its inventory already lists, read only, with the
Compliance Access area (through the hub relay)."""

from dataclasses import replace

from fastapi import HTTPException

from tests.infra.grade_estate import aws
from tests.infra.test_compliance_reason import ready_plan, switch
from tests.infra.test_environments import new_env

AWS = {"id": "aws1", "provider": "aws", "name": "Acme", "scope": "111122223333"}
OTHER = {"id": "hz1", "provider": "hetzner", "name": "Shop", "scope": "proj-1"}


async def test_shares_iam_principals_and_says_when_iam_is_not_read(infra):
    infra.hub.accounts = [AWS, OTHER]
    made = replace(aws("AWSServiceRoleForSupport", "iam:role"), ownership="cloud_made")
    infra.readers["aws"].resources = [
        aws("ana@example.com", "iam:user"), aws("deployer", "iam:role"), made,
        aws("shop-bucket", "s3:bucket"),
    ]  # fmt: skip
    infra.readers["hetzner"].resources = []
    await infra.synced("aws1")
    await infra.synced("hz1")
    answer = await infra.client.get("/internal/access")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["truncated"] is False
    acme, shop = sorted(body["accounts"], key=lambda a: a["id"])
    assert acme["iam"] is True and shop == shop | {"iam": False, "principals": []}
    got = {p["name"]: p for p in acme["principals"]}
    assert set(got) == {"ana@example.com", "deployer"}  # cloud-made roles and buckets left out
    assert (got["ana@example.com"]["person"], got["ana@example.com"]["email"]) == (
        True,
        "ana@example.com",
    )
    assert (got["deployer"]["person"], got["deployer"]["email"]) == (False, None)


async def test_the_share_needs_the_join_key(infra):
    answer = await infra.client.get("/internal/access", headers={"X-OmniKrux-Join-Key": "x" * 40})
    assert answer.status_code == 401


async def test_shares_each_environments_second_approver_and_the_asked_plans(infra):
    await infra.synced()
    prod, dev = await new_env(infra.client, "prod"), await new_env(infra.client, "dev")
    plan = await ready_plan(infra, prod["id"])
    switch(infra, True)
    answer = await infra.client.post("/internal/evidence", json={"plans": [plan, "gone"]})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    got = {e["id"]: e for e in body["environments"]}
    assert (got[prod["id"]]["protected"], got[prod["id"]]["second_approver"]) == (True, True)
    assert (got[dev["id"]]["protected"], got[dev["id"]]["second_approver"]) == (False, False)
    assert body["plans"] == {
        plan: {"environment_id": prod["id"], "audit_id": None, "decision": None}
    }
    switch(infra, False)
    body = (await infra.client.post("/internal/evidence", json={})).json()
    assert not any(e["second_approver"] for e in body["environments"]) and body["plans"] == {}

    async def unknown() -> bool:
        raise HTTPException(503, {"code": "compliance_unknown", "message": "Not known."})

    infra.app.state.compliance_on = unknown
    assert (await infra.client.post("/internal/evidence", json={})).json() == {
        "error": "Not known."
    }


async def test_azure_before_its_first_iam_read_is_not_read_as_having_nobody(infra):
    azure = {"id": "az1", "provider": "azure", "name": "Shop", "scope": "sub-1"}
    infra.hub.accounts = [azure]
    infra.readers["azure"].resources = []
    await infra.synced("az1")
    shop = (await infra.client.get("/internal/access")).json()["accounts"][0]
    assert shop["iam"] is True and "IAM has not been read yet" in shop["error"]
