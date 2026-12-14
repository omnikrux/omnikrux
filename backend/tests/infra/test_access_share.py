"""G4: the Cloud app shares the IAM principals its inventory already lists, read only, with the
Compliance Access area (through the hub relay)."""

from dataclasses import replace

from tests.infra.grade_estate import aws

AWS = {"id": "aws1", "provider": "aws", "name": "Acme", "scope": "111122223333"}
AZURE = {"id": "az1", "provider": "azure", "name": "Shop", "scope": "sub-1"}


async def test_shares_iam_principals_and_says_when_iam_is_not_read(infra):
    infra.hub.accounts = [AWS, AZURE]
    made = replace(aws("AWSServiceRoleForSupport", "iam:role"), ownership="cloud_made")
    infra.readers["aws"].resources = [
        aws("ana@example.com", "iam:user"), aws("deployer", "iam:role"), made,
        aws("shop-bucket", "s3:bucket"),
    ]  # fmt: skip
    infra.readers["azure"].resources = []
    await infra.synced("aws1")
    await infra.synced("az1")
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
