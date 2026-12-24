"""The identity read for Security: what the sync keeps of AWS, GCP and Azure access, and what
`/internal/identity` answers. Nothing secret is kept; what was not read is null and Not checked."""

from datetime import UTC, datetime

from omnikrux.infra import identity
from omnikrux.infra.providers import aws
from omnikrux.infra.providers.base import Found
from tests.infra.conftest import NOW, FakeReader, served
from tests.infra.gcp_estate import PROD, estate
from tests.infra.test_gcp_scan import gcp_app
from tests.infra.test_providers_aws import CREDS, reads
from tests.infra.test_providers_fakes import make_ctx

KEY = "AKIAEXAMPLESECRET1234"
HEADER = ("user,arn,user_creation_time,password_enabled,password_last_used,mfa_active,"
          "access_key_1_active,access_key_1_last_used_date,access_key_2_active,"
          "access_key_2_last_used_date")  # fmt: skip
ROOT = "<root_account>,arn:root,2020-01-01T00:00:00+00:00,not_supported,2026-12-01T00:00:00+00:00,false,true,N/A,false,N/A"  # fmt: skip
ALICE = "alice,arn:alice,2020-01-01T00:00:00+00:00,true,2026-06-01T00:00:00+00:00,false,true,2026-03-01T00:00:00+00:00,false,N/A"  # fmt: skip
REPORT = f"{HEADER}\n{ROOT}\n{ALICE}"
OLD = datetime(2025, 1, 1, tzinfo=UTC)


async def test_aws_keeps_the_report_and_key_ages_never_a_key_id():
    answers = {
        ("iam", "list_users"): {"Users": [{"Arn": "arn:alice", "UserName": "alice"}]},
        ("iam", "generate_credential_report"): {"State": "COMPLETE"},
        ("iam", "get_credential_report"): {"Content": REPORT.encode()},
        ("iam", "list_access_keys"): {"AccessKeyMetadata": [
            {"AccessKeyId": KEY, "Status": "Active", "CreateDate": OLD}]},
        ("iam", "get_access_key_last_used"): {"AccessKeyLastUsed": {"LastUsedDate": NOW}},
        ("iam", "list_attached_user_policies"): {"AttachedPolicies": [
            {"PolicyName": "AdministratorAccess"}]},
    }  # fmt: skip
    got = await aws.collect(make_ctx(CREDS, aws=reads(answers)))
    by = {r.type: r for r in got.resources if r.type.startswith("iam:") and r.type != "iam:role"}
    alice, root = by["iam:user"].facts["identity"], by["iam:root"].facts["identity"]
    assert alice["console"] is True and alice["mfa"] is False and alice["admin"] is True
    assert alice["keys"] == [{"hint": KEY[-4:], "created": OLD.isoformat(),
                              "last_used": NOW.isoformat(), "active": True}]  # fmt: skip
    assert root == {"last_used": "2026-12-01T00:00:00+00:00", "mfa": False, "keys": 1}
    assert KEY not in repr([r.facts for r in got.resources])


async def test_aws_report_refused_leaves_the_facts_out_and_says_so():
    from omnikrux.cloud.http import CloudError

    answers = {("iam", "list_users"): {"Users": [{"Arn": "arn:bob", "UserName": "bob"}]},
               ("iam", "generate_credential_report"): CloudError("no", status=403)}  # fmt: skip
    got = await aws.collect(make_ctx(CREDS, aws=reads(answers)))
    assert not any(r.type == "iam:root" for r in got.resources)
    bob = next(r for r in got.resources if r.type == "iam:user")
    assert "identity" not in bob.facts
    state = {c["service"]: c["status"] for c in got.coverage}
    assert state["iam-credentials"] == "denied" and state.get("iam") != "denied"  # grade is safe


async def test_gcp_owners_and_user_keys_are_read_without_a_key_name_leaving(tmp_path, fake_cloud):
    estate(fake_cloud)
    app_sa = f"shop-app@{PROD}.iam.gserviceaccount.com"
    fake_cloud.gcp.owners[PROD] = ["user:ann@example.com", f"serviceAccount:{app_sa}",
                                   "user:bob@example.com"]  # fmt: skip
    fake_cloud.gcp.keys[app_sa] = [{
        "name": f"projects/{PROD}/serviceAccounts/{app_sa}/keys/0123456789abcdef-SECRET9z",
        "validAfterTime": "2025-01-01T00:00:00Z"}]  # fmt: skip
    async with gcp_app(tmp_path, fake_cloud) as it:
        answer = (await it.client.get("/internal/identity")).json()
    [account] = answer["accounts"]
    assert account["provider"] == "gcp" and account["read"] is True
    names = {p["name"]: p for p in account["principals"]}
    assert names["ann@example.com"]["owner"] is True and names["ann@example.com"]["kind"] == "user"
    sa = next(p for p in account["principals"] if p["kind"] == "service_account" and p["owner"])
    assert sa["keys"] == [{"hint": "ET9z", "created": "2025-01-01T00:00:00Z",
                           "last_used": None, "active": True}]  # fmt: skip
    assert "SECRET" not in repr(answer)
    # the locked project could not be searched: its owners are Not checked, not "none"
    assert "owners" in {n["check"] for n in account["not_checked"]}
    assert {"key_use"} <= {n["check"] for n in account["not_checked"]}


async def test_the_route_for_azure_a_failing_account_and_other_clouds(tmp_path):
    admin = Found("pid-1", "pid-1", "entra:user", None, "sub-1",
                  cells={"roles": "Owner at /subscriptions/s; Reader at /"}, ownership="elsewhere")  # fmt: skip
    reader = Found("pid-2", "pid-2", "entra:group", None, "sub-1", cells={"roles": "Reader at /"},
                   ownership="elsewhere")  # fmt: skip
    rg = Found("pid-3", "pid-3", "entra:user", None, "sub-1",
               cells={"roles": "Owner at /subscriptions/s/resourceGroups/rg"}, ownership="elsewhere")  # fmt: skip
    readers = {"azure": FakeReader([admin, reader, rg],
                                   coverage=[{"service": "iam", "region": "s", "status": "read", "count": 2}]),
               "hetzner": FakeReader(), "aws": FakeReader(fail=RuntimeError("no way in"))}  # fmt: skip
    async with served(tmp_path, readers) as it:
        it.hub.accounts = [
            {"id": "az", "provider": "azure", "name": "A", "scope": "sub-1"},
            {"id": "hz", "provider": "hetzner", "name": "B", "scope": "x"},
            {"id": "aw", "provider": "aws", "name": "C", "scope": "1"},
        ]  # fmt: skip
        for a in ("az", "hz", "aw"):
            await it.synced(a)
        body = (await it.client.get("/internal/identity")).json()
        denied = await it.client.get(
            "/internal/identity", headers={"X-OmniKrux-Join-Key": "x" * 40}
        )
    accounts = {a["name"]: a for a in body["accounts"]}
    azure = accounts["A"]
    assert {p["name"]: (p["owner"], p["admin"], p["mfa"], p["guest"]) for p in azure["principals"]} == {
        "pid-1": (True, True, None, None), "pid-2": (False, False, None, None),
        "pid-3": (False, False, None, None)}  # fmt: skip
    assert {n["check"] for n in azure["not_checked"]} == {"mfa", "guests"}
    assert accounts["B"]["read"] is False and "not read" in accounts["B"]["reason"]
    assert accounts["C"]["read"] is False and accounts["C"]["reason"]
    assert denied.status_code == 401


async def test_the_limit_holds_across_accounts(tmp_path, monkeypatch):
    monkeypatch.setattr(identity, "CAP", 3)
    rows = [Found(f"pid-{n}", f"pid-{n}", "entra:user", None, "sub-1",
                  cells={"roles": "Reader at /"}, ownership="elsewhere") for n in range(5)]  # fmt: skip
    async with served(tmp_path, {"azure": FakeReader(rows)}) as it:
        it.hub.accounts = [{"id": a, "provider": "azure", "name": a, "scope": "sub-1"}
                           for a in ("one", "two")]  # fmt: skip
        for a in ("one", "two"):
            await it.synced(a)
        body = (await it.client.get("/internal/identity")).json()
    assert sum(len(a["principals"]) for a in body["accounts"]) == 3 and body["truncated"] is True
