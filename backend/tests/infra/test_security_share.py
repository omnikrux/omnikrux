"""The Cloud app shares its grade's open security findings, read only, with the Compliance app
(through the hub relay)."""

from omnikrux.infra.grade import EXPOSURE
from tests.infra.conftest import NOW
from tests.infra.grade_estate import estate

AWS = {"id": "aws1", "provider": "aws", "name": "Acme", "scope": "111122223333"}


async def test_shares_each_accounts_open_security_findings(infra):
    infra.hub.accounts = [AWS]
    infra.readers["aws"].resources = estate("aws")
    await infra.synced("aws1")
    listed = await infra.client.get("/api/infra/grade/findings", params={"category": "security"})
    security = listed.json()["items"]
    dismissed = security[0]
    answer = await infra.client.post(
        f"/api/infra/grade/findings/{dismissed['id']}/dismiss", json={"reason": "a lab"}
    )
    assert answer.status_code == 200, answer.text

    answer = await infra.client.get("/internal/security")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["truncated"] is False
    [account] = body["accounts"]
    assert {k: account[k] for k in ("id", "name", "provider", "graded_at", "error")} == {
        "id": "aws1", "name": "Acme", "provider": "aws", "graded_at": NOW.isoformat(),
        "error": None,
    }  # fmt: skip
    assert account["letter"] in "ABCDF" and 0 <= account["score"] < 100
    shared = account["findings"]
    assert len(shared) == len(security) - 1  # open only: the dismissed one is left out
    assert (dismissed["rule"], dismissed["resource_name"]) not in {
        (f["rule"], f["resource"]) for f in shared
    }
    assert set(shared[0]) - {"exposure"} == {
        "rule",
        "title",
        "severity",
        "resource",
        "type",
        "region",
        "found_at",
    }
    assert {f["severity"] for f in shared} <= {"high", "medium", "low"}


async def test_an_account_never_graded_is_said_so(infra):
    infra.hub.accounts = [AWS]
    infra.readers["aws"].fail = RuntimeError("no way in")
    await infra.synced("aws1")
    [account] = (await infra.client.get("/internal/security")).json()["accounts"]
    assert account["graded_at"] is None and account["score"] is None
    assert account["findings"] == [] and account["error"]


async def test_the_share_needs_the_join_key(infra):
    answer = await infra.client.get("/internal/security", headers={"X-OmniKrux-Join-Key": "x" * 40})
    assert answer.status_code == 401


async def test_exposure_findings_say_where_the_entry_point_is(infra):
    infra.hub.accounts = [AWS]
    infra.readers["aws"].resources = estate("aws")
    await infra.synced("aws1")
    [account] = (await infra.client.get("/internal/security")).json()["accounts"]
    exposed = [f for f in account["findings"] if "exposure" in f]
    assert exposed and {f["rule"] for f in exposed} <= EXPOSURE
    assert all(set(f["exposure"]) == {"address", "ports", "resource_kind"} for f in exposed)
    assert all("exposure" not in f for f in account["findings"] if f["rule"] not in EXPOSURE)
