from datetime import UTC, datetime

import httpx
import pytest

from omnikrux.secops.facts import BranchRules
from omnikrux.secops.platforms import PlatformError, Repo
from omnikrux.secops.platforms.github import GitHub

from .fakeweb import TOKEN, Web, ok

PRIV = Repo("7", "acme/app", "main", "abc", False, False, "https://github.com/acme/app")
W = "/repos/acme/app"
LONG_AGO = datetime(2020, 1, 1, tzinfo=UTC)


def gh(web):
    return GitHub(TOKEN, transport=web.transport)


def full_web():
    w = Web()
    w.on("GET", f"{W}/branches/main", ok({"protected": True}))
    w.on(
        "GET",
        f"{W}/rules/branches/main",
        ok(
            [
                {
                    "type": "required_status_checks",
                    "parameters": {"required_status_checks": [{"context": "rule-ci"}]},
                }
            ]
        ),
    )
    w.on(
        "GET",
        f"{W}/branches/main/protection",
        ok(
            {
                "required_pull_request_reviews": {
                    "required_approving_review_count": 2,
                    "require_code_owner_reviews": True,
                    "dismiss_stale_reviews": False,
                },
                "required_status_checks": {"contexts": ["ci"], "checks": []},
                "enforce_admins": {"enabled": False},
                "allow_force_pushes": {"enabled": False},
                "allow_deletions": {"enabled": False},
            }
        ),
    )
    w.on(
        "GET",
        f"{W}/actions/permissions/fork-pr-contributor-approval",
        ok({"approval_policy": "all_external_contributors"}),
    )
    w.on("GET", f"{W}/actions/permissions/workflow", ok({"default_workflow_permissions": "write"}))
    w.on("GET", f"{W}/actions/secrets", ok({"secrets": [{"name": "A"}]}))
    w.on("GET", f"{W}/actions/organization-secrets", ok({"secrets": [{"name": "O"}]}))
    w.on(
        "GET",
        f"{W}/environments",
        ok(
            {
                "environments": [
                    {"name": "prod", "deployment_branch_policy": {"protected_branches": True}}
                ]
            }
        ),
    )
    w.on("GET", f"{W}/environments/prod/secrets", ok({"secrets": [{"name": "E"}]}))
    w.on("GET", f"{W}/actions/runners", ok({"runners": [{"name": "mine"}]}))
    w.on(
        "GET",
        "/orgs/acme/actions/runner-groups",
        ok(
            {
                "runner_groups": [
                    {"id": 1, "visibility": "selected", "allows_public_repositories": False},
                    {"id": 2, "visibility": "selected", "allows_public_repositories": False},
                ]
            }
        ),
    )
    w.on(
        "GET", "/orgs/acme/actions/runner-groups/1/repositories", ok({"repositories": [{"id": 7}]})
    )
    w.on(
        "GET", "/orgs/acme/actions/runner-groups/2/repositories", ok({"repositories": [{"id": 8}]})
    )
    w.on("GET", "/orgs/acme/actions/runner-groups/1/runners", ok({"runners": [{"name": "grp"}]}))
    w.on("GET", "/orgs/acme/actions/runner-groups/2/runners", ok({"runners": [{"name": "other"}]}))
    w.on(
        "GET",
        f"{W}/keys",
        ok([{"title": "dk", "read_only": False, "created_at": "2020-01-01T00:00:00Z"}]),
    )
    w.on(
        "GET",
        f"{W}/collaborators",
        ok([{"login": "eve", "role_name": "maintain", "permissions": {"admin": False}}]),
    )
    return w


async def test_settings_reads_everything():
    s = await gh(full_web()).settings(PRIV)
    assert s.missing == {}
    b = s.branch
    assert (b.protected, b.required_reviews, b.code_owner_reviews, b.dismiss_stale_reviews) == (
        True,
        2,
        True,
        False,
    )
    assert b.required_checks == ("ci", "rule-ci")
    assert (b.admins_bypass, b.force_push, b.deletions) == (True, False, False)
    assert s.fork_approval == "all" and s.token_write_default is True
    assert {(x.name, x.level, x.reach) for x in s.secrets} == {
        ("A", "repo", "all"),
        ("O", "org", "all"),
        ("E", "environment", "protected"),
    }
    assert {x.name for x in s.runners} == {"mine", "grp"}
    assert s.keys[0].write is True and s.keys[0].kind == "deploy_key"
    assert [(m.login, m.role, m.outside) for m in s.collaborators] == [("eve", "write", True)]


async def test_unreadable_parts_are_missing_not_errors():
    s = await gh(Web()).settings(PRIV)  # every route answers 404
    assert set(s.missing) == {
        "branch",
        "fork_approval",
        "token_write_default",
        "secrets",
        "runners",
        "keys",
        "collaborators",
    }
    assert "Administration read" in s.missing["branch"]
    assert s.branch == BranchRules("main")
    assert s.secrets is s.runners is s.keys is s.collaborators is None


async def test_unprotected_branch_and_hidden_rules():
    w = Web()
    w.on("GET", f"{W}/branches/main", ok({"protected": False}))
    s = await gh(w).settings(PRIV)
    assert (s.branch.protected, s.branch.required_reviews, s.branch.force_push) == (False, 0, True)
    assert "branch" not in s.missing
    w.on("GET", f"{W}/branches/main", ok({"protected": True}))  # protected, rules not readable
    assert "branch" in (await gh(w).settings(PRIV)).missing


async def test_orgs_members_mfa_and_apps():
    w = Web()
    w.on("GET", "/user/orgs", ok([{"login": "acme"}]))

    def members(r):
        q = str(r.url)
        if "2fa_disabled" in q:
            return ok([{"login": "bob"}])
        return ok([{"login": "ann"}] if "role=admin" in q else [{"login": "bob"}])

    w.on("GET", "/orgs/acme/members", members)
    w.on(
        "GET",
        "/orgs/acme/installations",
        ok(
            {
                "installations": [
                    {
                        "app_slug": "bot",
                        "repository_selection": "all",
                        "permissions": {"contents": "write", "issues": "read"},
                    }
                ]
            }
        ),
    )
    [org] = await gh(w).orgs()
    assert [(m.login, m.role, m.mfa) for m in org.members] == [
        ("ann", "owner", True),
        ("bob", "read", False),
    ]
    assert (org.apps[0].all_repos, org.apps[0].write_scopes) == (True, ("contents",))
    assert org.missing == {}


async def test_orgs_without_owner_rights():
    w = Web()
    w.on("GET", "/user/orgs", ok([{"login": "acme"}]))
    w.on(
        "GET",
        "/orgs/acme/members",
        lambda r: (
            httpx.Response(422, json={"message": "owners only"}) if "2fa" in str(r.url) else ok([])
        ),
    )
    [org] = await gh(w).orgs()
    assert org.missing["mfa"] == "Organization owner" and org.missing["apps"]
    assert org.apps is None and org.members == ()


def run_row(i, attempt, created, conclusion="success"):
    return {
        "id": i,
        "path": ".github/workflows/ci.yml@refs/heads/main",
        "head_sha": f"sha{i}",
        "head_branch": "main",
        "event": "workflow_dispatch",
        "conclusion": conclusion,
        "run_attempt": attempt,
        "created_at": created,
        "run_started_at": created,
        "updated_at": created,
    }


def job(name, conclusion):
    return {
        "name": name,
        "conclusion": conclusion,
        "created_at": "2026-12-01T10:00:00Z",
        "started_at": "2026-12-01T10:00:30Z",
        "completed_at": "2026-12-01T10:02:30Z",
        "steps": [
            {
                "name": "build",
                "conclusion": "success",
                "started_at": "2026-12-01T10:00:30Z",
                "completed_at": "2026-12-01T10:01:30Z",
            },
            {"name": "skipped", "conclusion": "skipped", "started_at": None, "completed_at": None},
        ],
    }


def runs_web(second_page):
    w = Web()
    link = {"Link": '<https://api.github.com/repos/acme/app/actions/runs?page=2>; rel="next"'}
    w.on(
        "GET",
        f"{W}/actions/runs",
        lambda r: (
            second_page(r)
            if "page=2" in str(r.url)
            else ok(
                {
                    "workflow_runs": [
                        run_row(100, 2, "2026-12-02T10:00:00Z"),
                        run_row(98, 1, "2019-01-01T00:00:00Z"),
                    ]
                },
                headers=link,
            )
        ),
    )
    w.on(
        "GET",
        f"{W}/actions/runs/100/attempts/1",
        ok(run_row(100, 1, "2026-12-02T09:00:00Z", "failure")),
    )
    w.on("GET", f"{W}/actions/runs/100/attempts/1/jobs", ok({"jobs": [job("test", "failure")]}))
    w.on("GET", f"{W}/actions/runs/100/attempts/2/jobs", ok({"jobs": [job("test", "success")]}))
    w.on("GET", f"{W}/actions/runs/99/attempts/1/jobs", httpx.Response(404, json={}))
    return w


async def test_runs_reruns_paging_and_since():
    w = runs_web(lambda r: ok({"workflow_runs": [run_row(99, 1, "2026-12-01T10:00:00Z")]}))
    got = [r async for r in gh(w).runs(PRIV, LONG_AGO.replace(year=2026, month=11))]
    assert [r.id for r in got] == ["100:2", "100:1", "99:1"]  # newest first, the old row dropped
    assert [r.status for r in got] == ["success", "failure", "success"]
    assert {r.pipeline for r in got} == {".github/workflows/ci.yml"}
    assert got[0].event == "manual" and got[0].commit == "sha100"
    j = got[1].jobs[0]
    assert (j.name, j.status, [(s.name, s.seconds) for s in j.steps]) == (
        "test",
        "failure",
        [("build", 60.0)],
    )
    assert (j.started - j.queued).total_seconds() == 30
    assert got[2].jobs == ()  # jobs gone: the run still counts
    params = [dict(r.url.params) for r in w.seen if r.url.path == f"{W}/actions/runs"]
    assert params[0]["created"].startswith(">=2026-11-01") and params[0]["status"] == "completed"


async def test_runs_rate_limit_part_way_keeps_what_was_read():
    w = runs_web(lambda r: httpx.Response(429, headers={"retry-after": "5"}, json={}))
    seen = []
    with pytest.raises(PlatformError) as e:
        async for r in gh(w).runs(PRIV, LONG_AGO.replace(year=2026, month=11)):
            seen.append(r.id)
    assert e.value.code == "rate_limited" and e.value.retry_after == 5
    assert seen == ["100:2", "100:1"]
