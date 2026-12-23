"""Scans that also read repo settings, organizations and run history: findings, the parts not
checked, 90 days of run summaries read once and then only what is new."""

from datetime import UTC, datetime, timedelta

from omnikrux.secops import scanner
from omnikrux.secops.facts import BranchRules, Member, OrgSettings, Run
from omnikrux.secops.platforms import PlatformError
from tests.secops.conftest import connect, rescan

FILES = {"acme/web": {"Dockerfile": "FROM node:22\n"}}


def run(n: int, days_ago: float, status="success") -> Run:
    created = datetime.now(UTC) - timedelta(days=days_ago)
    return Run(f"{n}:1", ".github/workflows/ci.yml", f"c{n}", "main", "push", status, created,
               created + timedelta(minutes=5))  # fmt: skip


async def get(client, path: str) -> dict:
    return (await client.get(f"/api/secops{path}")).json()


async def test_settings_and_org_findings_and_the_not_checked_list(sec, app_for):
    sec.platform.files = dict(FILES)
    sec.platform.branch_rules = {"acme/web": BranchRules("main", protected=False)}
    sec.platform.missing = {"acme/web": {"secrets": "Secrets: read on the repo"}}
    sec.platform.org_list = [OrgSettings("acme", members=(Member("ada", "owner", mfa=False),),
                                         missing={"apps": "Organization: read"})]  # fmt: skip
    admin = await app_for("admin")
    conn = await connect(admin)
    assert conn["scan"]["state"] == "done"
    found = (await get(admin, "/findings"))["findings"]
    by = {f["check"]: f for f in found}
    assert by["id.owner-no-mfa"]["severity"] == "critical"
    assert (
        by["id.owner-no-mfa"]["repo"] is None
        and by["id.owner-no-mfa"]["place"] == "Organization acme"
    )
    assert by["id.owner-no-mfa"]["target"]["kind"] == "org"
    assert by["plat.default-unprotected"]["repo"]["full_name"] == "acme/web"
    assert by["plat.default-unprotected"]["target"]["kind"] == "setting"
    assert sec.hub.notices[0]["title"] == "Security: 1 new critical finding"
    gaps = (await get(admin, "/not-checked"))["not_checked"]
    assert {(g["field"], g["need"], g["org"]) for g in gaps} == {
        ("secrets", "Secrets: read on the repo", None),
        ("apps", "Organization: read", "acme"),
    }

    # Fixed on the platform: both close. An unreadable field leaves its finding as it was.
    sec.platform.branch_rules = {"acme/web": BranchRules("main", protected=True)}
    sec.platform.missing = {}
    sec.platform.org_list = [OrgSettings("acme", members=(Member("ada", "owner", mfa=True),))]
    await rescan(admin, conn["id"])
    closed = {
        f["check"]: f["status"] for f in (await get(admin, "/findings?status=all"))["findings"]
    }
    assert closed == {"id.owner-no-mfa": "fixed", "plat.default-unprotected": "fixed"}
    assert (await get(admin, "/not-checked"))["not_checked"] == []

    sec.platform.branch_rules = {"acme/web": BranchRules("main", protected=False)}
    await rescan(admin, conn["id"])
    sec.platform.branch_rules = {"acme/web": BranchRules("main")}
    sec.platform.missing = {"acme/web": {"branch": "Administration: read on the repo"}}
    await rescan(admin, conn["id"])
    again = {f["check"]: f["status"] for f in (await get(admin, "/findings"))["findings"]}
    assert again == {"plat.default-unprotected": "open"}  # not read: not passed


async def test_a_vanished_organization_closes_its_findings(sec, app_for):
    sec.platform.files = dict(FILES)
    sec.platform.org_list = [OrgSettings("acme", members=(Member("ada", "owner", mfa=False),))]
    admin = await app_for("admin")
    conn = await connect(admin)
    sec.platform.org_list = []
    await rescan(admin, conn["id"])
    only = (await get(admin, "/findings?status=all"))["findings"]
    assert [(f["status"], f["note"]) for f in only] == [
        ("gone", "The organization is no longer visible to the token.")
    ]


async def test_runs_are_read_once_then_only_the_new_ones(sec, app_for):
    sec.platform.files = dict(FILES)
    sec.platform.run_list = {"acme/web": [run(2, 1), run(1, 5), run(0, 100)]}
    admin = await app_for("admin")
    conn = await connect(admin)
    ((_, since),) = sec.platform.run_calls
    assert datetime.now(UTC) - since > timedelta(days=89)  # the first read goes back 90 days
    page = await get(admin, "/pipelines?days=90")
    assert page["read"] and page["not_read"] == []
    (row,) = page["pipelines"]
    assert (
        row["pipeline"] == ".github/workflows/ci.yml" and row["runs"] == 2
    )  # the 100 day old one is out
    assert row["success_rate"] == 1.0 and row["minutes"] == 10 and len(row["weekly"]) == 13
    assert row["repo"]["full_name"] == "acme/web" and row["repo"]["platform"] == "github"

    sec.platform.run_list["acme/web"].insert(0, run(3, 0.1, "failure"))
    await rescan(admin, conn["id"])
    assert datetime.now(UTC) - sec.platform.run_calls[-1][1] < timedelta(days=3)  # only what is new
    (row,) = (await get(admin, "/pipelines?days=30"))["pipelines"]
    assert row["runs"] == 3 and row["success_rate"] == 2 / 3  # no run twice
    detail = await get(
        admin, f"/pipelines/detail?repo_id={row['repo']['id']}&pipeline={row['pipeline']}"
    )
    assert [r["commit"] for r in detail["latest"]] == ["c3", "c2", "c1"]
    assert detail["latest"][0]["failed_jobs"] == []


async def test_old_runs_are_deleted_on_each_scan(sec, app_for):
    sec.platform.files = dict(FILES)
    sec.platform.run_list = {"acme/web": [run(1, 80)]}
    admin = await app_for("admin")
    conn = await connect(admin)
    assert len((await get(admin, "/pipelines?days=90"))["pipelines"]) == 1
    real = sec.state.clock
    sec.state.clock = lambda: real() + timedelta(days=20)
    await rescan(admin, conn["id"])
    assert (await get(admin, "/pipelines?days=90"))["pipelines"] == []


async def test_runs_the_token_may_not_read_are_not_checked(sec, app_for):
    sec.platform.files = dict(FILES)
    sec.platform.run_error = {"acme/web": PlatformError("forbidden")}
    admin = await app_for("admin")
    await connect(admin)
    page = await get(admin, "/pipelines")
    assert not page["read"]
    assert [(n["repo"]["full_name"], n["need"]) for n in page["not_read"]] == [
        ("acme/web", "Actions: read on the repo")
    ]
    assert [(g["field"], g["need"]) for g in (await get(admin, "/not-checked"))["not_checked"]] == [
        ("runs", "Actions: read on the repo")
    ]


async def test_a_rate_limit_during_runs_pauses_then_resumes_without_a_second_run(sec, app_for):
    sec.platform.files = dict(FILES)
    sec.platform.run_list = {"acme/web": [run(1, 1)]}
    sec.platform.run_error = {"acme/web": PlatformError("rate_limited", "slow", 30)}
    admin = await app_for("admin")
    conn = await connect(admin)
    assert conn["scan"]["state"] == "waiting"
    real = sec.state.clock
    sec.state.clock = lambda: real() + timedelta(minutes=1)
    await scanner.tick(sec.state)
    from tests.secops.conftest import settled

    assert (await settled(admin, conn["scan"]["id"]))["state"] == "done"
    (row,) = (await get(admin, "/pipelines"))["pipelines"]
    assert row["runs"] == 1


async def test_changing_evidence_is_the_same_finding(sec, app_for):
    sec.platform.files = dict(FILES)
    sec.platform.org_list = [OrgSettings("acme", members=(Member("ada", "owner", mfa=False),))]
    admin = await app_for("admin")
    conn = await connect(admin)
    (first,) = (await get(admin, "/findings"))["findings"]
    await admin.patch(f"/api/secops/findings/{first['id']}", json={"owner_id": "u-ada"})
    sec.platform.org_list = [
        OrgSettings(
            "acme", members=(Member("ada", "owner", mfa=False), Member("bo", "admin", mfa=False))
        )
    ]
    scan = await rescan(admin, conn["id"])
    (again,) = (await get(admin, "/findings?status=all"))["findings"]
    assert (again["id"], again["owner_id"], again["status"]) == (first["id"], "u-ada", "open")
    assert scan["new_findings"] == 0 and len(sec.hub.notices) == 1


async def test_unreadable_orgs_and_empty_runs(sec, app_for):
    sec.platform.files = dict(FILES)

    async def forbidden():
        raise PlatformError("forbidden")

    sec.platform.orgs = forbidden
    admin = await app_for("admin")
    await connect(admin)
    gaps = (await get(admin, "/not-checked"))["not_checked"]
    assert [(g["field"], g["need"]) for g in gaps] == [("orgs", "Organization: members read")]
    page = await get(admin, "/pipelines")
    assert page["read"] and page["pipelines"] == []  # a complete read of no runs is a read
