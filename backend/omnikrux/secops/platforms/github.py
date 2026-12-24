"""GitHub (github.com, and Enterprise Server by base URL) over the REST API."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Any, Literal

import httpx

from ..facts import (
    App,
    BranchRules,
    Job,
    Key,
    Member,
    OrgSettings,
    RepoSettings,
    Run,
    Runner,
    RunStatus,
    Secret,
    Step,
)
from . import FixPr, PlatformError, Repo
from ._http import Client, decode, enc, gather_limited, guard, parse_dt, seconds, utc

_ADMIN = "Administration read on the repo"
_STATUS: dict[str, RunStatus] = {
    "success": "success",
    "failure": "failure",
    "timed_out": "failure",
    "startup_failure": "failure",
    "cancelled": "cancelled",
}
_EVENT = {"workflow_dispatch": "manual"}
_FORK = {
    "all_external_contributors": "all",
    "first_time_contributors": "first_time",
    "first_time_contributors_new_to_github": "first_time",
}
_WRITE = {"admin": "admin", "maintain": "write", "write": "write"}

_API = "https://api.github.com"


def _api_url(base_url: str | None) -> str:
    if not base_url:
        return _API
    base = base_url.rstrip("/")
    # Enterprise Server serves the API under /api/v3 of the web address.
    return (
        base
        if httpx.URL(base).host == "api.github.com" or base.endswith("/api/v3")
        else base + "/api/v3"
    )


class GitHub(Client):
    kind = "github"

    def __init__(
        self,
        token: str,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._groups: dict[str, list[tuple[dict, set[str] | None, list[str]]]] = {}
        super().__init__(
            _api_url(base_url),
            {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            transport=transport,
        )

    async def repos(self) -> list[Repo]:
        self.skipped = []
        rows = await self.pages("user/repos", params={"per_page": 100})

        async def one(row: dict) -> Repo | None:
            branch = row.get("default_branch") or ""
            try:  # shortcut: one call per repo for the head sha, upgrade to GraphQL when orgs pass ~1000 repos
                head = await self._head(f"repos/{row['full_name']}", branch)
            except PlatformError as e:
                if e.code != "forbidden":
                    raise
                self.skipped.append(row["full_name"])
                return (
                    None  # one locked repo (blocked, or SSO not authorized) must not hide the rest
                )
            return Repo(
                str(row["id"]),
                row["full_name"],
                branch,
                head,
                not row["private"],
                bool(row["archived"]),
                row["html_url"],
            )

        return [r for r in await gather_limited(one(r) for r in rows) if r]

    async def _head(self, where: str, branch: str) -> str:
        if not branch:
            return ""
        try:
            r = await self.call(
                "GET",
                f"{where}/commits/{enc(branch)}",
                headers={"Accept": "application/vnd.github.sha"},
            )
        except PlatformError as e:
            if e.code in ("not_found", "conflict"):  # an empty repo has no commit
                return ""
            raise
        return r.text.strip()

    async def tree(self, repo: Repo) -> list[str]:
        if not repo.head:
            return []
        r = await self.call(
            "GET", f"repos/{repo.full_name}/git/trees/{repo.head}", params={"recursive": "1"}
        )
        # shortcut: a truncated tree (over 100,000 entries) returns what GitHub sent, upgrade to per-folder walks if needed
        return [t["path"] for t in r.json()["tree"] if t["type"] == "blob"]

    async def read(self, repo: Repo, path: str) -> str | None:
        r = await self.call(
            "GET",
            f"repos/{repo.full_name}/contents/{enc(path).replace('%2F', '/')}",
            params={"ref": repo.head},
            headers={"Accept": "application/vnd.github.raw+json"},
            allow=(403, 404),
        )
        if r.status_code == 404 or (r.status_code == 403 and "too_large" in r.text):
            return None
        if r.status_code == 403:
            raise self._fail(r)
        return decode(r.content)

    async def can_write(self, repo: Repo) -> bool:
        if repo.archived:
            return False
        r = await self.call("GET", f"repos/{repo.full_name}")
        # shortcut: this is the user's role, a read-only fine-grained token still says yes, so open_fix can fail with forbidden
        perms = r.json().get("permissions") or {}
        return bool(perms.get("push"))

    async def open_fix(
        self, repo: Repo, branch: str, title: str, body: str, files: Mapping[str, str]
    ) -> FixPr:
        if await self._head(f"repos/{repo.full_name}", repo.default_branch) != repo.head:
            raise PlatformError("conflict", "github: the default branch moved")
        base = f"repos/{repo.full_name}/git"
        commit = (await self.call("GET", f"{base}/commits/{repo.head}")).json()
        tree = await self.call(
            "POST",
            f"{base}/trees",
            json={
                "base_tree": commit["tree"]["sha"],
                "tree": [
                    {"path": p, "mode": "100644", "type": "blob", "content": c}
                    for p, c in files.items()
                ],
            },
        )
        new = await self.call(
            "POST",
            f"{base}/commits",
            json={"message": title, "tree": tree.json()["sha"], "parents": [repo.head]},
        )
        # Creating the branch at the new commit fails (422) when the name is taken: that is "conflict".
        await self.call(
            "POST", f"{base}/refs", json={"ref": f"refs/heads/{branch}", "sha": new.json()["sha"]}
        )
        try:
            pr = await self.call(
                "POST",
                f"repos/{repo.full_name}/pulls",
                json={"title": title, "head": branch, "base": repo.default_branch, "body": body},
            )
        except PlatformError:
            await self._drop(repo, branch)
            raise
        d = pr.json()
        return FixPr(str(d["number"]), d["html_url"])

    async def _drop(self, repo: Repo, branch: str) -> None:
        try:
            await self.call(
                "DELETE", f"repos/{repo.full_name}/git/refs/heads/{enc(branch).replace('%2F', '/')}"
            )
        except PlatformError:
            pass  # best effort: an orphan branch is harmless

    async def fix_state(self, repo: Repo, number: str) -> Literal["open", "merged", "closed"]:
        d = (await self.call("GET", f"repos/{repo.full_name}/pulls/{enc(number)}")).json()
        return "merged" if d.get("merged") else d["state"]

    # ---- S2: settings, organizations and run history (a part the token cannot read goes to `missing`)

    async def _list(self, url: str, key: str | None = None, **q: Any) -> list[Any]:
        return await self.pages(url, key, params={"per_page": 100, **q})

    async def _maybe(self, url: str, key: str | None = None) -> list[Any]:
        """A list that may not exist for this kind of owner: 404 means none."""
        try:
            return await self._list(url, key)
        except PlatformError as e:
            if e.code != "not_found":
                raise
            return []

    async def settings(self, repo: Repo) -> RepoSettings:
        w = f"repos/{repo.full_name}"
        missing: dict[str, str] = {}

        def g(field: str, right: str, coro: Any) -> Any:
            return guard(missing, field, right, coro)

        branch, fork, token, secrets, runners, keys, people = await gather_limited(
            [
                g("branch", _ADMIN, self._branch(w, repo.default_branch)),
                g("fork_approval", _ADMIN, self._fork(w)),
                g("token_write_default", _ADMIN, self._token_write(w)),
                g("secrets", "Secrets and Environments read on the repo", self._secrets(w)),
                g("runners", _ADMIN, self._runners(repo, w, missing)),
                g("keys", _ADMIN, self._keys(w)),
                g("collaborators", "Write access on the repo", self._collaborators(w)),
            ]
        )
        return RepoSettings(
            repo.id,
            branch or BranchRules(repo.default_branch),
            fork,
            token,
            secrets,
            runners,
            keys,
            people,
            missing,
        )

    async def _branch(self, w: str, b: str) -> BranchRules:
        if not b:
            return BranchRules("")
        d = (await self.call("GET", f"{w}/branches/{enc(b)}")).json()
        rr = await self.call("GET", f"{w}/rules/branches/{enc(b)}", allow=(404,))
        by = {
            r["type"]: r.get("parameters") or {}
            for r in (rr.json() if rr.status_code == 200 else [])
        }
        cr = await self.call("GET", f"{w}/branches/{enc(b)}/protection", allow=(404,))
        if cr.status_code == 404 and d.get("protected") and not by:
            raise PlatformError("forbidden")  # protected, but the rules are for admins only
        c = cr.json() if cr.status_code == 200 else {}
        if not (d.get("protected") or c or by):
            return BranchRules(b, False, 0, False, False, (), None, True, True)
        pr = c.get("required_pull_request_reviews") or {}
        rp = by.get("pull_request") or {}
        checks = c.get("required_status_checks") or {}
        names = {*checks.get("contexts", ()), *(x["context"] for x in checks.get("checks", ()))}
        names |= {
            x["context"]
            for x in (by.get("required_status_checks") or {}).get("required_status_checks", ())
        }
        return BranchRules(
            b,
            True,
            max(
                pr.get("required_approving_review_count", 0),
                rp.get("required_approving_review_count", 0),
            ),
            bool(pr.get("require_code_owner_reviews") or rp.get("require_code_owner_review")),
            bool(pr.get("dismiss_stale_reviews") or rp.get("dismiss_stale_reviews_on_push")),
            tuple(sorted(names)),
            not c["enforce_admins"]["enabled"]
            if c
            else None,  # shortcut: ruleset bypass lists are not read
            not (
                (c.get("allow_force_pushes") or {}).get("enabled") is False
                or "non_fast_forward" in by
            ),
            not ((c.get("allow_deletions") or {}).get("enabled") is False or "deletion" in by),
        )

    async def _fork(self, w: str) -> Literal["all", "first_time", "none"] | None:
        d = (await self.call("GET", f"{w}/actions/permissions/fork-pr-contributor-approval")).json()
        return _FORK.get(d.get("approval_policy"))  # type: ignore[return-value]

    async def _token_write(self, w: str) -> bool:
        d = (await self.call("GET", f"{w}/actions/permissions/workflow")).json()
        return d["default_workflow_permissions"] == "write"

    async def _secrets(self, w: str) -> tuple[Secret, ...]:
        out = [
            Secret(s["name"], "repo", "all")
            for s in await self._list(f"{w}/actions/secrets", "secrets")
        ]
        out += [
            Secret(s["name"], "org", "all")
            for s in await self._maybe(f"{w}/actions/organization-secrets", "secrets")
        ]
        for env in await self._list(f"{w}/environments", "environments"):
            policy = env.get("deployment_branch_policy") or {}
            reach: Literal["all", "protected", "selected"] = (
                "protected"
                if policy.get("protected_branches")
                else "selected"
                if policy.get("custom_branch_policies")
                else "all"
            )
            for s in await self._list(f"{w}/environments/{enc(env['name'])}/secrets", "secrets"):
                out.append(Secret(s["name"], "environment", reach))
        return tuple(out)

    async def _runners(self, repo: Repo, w: str, missing: dict[str, str]) -> tuple[Runner, ...]:
        out = [
            Runner(r["name"], True, repo.public)
            for r in await self._list(f"{w}/actions/runners", "runners")
        ]
        owner = repo.full_name.split("/")[0]
        if owner not in self._groups:  # one read per organization, not per repo
            found = await guard(
                missing,
                "runners.org",
                "Administration read on the organization",
                self._org_groups(owner),
            )
            if found is None:
                return tuple(out)
            self._groups[owner] = found
        for grp, ids, names in self._groups[owner]:
            if (ids is not None and repo.id not in ids) or (
                grp["visibility"] == "private" and repo.public
            ):
                continue
            public = bool(grp.get("allows_public_repositories"))
            if repo.public and not public:
                continue
            out += [Runner(n, True, public) for n in names]
        return tuple(out)

    async def _org_groups(self, owner: str) -> list[tuple[dict, set[str] | None, list[str]]]:
        found = []
        for grp in await self._maybe(f"orgs/{owner}/actions/runner-groups", "runner_groups"):
            u = f"orgs/{owner}/actions/runner-groups/{grp['id']}"
            ids = (
                {str(x["id"]) for x in await self._list(f"{u}/repositories", "repositories")}
                if grp["visibility"] == "selected"
                else None
            )
            found.append(
                (grp, ids, [r["name"] for r in await self._list(f"{u}/runners", "runners")])
            )
        return found

    async def _keys(self, w: str) -> tuple[Key, ...]:
        return tuple(
            Key(k["title"], "deploy_key", not k["read_only"], parse_dt(k.get("created_at")))
            for k in await self._list(f"{w}/keys")
        )

    async def _collaborators(self, w: str) -> tuple[Member, ...]:
        r = await self.call(
            "GET",
            f"{w}/collaborators",
            params={"affiliation": "outside", "per_page": 100},
            allow=(422,),
        )
        # 422: a user-owned repo has no outside collaborators. shortcut: first 100 only, upgrade with a page loop
        rows = r.json() if r.status_code == 200 else []
        return tuple(
            Member(
                r["login"],
                _WRITE.get(
                    r.get("role_name") or ("admin" if r["permissions"]["admin"] else "read"), "read"
                ),
                True,
            )  # type: ignore[arg-type]
            for r in rows
        )

    async def orgs(self) -> list[OrgSettings]:
        names = [o["login"] for o in await self._list("user/orgs")]
        return list(await gather_limited(self._org(n) for n in names))

    async def _org(self, name: str) -> OrgSettings:
        missing: dict[str, str] = {}
        base = f"orgs/{name}"
        members = await guard(
            missing, "members", "Members read on the organization", self._members(base, missing)
        )
        apps = await guard(missing, "apps", "Organization administration read", self._apps(base))
        # shortcut: GitHub lists no access tokens for an organization, so keys stay unread
        return OrgSettings(name, members, apps, None, missing)

    async def _members(self, base: str, missing: dict[str, str]) -> tuple[Member, ...]:
        owners = {m["login"] for m in await self._list(f"{base}/members", role="admin")}
        rest = {m["login"] for m in await self._list(f"{base}/members", role="member")}
        no_mfa = await guard(missing, "mfa", "Organization owner", self._no_mfa(f"{base}/members"))
        return tuple(
            Member(
                n,
                "owner" if n in owners else "read",
                False,
                None if no_mfa is None else n not in no_mfa,
            )
            for n in sorted(owners | rest)
        )

    async def _no_mfa(self, url: str) -> set[str]:
        try:
            return {m["login"] for m in await self._list(url, None, filter="2fa_disabled")}
        except PlatformError as e:
            if "422" in str(e):  # a member who is not an owner may not use this filter
                raise PlatformError("forbidden") from None
            raise

    async def _apps(self, base: str) -> tuple[App, ...]:
        return tuple(
            App(
                a["app_slug"],
                a.get("repository_selection") == "all",
                tuple(
                    sorted(
                        k
                        for k, v in (a.get("permissions") or {}).items()
                        if v in ("write", "admin")
                    )
                ),
            )
            for a in await self._list(f"{base}/installations", "installations")
        )

    async def runs(self, repo: Repo, since: datetime) -> AsyncIterator[Run]:
        w = f"repos/{repo.full_name}"
        since = utc(since)
        stamp = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        # shortcut: GitHub stops a filtered list at 1,000 runs without a next link; upgrade with created windows
        params = {"per_page": 100, "status": "completed", "created": f">={stamp}"}
        async for page in self.each_page(f"{w}/actions/runs", "workflow_runs", params=params):
            fresh = [r for r in page if (parse_dt(r["created_at"]) or since) > since]
            for attempts in await gather_limited(self._attempts(w, r) for r in fresh):
                for run in attempts:
                    yield run

    async def _attempts(self, w: str, r: dict) -> list[Run]:
        n = r.get("run_attempt") or 1

        async def one(k: int) -> Run:
            meta = (
                r
                if k == n
                else (await self.call("GET", f"{w}/actions/runs/{r['id']}/attempts/{k}")).json()
            )
            try:
                rows = await self._list(f"{w}/actions/runs/{r['id']}/attempts/{k}/jobs", "jobs")
            except PlatformError as e:
                if e.code not in ("forbidden", "not_found"):
                    raise
                rows = []
            return _run(meta, k, tuple(_job(j) for j in rows))

        return list(await gather_limited(one(k) for k in range(n, 0, -1)))


def _job(j: dict) -> Job:
    steps = []
    for s in j.get("steps") or ():
        took = seconds(parse_dt(s.get("started_at")), parse_dt(s.get("completed_at")))
        if took is not None and s.get("conclusion") != "skipped":
            steps.append(Step(s["name"], took))
    return Job(
        j["name"],
        _STATUS.get(j.get("conclusion") or "", "skipped"),
        parse_dt(j.get("created_at")),
        parse_dt(j.get("started_at")),
        parse_dt(j.get("completed_at")),
        tuple(steps),
    )


def _run(meta: dict, attempt: int, jobs: tuple[Job, ...]) -> Run:
    event = meta.get("event") or ""
    return Run(
        f"{meta['id']}:{attempt}",
        (meta.get("path") or meta.get("name") or "").split("@")[0],
        meta["head_sha"],
        meta.get("head_branch") or "",
        _EVENT.get(event, event),
        _STATUS.get(meta.get("conclusion") or "", "skipped"),
        parse_dt(meta.get("run_started_at")) or parse_dt(meta["created_at"]),  # type: ignore[arg-type]
        parse_dt(meta.get("updated_at")),
        jobs,
    )
