from datetime import UTC, datetime

import httpx
import pytest

from omnikrux.secops.platforms import PlatformError, Repo
from omnikrux.secops.platforms.azure import AzureDevOps

from .fakeweb import TOKEN, Web, ok

BASE = "https://dev.azure.com/acme"
REPO = Repo("r1", "acme/Proj X/app", "main", "sha1", False, False, f"{BASE}/Proj%20X/_git/app")
PX = "/acme/Proj%20X/_apis"
SINCE = datetime(2026, 11, 1, tzinfo=UTC)


def az(web, base=BASE):
    return AzureDevOps(TOKEN, base, transport=web.transport)


def full_web():
    w = Web()
    w.on(
        "GET",
        f"{PX}/git/policy/configurations",
        ok(
            {
                "value": [
                    {
                        "isEnabled": True,
                        "isBlocking": True,
                        "type": {"id": "fa4e907d-c16b-4a4c-9dfa-4906e5d171dd"},
                        "settings": {"minimumApproverCount": 2, "resetOnSourcePush": True},
                    },
                    {
                        "isEnabled": True,
                        "isBlocking": True,
                        "type": {"id": "0609b952-1397-4640-95ec-e00a01b2c241"},
                        "settings": {"displayName": "CI", "buildDefinitionId": 4},
                    },
                    {
                        "isEnabled": True,
                        "isBlocking": True,
                        "type": {"id": "cbdc66da-9728-4af8-aada-9a5a32e4a226"},
                        "settings": {"statusName": "scan"},
                    },
                    {
                        "isEnabled": True,
                        "isBlocking": False,
                        "type": {"id": "fd2167ab-b0be-447a-8ec8-39368250530e"},
                        "settings": {},
                    },
                    {
                        "isEnabled": False,
                        "type": {"id": "fd2167ab-b0be-447a-8ec8-39368250530e"},
                        "settings": {},
                    },
                ]
            }
        ),
    )
    w.on(
        "GET",
        f"{PX}/distributedtask/variablegroups",
        ok(
            {
                "value": [
                    {"id": 3, "variables": {"KEY": {"isSecret": True}, "plain": {"value": "x"}}}
                ]
            }
        ),
    )
    w.on(
        "GET",
        f"{PX}/pipelines/pipelinepermissions/variablegroup/3",
        ok({"allPipelines": {"authorized": True}}),
    )
    w.on(
        "GET",
        f"{PX}/distributedtask/queues",
        ok(
            {
                "value": [
                    {"name": "Azure Pipelines", "pool": {"isHosted": True}},
                    {"name": "mine", "pool": {"isHosted": False}},
                ]
            }
        ),
    )
    return w


async def test_settings_reads_everything():
    w = full_web()
    s = await az(w).settings(REPO)
    assert s.missing == {}
    b = s.branch
    assert (b.protected, b.required_reviews, b.dismiss_stale_reviews, b.code_owner_reviews) == (
        True,
        2,
        True,
        False,
    )
    assert b.required_checks == ("CI", "scan") and b.force_push is None
    assert s.token_write_default is None and s.fork_approval is None
    assert [(x.name, x.level, x.reach) for x in s.secrets] == [("KEY", "org", "all")]
    assert [(r.name, r.self_hosted) for r in s.runners] == [
        ("Azure Pipelines", False),
        ("mine", True),
    ]
    cfg = next(r for r in w.seen if r.url.path.endswith("/git/policy/configurations"))
    assert cfg.url.params["refName"] == "refs/heads/main" and cfg.url.params["repositoryId"] == "r1"


async def test_unreadable_parts_are_missing_not_errors():
    s = await az(Web()).settings(REPO)
    assert set(s.missing) == {"branch", "secrets", "runners"}
    assert s.branch.protected is None and s.secrets is None


async def test_no_policy_means_unprotected():
    w = full_web()
    # the project wide list, which takes no repo filter, holds another repo's rule
    other = {"isEnabled": True, "isBlocking": True,
             "type": {"id": "fa4e907d-c16b-4a4c-9dfa-4906e5d171dd"},
             "settings": {"minimumApproverCount": 2}}  # fmt: skip
    w.on("GET", f"{PX}/policy/configurations", ok({"value": [other]}))
    w.on("GET", f"{PX}/git/policy/configurations", ok({"value": []}))
    b = (await az(w).settings(REPO)).branch
    assert (b.protected, b.required_reviews, b.required_checks) == (False, 0, ())


def vssps_web(members):
    w = Web()
    w.on(
        "GET",
        "/acme/_apis/graph/groups",
        ok(
            {
                "value": [
                    {
                        "principalName": "[acme]\\Project Collection Administrators",
                        "descriptor": "vssgp.X",
                    },
                    {"principalName": "[acme]\\Other", "descriptor": "vssgp.Y"},
                ]
            }
        ),
    )
    w.on("GET", "/acme/_apis/graph/memberships/vssgp.X", members)
    w.on(
        "GET",
        "/acme/_apis/graph/users/aad.A",
        ok({"principalName": "ann@acme.io", "mailAddress": "ann@acme.io"}),
    )
    return w


async def test_orgs_owners_from_the_collection_admin_group():
    w = vssps_web(ok({"value": [{"memberDescriptor": "aad.A"}, {"memberDescriptor": "vssgp.Z"}]}))
    [org] = await az(w).orgs()
    assert org.name == "acme" and [(m.login, m.role, m.mfa) for m in org.members] == [
        ("ann@acme.io", "owner", None)
    ]
    assert {r.url.host for r in w.seen} == {"vssps.dev.azure.com"}


async def test_orgs_without_the_right_and_on_server():
    [org] = await az(vssps_web(httpx.Response(403, json={}))).orgs()
    assert org.members is None and org.missing == {"members": "Project Collection Administrator"}
    w = Web()
    [org] = await az(w, "https://tfs.example.com/tfs/acme").orgs()
    assert org.members is None and w.seen == [] and "members" in org.missing


def build(i, result="succeeded", finish="2026-12-01T10:10:00Z"):
    return {
        "id": i,
        "definition": {"name": "ci"},
        "sourceVersion": f"sha{i}",
        "sourceBranch": "refs/heads/main",
        "reason": "individualCI",
        "result": result,
        "queueTime": "2026-12-01T10:00:00.1234567Z",
        "finishTime": finish,
    }


def timeline(job_result):
    return ok(
        {
            "records": [
                {
                    "type": "Job",
                    "id": "j1",
                    "name": "build",
                    "result": job_result,
                    "startTime": "2026-12-01T10:01:00Z",
                    "finishTime": "2026-12-01T10:09:00Z",
                },
                {
                    "type": "Task",
                    "id": "t1",
                    "parentId": "j1",
                    "name": "compile",
                    "startTime": "2026-12-01T10:02:00Z",
                    "finishTime": "2026-12-01T10:05:00Z",
                },
                {"type": "Stage", "id": "s", "name": "stage"},
            ]
        }
    )


def runs_web(second):
    w = Web()
    w.on(
        "GET",
        f"{PX}/build/builds",
        lambda r: (
            second(r)
            if r.url.params.get("continuationToken")
            else ok(
                {"value": [build(12, "failed"), build(11, "succeeded")]},
                headers={"x-ms-continuationtoken": "next"},
            )
        ),
    )
    w.on("GET", f"{PX}/build/builds/12/timeline", timeline("failed"))
    w.on("GET", f"{PX}/build/builds/11/timeline", timeline("succeeded"))
    w.on("GET", f"{PX}/build/builds/10/timeline", httpx.Response(404, json={}))
    return w


async def test_runs_pages_timeline_and_reruns_as_separate_runs():
    w = runs_web(
        lambda r: ok(
            {"value": [build(10, "canceled"), build(9, "succeeded", "2019-01-01T00:00:00Z")]}
        )
    )
    got = [r async for r in az(w).runs(REPO, SINCE)]
    assert [(r.id, r.status, r.commit) for r in got] == [
        ("12", "failure", "sha12"),
        ("11", "success", "sha11"),
        ("10", "cancelled", "sha10"),
    ]
    j = got[0].jobs[0]
    assert (j.name, j.status, j.steps[0].name, j.steps[0].seconds) == (
        "build",
        "failure",
        "compile",
        180.0,
    )
    assert (
        59 < (j.started - j.queued).total_seconds() < 60
    )  # the build's queue time, 7 digit fraction parsed
    assert got[0].pipeline == "ci" and got[0].branch == "main" and got[0].event == "push"
    assert got[2].jobs == ()
    first = next(r for r in w.seen if r.url.path.endswith("/builds"))
    assert (
        first.url.params["repositoryId"] == "r1" and first.url.params["statusFilter"] == "completed"
    )


async def test_runs_rate_limit_part_way():
    w = runs_web(lambda r: httpx.Response(429, headers={"retry-after": "3"}, json={}))
    seen = []
    with pytest.raises(PlatformError) as e:
        async for r in az(w).runs(REPO, SINCE):
            seen.append(r.id)
    assert e.value.code == "rate_limited" and seen == ["12", "11"]
