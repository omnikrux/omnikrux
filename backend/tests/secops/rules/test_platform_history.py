from dataclasses import replace
from datetime import UTC, datetime, timedelta

from omnikrux.secops.facts import (
    App,
    BranchRules,
    Job,
    Key,
    Member,
    OrgSettings,
    RepoSettings,
    Run,
    Runner,
    Secret,
    Step,
)
from omnikrux.secops.rules import (
    CHECKS,
    RepoFacts,
    check_history,
    check_org,
    check_repo_settings,
    stats,
    wanted,
)

NOW = datetime(2026, 12, 15, tzinfo=UTC)
FACTS = RepoFacts(True, "main", frozenset())
WF = ".github/workflows/ci.yml"
FILES = {WF: "name: ci\n", ".github/CODEOWNERS": "/.github/workflows/ @acme/platform\n"}
GOOD_BRANCH = BranchRules(
    "main",
    protected=True,
    required_reviews=1,
    required_checks=("test",),
    force_push=False,
    admins_bypass=False,
)
GOOD = RepoSettings(
    "1",
    GOOD_BRANCH,
    fork_approval="all",
    token_write_default=False,
    secrets=(Secret("A", "repo", "protected"),),
    runners=(Runner("r", True, False),),
    keys=(Key("k", "deploy_key", True, NOW - timedelta(days=10)),),
    collaborators=(Member("x", "write"),),
)
OLD = NOW - timedelta(days=400)


def ids(s, files=FILES, facts=FACTS):
    return {h.check for h in check_repo_settings(s, facts, files)}


def branch(**kw):
    return replace(GOOD, branch=replace(GOOD_BRANCH, **kw))


def test_good_settings_and_unread_fields_are_quiet():
    assert ids(GOOD) == set()
    assert ids(RepoSettings("1", BranchRules("main"), missing={"fork_approval": "Admin"})) == set()


def test_bad_repo_settings():
    cases = {
        "plat.default-unprotected": branch(protected=False),
        "plat.no-required-reviews": branch(required_reviews=0),
        "plat.no-required-checks": branch(required_checks=()),
        "plat.force-push": branch(force_push=True),
        "plat.admins-bypass": branch(admins_bypass=True),
        "plat.fork-pr-no-approval": replace(GOOD, fork_approval="none"),
        "plat.token-write-default": replace(GOOD, token_write_default=True),
        "plat.secret-any-branch": replace(GOOD, secrets=(Secret("S", "org", "all"),)),
        "plat.runner-public-repos": replace(GOOD, runners=(Runner("r", True, True),)),
        "plat.old-write-key": replace(GOOD, keys=(Key("k", "access_token", True, OLD),)),
        "plat.outside-writer": replace(GOOD, collaborators=(Member("o", "admin", outside=True),)),
    }
    for cid, s in cases.items():
        found = check_repo_settings(s, FACTS, FILES)
        assert [h.check for h in found] == [cid], cid
        h = found[0]
        assert h.severity == CHECKS[cid].severity or cid == "plat.default-unprotected"
        assert "***" not in h.evidence
        assert h.place and h.steps and not h.edits and h.path == "" and h.line is None


def test_unprotected_is_critical_only_when_public():
    s = branch(protected=False)
    assert check_repo_settings(s, FACTS, FILES)[0].severity == "critical"
    private = replace(FACTS, public=False)
    assert check_repo_settings(s, private, FILES)[0].severity == "high"
    # an unprotected branch does not also report its missing reviews
    assert ids(branch(protected=False, required_reviews=0)) == {"plat.default-unprotected"}


def test_old_key_without_write_or_date_is_quiet():
    keys = (Key("a", "deploy_key", False, OLD), Key("b", "deploy_key", True, None))
    assert ids(replace(GOOD, keys=keys)) == set()


def test_runner_open_to_public_repos_matters_only_on_a_public_repo():
    s = replace(GOOD, runners=(Runner("r", True, True),))
    assert ids(s, facts=replace(FACTS, public=False)) == set()


def test_codeowners():
    s = "plat.pipeline-no-codeowners"
    assert s in ids(GOOD, {WF: "x"})
    assert s in ids(GOOD, {WF: "x", "CODEOWNERS": "docs/ @a\n"})
    assert s in ids(GOOD, {WF: "x", "CODEOWNERS": "/.github/workflows/\n"})  # no owner named
    for pat in ("* @a", ".github/ @a", "/.github/workflows/ci.yml @a", "*.yml @a", "/.github @a"):
        assert s not in ids(GOOD, {WF: "x", "CODEOWNERS": pat + "\n"}), pat
    assert s not in ids(GOOD, {"Dockerfile": "FROM x"})  # no pipeline file read
    # CODEOWNERS exists but was not read: no guess
    assert s not in ids(GOOD, {WF: "x"}, replace(FACTS, paths=frozenset({"CODEOWNERS"})))


def test_codeowners_is_wanted():
    for p in ("CODEOWNERS", ".github/CODEOWNERS", "docs/CODEOWNERS", ".gitlab/CODEOWNERS"):
        assert wanted(p)
    assert not wanted("src/CODEOWNERS")


def test_org():
    good = OrgSettings(
        "acme",
        members=(Member("a", "owner", mfa=True), Member("b", "read", mfa=None)),
        apps=(App("app", False, ("contents",)), App("ro", True, ())),
        keys=(Key("k", "access_token", True, NOW),),
    )
    assert check_org(good, NOW) == []
    assert check_org(OrgSettings("acme", missing={"members": "Owner"}), NOW) == []
    many = tuple(Member(f"o{i}", "owner", mfa=True) for i in range(6))
    bad = {
        "id.owner-no-mfa": replace(good, members=(Member("a", "admin", mfa=False),)),
        "id.member-no-mfa": replace(good, members=(Member("a", "write", mfa=False),)),
        "id.too-many-owners": replace(good, members=many),
        "id.broad-app": replace(good, apps=(App("big", True, ("admin",)),)),
        "id.old-write-key": replace(good, keys=(Key("k", "deploy_key", True, OLD),)),
    }
    for cid, org in bad.items():
        found = check_org(org, NOW)
        assert [h.check for h in found] == [cid], cid
        assert found[0].place == "Organization acme" and found[0].steps
    assert check_org(replace(good, members=many[:5]), NOW) == []


def t(m):
    return datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=m)


def job(name, status="success", q=0, s=1, f=11, steps=()):
    return Job(name, status, t(q), t(s), t(f), tuple(Step(*x) for x in steps))


def run(i, commit, jobs, status="success", pipe=WF, at=0, end=12):
    return Run(i, pipe, commit, "main", "push", status, t(at), t(at + end), tuple(jobs))


def test_stats_on_hand_made_runs():
    runs = [
        # commit c1: test fails, rerun passes (GitHub: two attempts of one run id)
        run(
            "1:1",
            "c1",
            [job("test", "failure", 0, 2, 12, [("npm ci", 60), ("pytest", 300)])],
            "failure",
        ),
        run(
            "1:2",
            "c1",
            [job("test", "success", 20, 21, 31, [("npm ci", 100), ("pytest", 200)])],
            at=20,
        ),
        run(
            "2:1",
            "c2",
            [job("test", "success", 40, 41, 51, [("npm ci", 80), ("pytest", 250)])],
            at=40,
        ),
        run("3:1", "c3", [job("test", "success", 60, 60, 61)], "cancelled", at=60),
        run("4:1", "c4", [], "skipped", pipe="other.yml"),
    ]
    a, o = stats(runs)
    assert (a.pipeline, a.runs) == (WF, 4)
    assert a.success_rate == 2 / 3  # the cancelled run is not counted
    assert a.flaky_rate == 1 / 3 and a.flaky_jobs == (("test", 1),)
    assert a.queue_p50_seconds == 60.0  # queues of 120s, 60s, 60s, 0s: nearest rank p50 is 60s
    assert a.minutes == 10 + 10 + 10 + 1
    assert a.p50_seconds == 12 * 60 and a.p95_seconds == 12 * 60
    assert a.slowest_steps[0] == ("test", "pytest", 250.0)
    assert a.slowest_steps[1] == ("test", "npm ci", 80.0)
    assert o.success_rate is None and o.minutes == 12 and o.queue_p50_seconds is None


def test_pass_then_fail_is_not_flaky():
    runs = [
        run("1", "c", [job("t", "success")]),
        run("2", "c", [job("t", "failure")], "failure", at=30),
    ]
    assert stats(runs)[0].flaky_rate == 0 and stats(runs)[0].flaky_jobs == ()


def test_flaky_across_repeated_jobs_in_one_run():
    runs = [run("1", "c", [job("t", "failure", s=1), job("t", "success", s=20)])]
    assert stats(runs)[0].flaky_jobs == (("t", 1),)


def many(n, commit_prefix="c", **kw):
    return [
        run(f"{i}", f"{commit_prefix}{i}", kw.get("jobs", [job("t")]), at=i * 20) for i in range(n)
    ]


def test_history_checks():
    flaky = []
    for i in range(10):
        c = f"c{i}"
        if i < 2:
            flaky += [
                run(f"{i}:1", c, [job("t", "failure")], "failure", at=i * 40),
                run(f"{i}:2", c, [job("t", "success")], at=i * 40 + 20),
            ]
        else:
            flaky.append(run(f"{i}:1", c, [job("t")], at=i * 40))
    s = stats(flaky)
    assert [h.check for h in check_history(s, flaky, {})] == ["runs.flaky"]  # file not read
    h = check_history(s, flaky, {WF: "timeout-minutes: 5\ncache: npm"})[0]
    assert h.path == WF and h.line is None and h.place == f"Pipeline {WF}" and "20%" in h.evidence

    steps = [("npm ci", 600), ("test", 60)]
    slow = [job("t", f=45, steps=steps)]
    runs = many(10, jobs=slow)
    s = stats(runs)
    got = {h.check: h for h in check_history(s, runs, {WF: "steps: []"})}
    assert set(got) == {"runs.no-cache", "runs.no-timeout"}
    assert "50 of them" in got["runs.no-cache"].evidence
    assert check_history(s, runs, {WF: "timeout-minutes: 40\nuses: actions/cache@v4"}) == []


def test_history_good_and_too_few_runs():
    runs = many(10)
    assert check_history(stats(runs), runs, {WF: "x"}) == []
    short = many(3, jobs=[job("t", f=45, steps=[("npm ci", 600)])])
    assert check_history(stats(short), short, {WF: "x"}) == []
