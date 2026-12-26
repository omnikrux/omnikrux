"""The grade end to end: a scan grades its account, findings open, resolve, dismiss and reopen,
reads the scan missed are not checked, and a grading failure never fails the scan."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from omnikrux.infra import grade, rules
from omnikrux.infra.models import (
    Account,
    Environment,
    Finding,
    Grade,
    Resource,
    SplitMember,
    SplitState,
)
from tests.infra.conftest import NOW
from tests.infra.grade_estate import CASES, PROD, TAGGED, aws, estate

AWS = {"id": "aws1", "provider": "aws", "name": "Acme", "scope": "111122223333"}
GCP = {"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": "p1"}
OCI = {"id": "oci1", "provider": "oci", "name": "Shop", "scope": "ocid1.tenancy.oc1..shop"}


async def _aws(infra, resources, coverage=(), seconds=5) -> None:
    infra.hub.accounts = [AWS]
    infra.readers["aws"].resources = list(resources)
    infra.readers["aws"].coverage = list(coverage)
    await infra.synced("aws1", seconds)


async def _findings(infra, **query) -> list[dict]:
    answer = await infra.client.get("/api/infra/grade/findings", params=query)
    assert answer.status_code == 200, answer.text
    return answer.json()["items"]


async def test_a_scan_grades_every_rule_on_the_estate(infra):
    infra.hub.accounts = [AWS, {"id": "az1", "provider": "azure", "name": "Contoso", "scope": "t"},
                          GCP, OCI,
                          {"id": "hz1", "provider": "hetzner", "name": "Shop", "scope": "Shop"},
                          {"id": "d1", "provider": "digitalocean", "name": "Shop", "scope": "Shop"},
                          {"id": "cf1", "provider": "cloudflare", "name": "Shop", "scope": "Shop"},
                          {"id": "pv1", "provider": "proxmox", "name": "Lab", "scope": "pve.lan:8006"},
                          {"id": "vc1", "provider": "vsphere", "name": "VC", "scope": "vc.lan"}]  # fmt: skip
    for provider in (
        "aws",
        "azure",
        "cloudflare",
        "digitalocean",
        "gcp",
        "hetzner",
        "oci",
        "proxmox",
        "vsphere",
    ):
        infra.readers[provider].resources = estate(provider)
    await infra.synced(seconds=30)
    fired = {(f["resource_name"], f["rule"]) for f in await _findings(infra)}
    for rule_id, pairs in CASES.items():
        for bad, good in pairs:
            assert (bad.name, rule_id) in fired, (rule_id, bad.name)
            assert (good.name, rule_id) not in fired, (rule_id, good.name)
    ssh = await _findings(infra, resource=rules.resource_id("aws1", estate("aws")[0].native_id))
    assert {(f["rule"], f["severity"], f["category"]) for f in ssh} == {
        ("open-admin-ports", "high", "security")
    }
    assert ssh[0]["why"] and ssh[0]["fix"] and ssh[0]["provider"] == "aws"
    bucket = [f for f in await _findings(infra, severity="high", category="security")
              if f["rule"] == "public-storage" and f["provider"] == "aws"]  # fmt: skip
    assert [f["resource_name"] for f in bucket] == ["acme-public"]
    body = (await infra.client.get("/api/infra/grade")).json()
    assert 0 < body["score"] < 100 and body["letter"] in "ABCDF"
    assert [c["category"] for c in body["categories"]] == [
        "security",
        "reliability",
        "cost",
        "tidiness",
    ]
    assert all(c["score"] is not None and c["open"] > 0 for c in body["categories"])
    assert body["counts"]["high"] > 0 and body["graded_at"] == NOW.isoformat()
    assert body["checked"] == len(grade.RULES)
    listed = (await infra.client.get("/api/infra/grade/rules")).json()["items"]
    assert {r["id"] for r in listed} == set(grade.RULES) and set(listed[0]) == {
        "id",
        "title",
        "category",
        "severity",
        "providers",
        "fixable",
    }


@pytest.mark.parametrize("account", [GCP, OCI])
async def test_google_and_oracle_accounts_get_a_letter(infra, account):
    infra.hub.accounts = [account]
    infra.readers[account["provider"]].resources = estate(account["provider"])
    await infra.synced(account["id"])
    body = (await infra.client.get("/api/infra/grade")).json()
    assert body["letter"] in "BCDF" and 0 < body["score"] < 100  # every failing case: not an A
    assert body["checked"] == len(
        [r for r in grade.RULES.values() if account["provider"] in r.providers]
    )
    found = [f for f in await _findings(infra) if f["rule"] == "public-storage"]
    assert [f["provider"] for f in found] == [account["provider"]]


async def test_tagging_resolves_the_finding_on_the_next_scan(infra):
    box = aws("i-orphan", "ec2:instance", state="running", tags={"service": "shop", "env": "dev"})
    await _aws(infra, [box])
    [finding] = await _findings(infra)
    assert finding["rule"] == "no-owner-tag"
    first = (await infra.client.get("/api/infra/grade")).json()
    assert first["score"] < 100
    box.tags = dict(TAGGED)
    await infra.synced("aws1")
    assert await _findings(infra) == []
    [gone] = await _findings(infra, status="resolved")
    assert gone["id"] == finding["id"]
    assert (await infra.client.get("/api/infra/grade")).json()["score"] == 100
    box.tags = {}  # fires again: open once more
    await infra.synced("aws1")
    assert {f["id"] for f in await _findings(infra)} >= {finding["id"]}


async def test_dismiss_counts_as_passed_is_audited_and_reopens(infra):
    await _aws(infra, [aws("db-open", "rds:db", {"PubliclyAccessible": True})])
    [finding] = await _findings(infra)
    before = (await infra.client.get("/api/infra/grade")).json()["score"]
    url = f"/api/infra/grade/findings/{finding['id']}"
    for reason in ("", "   ", "x" * 501):
        assert (
            await infra.client.post(f"{url}/dismiss", json={"reason": reason})
        ).status_code == 422
    assert (await infra.client.post(f"{url}/dismiss", json={})).status_code == 422
    answer = await infra.client.post(f"{url}/dismiss", json={"reason": " Behind a VPN only "})
    assert answer.status_code == 200, answer.text
    out = answer.json()
    assert out["status"] == "dismissed" and out["reason"] == "Behind a VPN only"
    assert out["dismissed_by"] and out["dismissed_at"]
    record = infra.hub.audit[-1]
    assert record["action"] == "infra_finding_dismiss" and record["outcome"] == "succeeded"
    assert record["details"]["reason"] == "Behind a VPN only"
    assert await _findings(infra) == []
    assert [f["id"] for f in await _findings(infra, status="dismissed")] == [finding["id"]]
    assert (await infra.client.get("/api/infra/grade")).json()["score"] == 100 > before
    again = await infra.client.post(f"{url}/dismiss", json={"reason": "again"})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "dismissed"
    await infra.synced("aws1")  # still fires: stays dismissed
    assert [f["status"] for f in await _findings(infra, status="dismissed")] == ["dismissed"]
    answer = await infra.client.post(f"{url}/reopen")
    assert answer.status_code == 200 and answer.json()["status"] == "open"
    assert answer.json()["reason"] is None
    assert infra.hub.audit[-1]["action"] == "infra_finding_reopen"
    again = await infra.client.post(f"{url}/reopen")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "open"
    missing = await infra.client.post("/api/infra/grade/findings/nope/reopen")
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "not_found"


async def test_a_rule_that_stops_applying_resolves_its_finding(infra):
    db = aws("db-onezone", "rds:db", {"MultiAZ": True, "DeletionProtection": True}, tags=PROD)
    db.props["MultiAZ"] = False
    await _aws(infra, [db])
    [finding] = await _findings(infra)
    assert finding["rule"] == "aws-rds-single-az"
    db.tags = dict(TAGGED)  # no longer production
    await infra.synced("aws1")
    assert await _findings(infra) == []
    assert [f["id"] for f in await _findings(infra, status="resolved")] == [finding["id"]]


async def test_a_scan_that_moves_the_finding_first_wins(infra, monkeypatch):
    await _aws(infra, [aws("db-open", "rds:db", {"PubliclyAccessible": True})])
    [finding] = await _findings(infra)
    begin = grade.begin

    async def scan_meanwhile(*args):
        record = await begin(*args)
        async with infra.app.state.sessionmaker() as session:
            (await session.get(Finding, finding["id"])).status = "resolved"
            await session.commit()
        return record

    monkeypatch.setattr(grade, "begin", scan_meanwhile)
    answer = await infra.client.post(
        f"/api/infra/grade/findings/{finding['id']}/dismiss", json={"reason": "ok"}
    )
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "resolved"
    assert infra.hub.audit[-1]["outcome"] == "failed"
    assert [f["id"] for f in await _findings(infra, status="resolved")] == [finding["id"]]


async def test_dismiss_changes_nothing_when_the_audit_is_down(infra):
    await _aws(infra, [aws("db-open", "rds:db", {"PubliclyAccessible": True})])
    [finding] = await _findings(infra)
    infra.hub.audit_down = True
    answer = await infra.client.post(
        f"/api/infra/grade/findings/{finding['id']}/dismiss", json={"reason": "ok"}
    )
    assert answer.status_code == 503
    assert [f["id"] for f in await _findings(infra)] == [finding["id"]]


async def test_reads_the_scan_missed_are_not_checked(infra):
    denied = {"service": "rds", "region": "eu-west-1", "status": "denied", "count": 0,
              "action": "rds:DescribeDBInstances", "message": None}  # fmt: skip
    off = {"service": "rds", "region": "ap-east-1", "status": "not_enabled", "count": 0,
           "action": None, "message": None}  # fmt: skip
    await _aws(infra, [aws("acme-unknown", "s3:bucket"), aws("i-owned", "ec2:instance", state="running")],
               [denied, denied | {"region": "us-east-1"}, off])  # fmt: skip
    body = (await infra.client.get("/api/infra/grade")).json()
    rds = {r.id for r in grade.RULES.values() if r.service in ("rds", "") and "aws" in r.providers}
    async with infra.app.state.sessionmaker() as session:
        ran = {
            x for line in (await session.get(Grade, "aws1")).checks.values() for x in line.split()
        }
    assert ran and body["checked"] == len(ran)
    assert body["not_checked"] == len((rds | {"public-storage"}) - ran)  # ran somewhere is checked
    why = {(w["service"], w["reason"]) for w in body["not_checked_why"]}
    assert ("rds", "eu-west-1, us-east-1: The cloud refused rds:DescribeDBInstances.") in why
    assert any("Open the bucket" in reason for _, reason in why)
    assert not any("ap-east-1" in reason for _, reason in why)
    assert body["score"] == 100  # the unknown bucket is not counted as passed or failed
    assert await _findings(infra) == []


@pytest.mark.parametrize(
    ("provider", "service"), [("digitalocean", "spaces:bucket"), ("cloudflare", "r2:bucket")]
)
def test_a_refused_read_is_named_for_the_small_clouds(provider, service):
    row = SimpleNamespace(
        service=service, region="global", status="denied", message=None, action=None
    )
    [gap] = grade._gaps(provider, [row])
    assert "public-storage" in gap["rules"]


async def test_a_read_that_failed_leaves_its_rows_not_checked(infra):
    box = aws("i-orphan", "ec2:instance", state="running", tags={})
    await _aws(infra, [box])
    assert len(await _findings(infra)) == 3
    infra.readers["aws"].resources = []
    infra.readers["aws"].unread = {("ec2", "eu-west-1")}
    infra.app.state.clock = lambda: NOW + timedelta(minutes=20)
    await infra.synced("aws1")
    body = (await infra.client.get("/api/infra/grade")).json()
    assert body["score"] is None and body["letter"] is None and body["checked"] == 0
    assert body["not_checked"] == 4  # the three tag rules and stopped-vm-disks
    assert any(w["reason"] == grade.NOT_READ for w in body["not_checked_why"])
    assert len(await _findings(infra)) == 3  # unchanged until it is read again


async def test_a_grading_failure_never_fails_the_scan(infra, monkeypatch):
    async def broken(*_args):
        raise RuntimeError("bug")

    monkeypatch.setattr(grade, "run", broken)
    await _aws(infra, [aws("i-owned", "ec2:instance", state="running")])
    async with infra.app.state.sessionmaker() as session:
        account = await session.get(Account, "aws1")
        assert account.error is None and account.updated_at is not None and account.resources == 1
    body = (await infra.client.get("/api/infra/grade")).json()
    assert body["score"] is None and body["graded_at"] is None


async def test_states_have_their_own_score_and_rows_go_with_the_account(infra):
    good, bad = (
        aws("i-owned", "ec2:instance", state="running"),
        aws("db-open", "rds:db", {"PubliclyAccessible": True}),
    )
    denied = {"service": "rds", "region": "us-east-1", "status": "denied", "count": 0,
              "action": "rds:DescribeDBInstances", "message": None}  # fmt: skip
    await _aws(infra, [good, bad], [denied])
    async with infra.app.state.sessionmaker() as session:
        session.add(Environment(id="env1", service="shop", name="prod", account_ids=["aws1"],
                                definitions=[], created_at=NOW))  # fmt: skip
        session.add(SplitState(id="st1", account_id="aws1", name="shop prod", kind="service",
                               reasons=[], environment_id="env1", created_at=NOW))  # fmt: skip
        session.add(SplitMember(resource_id=rules.resource_id("aws1", bad.native_id),
                                account_id="aws1", state_id="st1", type=bad.type, why="tags"))  # fmt: skip
        await session.commit()
    body = (await infra.client.get("/api/infra/grade")).json()
    [state] = body["states"]
    assert state["environment_id"] == "env1" and state["name"] == "shop/prod"
    assert state["open"] == 1 and state["score"] < 100
    scoped = (await infra.client.get("/api/infra/grade", params={"environment": "env1"})).json()
    assert scoped["score"] == state["score"] and scoped["counts"]["high"] == 1
    assert scoped["resources"] == 1 and body["resources"] == 2
    assert any(w["service"] == "rds" for w in scoped["not_checked_why"])  # the account's gap
    one = (await infra.client.get("/api/infra/grade", params={"resource": rules.resource_id(
        "aws1", good.native_id)})).json()  # fmt: skip
    assert one["score"] == 100 and one["resources"] == 1 and one["states"] == []
    assert one["counts"]["high"] == 0 and one["not_checked_why"] == []
    nowhere = await infra.client.get("/api/infra/grade", params={"resource": "nope"})
    assert nowhere.status_code == 404 and nowhere.json()["detail"]["code"] == "not_found"
    [finding] = await _findings(infra, environment="env1")
    assert finding["environment_id"] == "env1" and finding["environment_name"] == "shop/prod"
    missing = await infra.client.get("/api/infra/grade", params={"environment": "nope"})
    assert missing.status_code == 404
    infra.hub.accounts = []
    await infra.app.state.syncer.forget_unlisted(set())
    async with infra.app.state.sessionmaker() as session:
        assert list(await session.scalars(select(Finding))) == []
        assert list(await session.scalars(select(Resource))) == []


@pytest.mark.parametrize("bad", ["status=gone", "severity=urgent", "category=style"])
async def test_findings_filters_are_checked(infra, bad):
    key, value = bad.split("=")
    assert (
        await infra.client.get("/api/infra/grade/findings", params={key: value})
    ).status_code == 422


async def test_grading_five_thousand_resources_stays_quick(infra):
    import time

    many = [aws(f"i-{n}", "ec2:instance", state="running",
                tags={} if n % 3 else TAGGED) for n in range(5000)]  # fmt: skip
    await _aws(infra, many, seconds=120)
    started = time.perf_counter()
    await grade.run(infra.app.state, "aws1", NOW)
    # about 3 s alone and 11 s beside other tests; 30 s holds there and still catches a real slowdown
    assert time.perf_counter() - started < 30
    total = (await infra.client.get("/api/infra/grade/findings")).json()["total"]
    assert total == 3 * sum(1 for n in range(5000) if n % 3)


async def test_what_the_cloud_made_is_not_graded_and_its_findings_resolve(infra):
    box = aws("i-made", "ec2:instance", state="running", tags={})
    await _aws(infra, [box])
    assert len(await _findings(infra)) == 3
    box.ownership, box.reason = "cloud_made", "Made by AWS."
    await infra.synced("aws1")
    assert await _findings(infra) == []
    body = (await infra.client.get("/api/infra/grade")).json()
    assert body["resources"] == 0 and body["score"] is None


async def test_tag_rules_alone_give_no_score_and_low_findings_no_f(infra):
    # a VPC has tag rules only; a stopped VM with no tags fails nothing but low rules
    await _aws(infra, [aws("vpc-1", "ec2:vpc", tags={})])
    body = (await infra.client.get("/api/infra/grade")).json()
    assert body["score"] is None and body["letter"] is None and body["tags_only"] is True
    assert body["categories"][-1]["letter"] == "D"  # tidiness is the tags
    await _aws(infra, [aws("i-stopped", "ec2:instance", state="stopped", tags={})])
    body = (await infra.client.get("/api/infra/grade")).json()
    assert body["counts"]["low"] >= 3 and body["counts"]["high"] == 0
    assert body["score"] == 60 and body["letter"] == "D" and body["tags_only"] is False


async def test_each_rule_that_did_not_run_is_named_once_and_counted(infra):
    denied = {"service": "rds", "region": "eu-west-1", "status": "denied", "count": 0,
              "action": "rds:DescribeDBInstances", "message": None}  # fmt: skip
    await _aws(infra, [aws("acme-unknown", "s3:bucket")], [denied])
    body = (await infra.client.get("/api/infra/grade")).json()
    named = {(w["rule"], w["title"]) for w in body["not_checked_why"]}
    assert body["not_checked"] == len(named) > 1
    assert ("public-storage", grade.RULES["public-storage"].title) in named


async def _put_aside(infra, until: str | None):
    """One open finding (a public database), dismissed through the API."""
    await _aws(infra, [aws("db-open", "rds:db", {"PubliclyAccessible": True})])
    [finding] = await _findings(infra)
    body = {"reason": "Behind a VPN"} | ({"until": until} if until else {})
    answer = await infra.client.post(
        f"/api/infra/grade/findings/{finding['id']}/dismiss", json=body
    )
    return finding, answer


async def test_until_takes_a_day_from_tomorrow_to_a_year(infra):
    for day in ("2026-12-07", "2026-12-06", "2027-12-09", "soon"):
        _, answer = await _put_aside(infra, day)
        assert answer.status_code == 422, day
    _, answer = await _put_aside(infra, "2027-12-07")
    assert answer.status_code == 200 and answer.json()["dismissed_until"] == "2027-12-07"
    assert infra.hub.audit[-1]["details"]["until"] == "2027-12-07"


async def test_a_finding_put_aside_comes_back_after_its_last_day_once(infra):
    finding, answer = await _put_aside(infra, "2027-01-31")
    assert answer.json()["dismissed_until"] == "2027-01-31"
    infra.app.state.clock = lambda: NOW.replace(year=2027, month=1, day=31)  # the last day
    assert await _findings(infra) == []
    infra.app.state.clock = lambda: NOW.replace(year=2027, month=2, day=1)
    reads = await asyncio.gather(*[infra.client.get("/api/infra/grade/findings") for _ in range(4)])
    assert all(r.status_code == 200 for r in reads)
    [back] = await _findings(infra)
    assert back["id"] == finding["id"] and back["status"] == "open"
    assert back["dismissed_until"] is None and back["reason"] is None
    expired = [a for a in infra.hub.audit if a["action"] == "infra_finding_expire"]
    assert len(expired) == 1 and expired[0]["outcome"] == "succeeded"
    assert "reason" not in expired[0]["details"]


async def test_a_finding_whose_problem_is_gone_by_then_resolves_and_stays_gone(infra):
    db = aws("db-open", "rds:db", {"PubliclyAccessible": True})
    await _aws(infra, [db])
    [finding] = await _findings(infra)
    url = f"/api/infra/grade/findings/{finding['id']}/dismiss"
    await infra.client.post(url, json={"reason": "Later", "until": "2027-01-31"})
    infra.app.state.clock = lambda: NOW.replace(year=2027, month=2, day=1)
    db.props["PubliclyAccessible"] = False
    await infra.synced("aws1")
    assert await _findings(infra) == []
    assert [f["id"] for f in await _findings(infra, status="resolved")] == [finding["id"]]
    assert not [a for a in infra.hub.audit if a["action"] == "infra_finding_expire"]


async def test_a_finding_still_there_on_the_first_of_february_counts_as_new(infra):
    await _put_aside(infra, "2027-01-31")
    infra.hub.notices.clear()
    infra.app.state.clock = lambda: NOW.replace(year=2027, month=2, day=1)
    await infra.synced("aws1")  # the scan reopens it before the page is read
    assert [f["status"] for f in await _findings(infra)] == ["open"]
    assert [n["title"] for n in infra.hub.notices] == ["Cloud found 1 new problem"]


async def test_a_finding_stays_aside_when_the_audit_is_down(infra):
    await _put_aside(infra, "2027-01-31")
    infra.app.state.clock = lambda: NOW.replace(year=2027, month=2, day=1)
    infra.hub.audit_down = True
    assert await _findings(infra) == []
    infra.hub.audit_down = False
    assert len(await _findings(infra)) == 1


async def test_a_finding_opened_by_a_page_read_tells_once_and_the_scan_adds_none(infra):
    await _put_aside(infra, "2027-01-31")
    infra.hub.notices.clear()
    infra.app.state.clock = lambda: NOW.replace(year=2027, month=2, day=1)
    assert len(await _findings(infra)) == 1 and len(await _findings(infra)) == 1
    assert [n["title"] for n in infra.hub.notices] == ["Cloud found 1 new problem"]
    await infra.synced("aws1")
    assert len(infra.hub.notices) == 1
