from datetime import UTC, datetime

import httpx
import pytest

from omnikrux.secops.platforms import PlatformError, Repo
from omnikrux.secops.platforms.gitlab import GitLab

from .fakeweb import TOKEN, Web, ok

REPO = Repo("5", "acme/app", "main", "sha", False, False, "https://gitlab.com/acme/app")
P = "/api/v4/projects/5"
SINCE = datetime(2026, 11, 1, tzinfo=UTC)


def gl(web):
    return GitLab(TOKEN, transport=web.transport)


def full_web():
    w = Web()
    w.on(
        "GET",
        P,
        ok(
            {"namespace": {"id": 9, "kind": "group"}, "only_allow_merge_if_pipeline_succeeds": True}
        ),
    )
    w.on("GET", f"{P}/approval_rules", ok([{"approvals_required": 2}, {"approvals_required": 1}]))
    w.on("GET", f"{P}/approvals", ok({"reset_approvals_on_push": True}))
    w.on(
        "GET",
        f"{P}/protected_branches",
        ok([{"name": "ma*", "allow_force_push": False, "code_owner_approval_required": True}]),
    )
    w.on(
        "GET",
        f"{P}/variables",
        ok(
            [
                {"key": "A", "protected": True},
                {"key": "B", "protected": False, "environment_scope": "*"},
                {"key": "C", "protected": False, "environment_scope": "prod"},
            ]
        ),
    )
    w.on("GET", "/api/v4/groups/9/variables", ok([{"key": "G", "protected": False}]))
    w.on(
        "GET",
        f"{P}/runners",
        ok(
            [
                {"id": 1, "description": "mine", "runner_type": "project_type"},
                {"id": 2, "description": "shared", "runner_type": "instance_type"},
            ]
        ),
    )
    w.on(
        "GET",
        f"{P}/deploy_keys",
        ok([{"title": "d", "can_push": True, "created_at": "2020-01-01T00:00:00Z"}]),
    )
    w.on(
        "GET",
        f"{P}/access_tokens",
        ok(
            [
                {"name": "ro", "scopes": ["read_api"], "created_at": "2020-01-01T00:00:00Z"},
                {"name": "rw", "scopes": ["api"], "created_at": "2020-01-01T00:00:00Z"},
                {"name": "old", "scopes": ["api"], "revoked": True},
            ]
        ),
    )
    w.on(
        "GET",
        f"{P}/members",
        ok(
            [
                {"id": 1, "username": "ann", "access_level": 30},
                {"id": 2, "username": "bob", "access_level": 40},
            ]
        ),
    )
    w.on(
        "GET",
        "/api/v4/groups/9/members/all",
        ok([{"id": 2, "username": "bob", "access_level": 40}]),
    )
    return w


async def test_settings_reads_everything():
    s = await gl(full_web()).settings(REPO)
    assert s.missing == {}
    b = s.branch
    assert (b.protected, b.required_reviews, b.code_owner_reviews, b.dismiss_stale_reviews) == (
        True,
        2,
        True,
        True,
    )
    assert (b.required_checks, b.force_push, b.deletions) == (("pipeline",), False, False)
    assert s.fork_approval is None and s.token_write_default is None
    assert {(x.name, x.level, x.reach) for x in s.secrets} == {
        ("A", "repo", "protected"),
        ("B", "repo", "all"),
        ("C", "repo", "selected"),
        ("G", "org", "all"),
    }
    assert [(r.name, r.self_hosted) for r in s.runners] == [("mine", True), ("shared", False)]
    assert {(k.title, k.kind, k.write) for k in s.keys} == {
        ("d", "deploy_key", True),
        ("ro", "access_token", False),
        ("rw", "access_token", True),
    }
    assert [(m.login, m.role, m.outside) for m in s.collaborators] == [
        ("ann", "write", True),
        ("bob", "admin", False),
    ]


async def test_unreadable_parts_are_missing_not_errors():
    w = Web()
    w.on("GET", f"{P}/protected_branches", httpx.Response(403, json={}))
    s = await gl(w).settings(REPO)
    assert set(s.missing) == {
        "branch.required_checks",
        "branch",
        "branch.required_reviews",
        "branch.dismiss_stale_reviews",
        "secrets",
        "runners",
        "keys",
        "collaborators",
    }
    assert "Maintainer role" in s.missing["secrets"]
    assert s.branch.protected is None and s.branch.required_reviews is None
    assert s.secrets is s.keys is None


async def test_unprotected_branch():
    w = full_web()
    w.on("GET", f"{P}/protected_branches", ok([{"name": "release", "allow_force_push": True}]))
    b = (await gl(w).settings(REPO)).branch
    assert (b.protected, b.force_push, b.deletions) == (False, True, True)


async def test_orgs_members_and_tokens():
    w = Web()
    w.on("GET", "/api/v4/groups", ok([{"id": 9, "full_path": "acme"}]))
    w.on(
        "GET",
        "/api/v4/groups/9/members/all",
        ok(
            [
                {"username": "ann", "access_level": 50, "two_factor_enabled": False},
                {"username": "bob", "access_level": 30},
            ]
        ),
    )
    w.on("GET", "/api/v4/groups/9/access_tokens", httpx.Response(403, json={}))
    [org] = await gl(w).orgs()
    assert org.name == "acme"
    assert [(m.login, m.role, m.mfa) for m in org.members] == [
        ("ann", "owner", False),
        ("bob", "write", None),
    ]
    assert org.keys is None and "Owner role" in org.missing["keys"]


def pipe(i, status="success", created="2026-12-01T10:00:00Z"):
    return {"id": i, "sha": f"sha{i}", "ref": "main", "status": status, "created_at": created}


def jobrow(name, status, started="2026-12-01T10:01:00Z"):
    return {
        "name": name,
        "status": status,
        "started_at": started,
        "finished_at": "2026-12-01T10:03:00Z",
        "queued_duration": 20.0,
    }


def runs_web(second_page):
    w = Web()
    link = {"Link": '<https://gitlab.com/api/v4/projects/5/pipelines?page=2>; rel="next"'}
    w.on(
        "GET",
        f"{P}/pipelines",
        lambda r: (
            second_page(r)
            if "page=2" in str(r.url)
            else ok([pipe(30), pipe(29, "running"), pipe(28, "failed")], headers=link)
        ),
    )
    w.on(
        "GET",
        f"{P}/pipelines/30",
        ok(
            {
                "source": "merge_request_event",
                "created_at": "2026-12-01T10:00:00Z",
                "finished_at": "2026-12-01T10:04:00Z",
            }
        ),
    )
    w.on("GET", f"{P}/pipelines/28", ok({"source": "push", "finished_at": None}))
    w.on("GET", f"{P}/pipelines/30/jobs", ok([jobrow("test", "failed"), jobrow("test", "success")]))
    w.on("GET", f"{P}/pipelines/28/jobs", ok([]))
    w.on("GET", f"{P}/pipelines/27/jobs", ok([]))
    w.on("GET", f"{P}/pipelines/27", ok({"source": "schedule"}))
    return w


async def test_runs_pages_and_retried_jobs():
    w = runs_web(lambda r: ok([pipe(27, "canceled"), pipe(20, "success", "2019-01-01T00:00:00Z")]))
    got = [r async for r in gl(w).runs(REPO, SINCE)]
    assert [(r.id, r.status, r.event) for r in got] == [
        ("30", "success", "pull_request"),
        ("28", "failure", "push"),
        ("27", "cancelled", "schedule"),
    ]  # running one skipped, old one dropped
    first = got[0]
    assert first.pipeline == ".gitlab-ci.yml" and first.commit == "sha30"
    assert [(j.name, j.status) for j in first.jobs] == [("test", "failure"), ("test", "success")]
    assert (first.jobs[0].started - first.jobs[0].queued).total_seconds() == 20
    assert [
        r.url.params["include_retried"] for r in w.seen if r.url.path.endswith("/pipelines/30/jobs")
    ] == ["true"]


async def test_runs_rate_limit_part_way():
    w = runs_web(lambda r: httpx.Response(429, headers={"retry-after": "3"}, json={}))
    seen = []
    with pytest.raises(PlatformError) as e:
        async for r in gl(w).runs(REPO, SINCE):
            seen.append(r.id)
    assert e.value.code == "rate_limited" and seen == ["30", "28"]


async def test_group_variables_denied_keeps_project_variables():
    w = full_web()
    w.on("GET", "/api/v4/groups/9/variables", httpx.Response(403, json={}))
    s = await gl(w).settings(REPO)
    assert {x.name for x in s.secrets} == {"A", "B", "C"} and "secrets.group" in s.missing
