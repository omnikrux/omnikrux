"""GitLab (gitlab.com, and self-managed by base URL) over REST v4."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime, timedelta
from fnmatch import fnmatch
from typing import Any, Literal

import httpx

from ..facts import (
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
)
from . import FixPr, PlatformError, Repo
from ._http import Client, decode, enc, gather_limited, guard, parse_dt, utc

_DEVELOPER = 30
_MAINTAINER = "Maintainer role on the project"
_STATUS: dict[str, RunStatus] = {
    "success": "success",
    "failed": "failure",
    "canceled": "cancelled",
    "skipped": "skipped",
}
_EVENT = {"merge_request_event": "pull_request", "web": "manual"}
_WRITE_SCOPES = ("api", "write_repository")


class GitLab(Client):
    kind = "gitlab"

    def __init__(
        self,
        token: str,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        root = (base_url or "https://gitlab.com").rstrip("/")
        super().__init__(
            root if root.endswith("/api/v4") else root + "/api/v4",
            {"PRIVATE-TOKEN": token},
            transport=transport,
        )

    async def repos(self) -> list[Repo]:
        self.skipped = []
        rows = await self.pages(
            "projects",
            params={"membership": "true", "per_page": 100, "order_by": "id", "sort": "asc"},
        )

        async def one(row: dict) -> Repo | None:
            branch = row.get("default_branch") or ""
            try:  # shortcut: one call per project for the head sha, upgrade when a token sees thousands of projects
                head = await self._head(f"projects/{row['id']}", branch)
            except PlatformError as e:
                if e.code != "forbidden":
                    raise
                self.skipped.append(row["path_with_namespace"])
                return None  # one locked project must not hide the rest
            return Repo(
                str(row["id"]),
                row["path_with_namespace"],
                branch,
                head,
                row.get("visibility") == "public",
                bool(row.get("archived")),
                row["web_url"],
            )

        return [r for r in await gather_limited(one(r) for r in rows) if r]

    async def _head(self, where: str, branch: str) -> str:
        if not branch:
            return ""
        try:
            r = await self.call("GET", f"{where}/repository/branches/{enc(branch)}")
        except PlatformError as e:
            if e.code == "not_found":  # an empty project has no branch
                return ""
            raise
        return r.json()["commit"]["id"]

    async def tree(self, repo: Repo) -> list[str]:
        if not repo.head:
            return []
        rows = await self.pages(
            f"projects/{repo.id}/repository/tree",
            params={"recursive": "true", "per_page": 100, "ref": repo.head},
        )
        return [t["path"] for t in rows if t["type"] == "blob"]

    async def read(self, repo: Repo, path: str) -> str | None:
        r = await self.call(
            "GET",
            f"projects/{repo.id}/repository/files/{enc(path)}/raw",
            params={"ref": repo.head},
            allow=(404,),
        )
        return None if r.status_code == 404 else decode(r.content)

    async def can_write(self, repo: Repo) -> bool:
        if repo.archived:
            return False
        perms = (await self.call("GET", f"projects/{repo.id}")).json().get("permissions") or {}
        levels = [
            (perms.get(k) or {}).get("access_level") or 0
            for k in ("project_access", "group_access")
        ]
        return max(levels) >= _DEVELOPER

    async def open_fix(
        self, repo: Repo, branch: str, title: str, body: str, files: Mapping[str, str]
    ) -> FixPr:
        if await self._head(f"projects/{repo.id}", repo.default_branch) != repo.head:
            raise PlatformError("conflict", "gitlab: the default branch moved")
        actions = []
        for path, content in files.items():
            r = await self.call(
                "GET",
                f"projects/{repo.id}/repository/files/{enc(path)}",
                params={"ref": repo.head},
                allow=(404,),
            )
            actions.append(
                {
                    "action": "create" if r.status_code == 404 else "update",
                    "file_path": path,
                    "content": content,
                }
            )
        # A taken branch name answers 400 "already exists": that is "conflict".
        await self.call(
            "POST",
            f"projects/{repo.id}/repository/commits",
            json={
                "branch": branch,
                "start_sha": repo.head,
                "commit_message": title,
                "actions": actions,
            },
        )
        try:
            mr = await self.call(
                "POST",
                f"projects/{repo.id}/merge_requests",
                json={
                    "source_branch": branch,
                    "target_branch": repo.default_branch,
                    "title": title,
                    "description": body,
                    "remove_source_branch": True,
                },
            )
        except PlatformError:
            await self._drop(repo, branch)
            raise
        d = mr.json()
        return FixPr(str(d["iid"]), d["web_url"])

    async def _drop(self, repo: Repo, branch: str) -> None:
        try:
            await self.call("DELETE", f"projects/{repo.id}/repository/branches/{enc(branch)}")
        except PlatformError:
            pass  # best effort: an orphan branch is harmless

    async def fix_state(self, repo: Repo, number: str) -> Literal["open", "merged", "closed"]:
        state = (await self.call("GET", f"projects/{repo.id}/merge_requests/{enc(number)}")).json()[
            "state"
        ]
        return {"merged": "merged", "closed": "closed"}.get(state, "open")

    # ---- S2: settings, groups and run history (a part the token cannot read goes to `missing`)

    async def _list(self, url: str, **q: Any) -> list[Any]:
        return await self.pages(url, params={"per_page": 100, **q})

    async def settings(self, repo: Repo) -> RepoSettings:
        w = f"projects/{repo.id}"
        missing: dict[str, str] = {}
        proj = await guard(
            missing, "branch.required_checks", "Reporter role on the project", self.call("GET", w)
        )
        proj = proj.json() if proj else {}
        ns = proj.get("namespace") or {}
        branch, secrets, runners, keys, people = await gather_limited(
            [
                self._branch(w, repo, proj, missing),
                guard(missing, "secrets", _MAINTAINER, self._secrets(w, ns, missing)),
                guard(missing, "runners", _MAINTAINER, self._runners(w, repo)),
                guard(missing, "keys", _MAINTAINER, self._keys(w)),
                guard(missing, "collaborators", _MAINTAINER, self._people(w, ns)),
            ]
        )
        # shortcut: GitLab has no per-project fork approval or default job token right to read, both stay None
        return RepoSettings(repo.id, branch, None, None, secrets, runners, keys, people, missing)

    async def _branch(self, w: str, repo: Repo, proj: dict, missing: dict[str, str]) -> BranchRules:
        b = repo.default_branch
        if not b:
            return BranchRules("")
        right = f"{_MAINTAINER} (approval rules need GitLab Premium)"
        rules = await guard(
            missing, "branch.required_reviews", right, self._list(f"{w}/approval_rules")
        )
        stale = await guard(
            missing, "branch.dismiss_stale_reviews", right, self.call("GET", f"{w}/approvals")
        )
        got = await guard(
            missing,
            "branch",
            _MAINTAINER,
            self._list(f"{w}/protected_branches"),
        )
        # a rule may be a wildcard such as "ma*", so match by name
        hit = [x for x in got or () if fnmatch(b, x["name"])]
        protected = None if got is None else bool(hit)
        checks = proj.get("only_allow_merge_if_pipeline_succeeds")
        return BranchRules(
            b,
            protected,
            None if rules is None else max((r["approvals_required"] for r in rules), default=0),
            None if protected is None else any(x.get("code_owner_approval_required") for x in hit),
            None if stale is None else bool(stale.json()["reset_approvals_on_push"]),
            None if checks is None else (("pipeline",) if checks else ()),
            None,
            None
            if protected is None
            else (any(x["allow_force_push"] for x in hit) if protected else True),
            None if protected is None else not protected,
        )

    async def _secrets(self, w: str, ns: dict, missing: dict[str, str]) -> tuple[Secret, ...]:
        def reach(v: dict) -> Literal["all", "protected", "selected"]:
            if v.get("protected"):
                return "protected"
            return "all" if v.get("environment_scope", "*") == "*" else "selected"

        out = [Secret(v["key"], "repo", reach(v)) for v in await self._list(f"{w}/variables")]
        if (
            ns.get("kind") == "group"
        ):  # shortcut: the project's own group only, not its parent groups
            group = await guard(
                missing,
                "secrets.group",
                "Maintainer role on the group",
                self._list(f"groups/{ns['id']}/variables"),
            )
            out += [Secret(v["key"], "org", reach(v)) for v in group or ()]
        return tuple(out)

    async def _runners(self, w: str, repo: Repo) -> tuple[Runner, ...]:
        # shortcut: self-managed shared (instance) runners count as GitLab-hosted, upgrade with an admin read
        return tuple(
            Runner(
                r.get("description") or r.get("name") or str(r["id"]),
                r.get("runner_type") != "instance_type",
                repo.public,
            )
            for r in await self._list(f"{w}/runners")
        )

    async def _keys(self, w: str) -> tuple[Key, ...]:
        keys = [
            Key(k["title"], "deploy_key", bool(k.get("can_push")), parse_dt(k.get("created_at")))
            for k in await self._list(f"{w}/deploy_keys")
        ]
        return tuple(keys + await self._tokens(f"{w}/access_tokens"))

    async def _tokens(self, url: str) -> list[Key]:
        return [
            Key(
                t["name"],
                "access_token",
                any(x in _WRITE_SCOPES for x in t.get("scopes") or ()),
                parse_dt(t.get("created_at")),
            )
            for t in await self._list(url)
            if t.get("active", True) and not t.get("revoked")
        ]

    @staticmethod
    def _role(level: int) -> Literal["owner", "admin", "write", "read"]:
        return (
            "owner"
            if level >= 50
            else "admin"
            if level >= 40
            else "write"
            if level >= 30
            else "read"
        )

    async def _people(self, w: str, ns: dict) -> tuple[Member, ...]:
        inherited = (
            {m["id"] for m in await self._list(f"groups/{ns['id']}/members/all")}
            if ns.get("kind") == "group"
            else set()
        )
        return tuple(
            # outside: a direct member who is not in the group (the owner of a personal project is not)
            Member(
                m["username"],
                self._role(m["access_level"]),
                m["id"] not in inherited and m["access_level"] < 50,
            )
            for m in await self._list(f"{w}/members")
        )

    async def orgs(self) -> list[OrgSettings]:
        groups = await self._list("groups", top_level_only="true", min_access_level=10)
        return list(await gather_limited(self._org(g) for g in groups))

    async def _org(self, g: dict) -> OrgSettings:
        missing: dict[str, str] = {}
        u = f"groups/{g['id']}"
        members, keys = await gather_limited(
            [
                guard(missing, "members", "Member of the group", self._group_members(u)),
                guard(
                    missing, "keys", "Owner role on the group", self._tokens(f"{u}/access_tokens")
                ),
            ]
        )
        # shortcut: GitLab shows sign-in (2FA) status only to some roles, so mfa is None when it is not sent;
        # no installed-app list exists for a group, so apps stay None
        return OrgSettings(
            g["full_path"], members, None, None if keys is None else tuple(keys), missing
        )

    async def _group_members(self, u: str) -> tuple[Member, ...]:
        return tuple(
            Member(m["username"], self._role(m["access_level"]), False, m.get("two_factor_enabled"))
            for m in await self._list(f"{u}/members/all")
        )

    async def runs(self, repo: Repo, since: datetime) -> AsyncIterator[Run]:
        w = f"projects/{repo.id}"
        since = utc(since)
        params = {
            "per_page": 100,
            "order_by": "id",
            "sort": "desc",
            "created_after": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        async for page in self.each_page(f"{w}/pipelines", params=params):
            done = [
                p
                for p in page
                if p["status"] in _STATUS and (parse_dt(p["created_at"]) or since) > since
            ]
            for run in await gather_limited(self._run(w, p) for p in done):
                yield run

    async def _run(self, w: str, p: dict) -> Run:
        d = (await self.call("GET", f"{w}/pipelines/{p['id']}")).json()
        jobs = await self._list(f"{w}/pipelines/{p['id']}/jobs", include_retried="true")
        source = d.get("source") or p.get("source") or ""
        return Run(
            str(p["id"]),
            ".gitlab-ci.yml",
            p["sha"],
            p["ref"],
            _EVENT.get(source, source),
            _STATUS[p["status"]],
            parse_dt(d.get("created_at") or p["created_at"]),  # type: ignore[arg-type]
            parse_dt(d.get("finished_at")),
            tuple(_job(j) for j in jobs),
        )


def _job(j: dict) -> Job:
    started = parse_dt(j.get("started_at"))
    wait = j.get("queued_duration")
    queued = (
        started - timedelta(seconds=wait)
        if started and wait is not None
        else parse_dt(j.get("created_at"))
    )
    # shortcut: GitLab sends no steps, so slowest steps come from jobs only
    return Job(
        j["name"],
        _STATUS.get(j["status"], "skipped"),
        queued,
        started,
        parse_dt(j.get("finished_at")),
    )
