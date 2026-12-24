"""Azure DevOps (cloud organization, or Server by base URL) over REST 7.1.

The base URL is the organization address, for example https://dev.azure.com/acme.
"""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Literal

import httpx

from ..facts import (
    BranchRules,
    Job,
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
from ._http import MAX_PAGES, Client, decode, enc, gather_limited, guard, parse_dt, seconds, utc

_ZERO = "0" * 40
_GIT_NS = "2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87"
_NEEDED = 4 | 16 | 16384  # Contribute, CreateBranch, PullRequestContribute
_MIN_REVIEWERS = "fa4e907d-c16b-4a4c-9dfa-4906e5d171dd"
_REQUIRED_REVIEWERS = "fd2167ab-b0be-447a-8ec8-39368250530e"
_BUILD_CHECK = "0609b952-1397-4640-95ec-e00a01b2c241"
_STATUS_CHECK = "cbdc66da-9728-4af8-aada-9a5a32e4a226"
_GRAPH = {"api-version": "7.1-preview.1"}
_STATUS: dict[str, RunStatus] = {
    "succeeded": "success",
    "succeededWithIssues": "success",
    "partiallySucceeded": "success",
    "failed": "failure",
    "canceled": "cancelled",
}
_EVENT = {
    "individualCI": "push",
    "batchedCI": "push",
    "pullRequest": "pull_request",
    "schedule": "schedule",
    "manual": "manual",
}


class AzureDevOps(Client):
    kind = "azure"

    def __init__(
        self,
        token: str,
        base_url: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not base_url:
            raise ValueError(
                "Azure DevOps needs the organization address, like https://dev.azure.com/acme"
            )
        auth = base64.b64encode(f":{token}".encode()).decode()
        super().__init__(
            base_url, {"Authorization": f"Basic {auth}"}, {"api-version": "7.1"}, transport
        )
        self._org = httpx.URL(base_url).path.strip("/").split("/")[-1] or httpx.URL(base_url).host

    def _fail(self, r: httpx.Response) -> PlatformError:
        # A bad token is answered with a sign-in page (203 or a redirect), not a 401.
        if r.status_code == 203 or 300 <= r.status_code < 400:
            return PlatformError("auth", "azure: auth")
        return super()._fail(r)

    def _base(self, repo: Repo) -> str:
        """Repo address under the organization; full_name is org/project/name."""
        return f"{enc(repo.full_name.split('/')[1])}/_apis/git/repositories/{repo.id}"

    async def repos(self) -> list[Repo]:
        self.skipped = []
        projects: list[str] = []
        token = ""
        for _ in range(MAX_PAGES):  # projects page with a continuation token in the answer headers
            r = await self.call(
                "GET",
                "_apis/projects",
                params={"$top": 100, **({"continuationToken": token} if token else {})},
            )
            projects += [p["name"] for p in r.json()["value"]]
            token = r.headers.get("x-ms-continuationtoken", "")
            if not token:
                break

        async def one(row: dict) -> Repo | None:
            ref = row.get("defaultBranch") or ""  # "refs/heads/main"; missing on an empty repo
            head = ""
            if ref and not row.get(
                "isDisabled"
            ):  # a disabled repo refuses calls; S1a skips it anyway
                try:  # shortcut: one call per repo for the head sha, upgrade when an organization passes ~1000 repos
                    head = await self._head(
                        f"{enc(row['project']['name'])}/_apis/git/repositories/{row['id']}", ref
                    )
                except PlatformError as e:
                    if e.code != "forbidden":
                        raise
                    self.skipped.append(f"{self._org}/{row['project']['name']}/{row['name']}")
                    return None  # one locked repo must not hide the rest
            name = f"{self._org}/{row['project']['name']}/{row['name']}"
            return Repo(
                row["id"],
                name,
                ref.removeprefix("refs/heads/"),
                head,
                row["project"].get("visibility") == "public",
                bool(row.get("isDisabled")),
                row["webUrl"],
            )

        lists = await gather_limited(
            self.call("GET", f"{enc(p)}/_apis/git/repositories") for p in projects
        )
        rows = (row for r in lists for row in r.json()["value"])
        return [r for r in await gather_limited(one(row) for row in rows) if r]

    async def _head(self, base: str, ref: str) -> str:
        refs = await self.call("GET", f"{base}/refs", params={"filter": ref.removeprefix("refs/")})
        return next((x["objectId"] for x in refs.json()["value"] if x["name"] == ref), "")

    def _item(self, repo: Repo, path: str, key: str = "path", **extra: str) -> dict[str, str]:
        return {
            key: "/" + path,
            "versionDescriptor.version": repo.head,
            "versionDescriptor.versionType": "commit",
            **extra,
        }

    async def tree(self, repo: Repo) -> list[str]:
        if not repo.head:
            return []
        base = self._base(repo)
        r = await self.call(
            "GET", f"{base}/items", params=self._item(repo, "", "scopePath", recursionLevel="Full")
        )
        return [i["path"].lstrip("/") for i in r.json()["value"] if not i.get("isFolder")]

    async def read(self, repo: Repo, path: str) -> str | None:
        base = self._base(repo)
        r = await self.call(
            "GET",
            f"{base}/items",
            params=self._item(repo, path, **{"$format": "text"}),
            allow=(404,),
        )
        return None if r.status_code == 404 else decode(r.content)

    async def can_write(self, repo: Repo) -> bool:
        if repo.archived:
            return False
        base = self._base(repo)
        pid = (await self.call("GET", base)).json()["project"]["id"]
        r = await self.call(
            "GET",
            f"_apis/permissions/{_GIT_NS}/{_NEEDED}",
            params={"tokens": f"repoV2/{pid}/{repo.id}"},
        )
        return r.json().get("value") == [True]

    async def open_fix(
        self, repo: Repo, branch: str, title: str, body: str, files: Mapping[str, str]
    ) -> FixPr:
        base = self._base(repo)
        ref = f"refs/heads/{branch}"
        if await self._head(base, f"refs/heads/{repo.default_branch}") != repo.head:
            raise PlatformError("conflict", "azure: the default branch moved")
        made = (
            await self.call(
                "POST",
                f"{base}/refs",
                json=[{"name": ref, "oldObjectId": _ZERO, "newObjectId": repo.head}],
            )
        ).json()["value"]
        if not made or not made[0].get("success"):
            raise PlatformError("conflict", "azure: conflict")
        changes = []
        for path, content in files.items():
            r = await self.call("GET", f"{base}/items", params=self._item(repo, path), allow=(404,))
            changes.append(
                {
                    "changeType": "add" if r.status_code == 404 else "edit",
                    "item": {"path": "/" + path},
                    "newContent": {"content": content, "contentType": "rawtext"},
                }
            )
        try:
            await self.call(
                "POST",
                f"{base}/pushes",
                json={
                    "refUpdates": [{"name": ref, "oldObjectId": repo.head}],
                    "commits": [{"comment": title, "changes": changes}],
                },
            )
            pr = await self.call(
                "POST",
                f"{base}/pullrequests",
                json={
                    "sourceRefName": ref,
                    "targetRefName": f"refs/heads/{repo.default_branch}",
                    "title": title,
                    "description": body[:4000],
                },
            )
        except PlatformError:
            await self._drop(base, ref)
            raise
        n = str(pr.json()["pullRequestId"])
        return FixPr(n, f"{repo.url}/pullrequest/{n}")

    async def _drop(self, base: str, ref: str) -> None:
        # The branch may carry our commit by now, so look up its current tip.
        try:
            tip = (
                await self.call("GET", f"{base}/refs", params={"filter": ref.removeprefix("refs/")})
            ).json()["value"]
            for x in tip:
                if x["name"] == ref:
                    await self.call(
                        "POST",
                        f"{base}/refs",
                        json=[{"name": ref, "oldObjectId": x["objectId"], "newObjectId": _ZERO}],
                    )
        except PlatformError:
            pass  # best effort: an orphan branch is harmless

    async def fix_state(self, repo: Repo, number: str) -> Literal["open", "merged", "closed"]:
        base = self._base(repo)
        status = (await self.call("GET", f"{base}/pullrequests/{enc(number)}")).json()["status"]
        return {"completed": "merged", "abandoned": "closed"}.get(status, "open")

    # ---- S2: settings, the organization and run history (a part the token cannot read goes to `missing`)

    async def settings(self, repo: Repo) -> RepoSettings:
        project = enc(repo.full_name.split("/")[1])
        missing: dict[str, str] = {}
        branch, secrets, runners = await gather_limited(
            [
                guard(
                    missing,
                    "branch",
                    "Code (read) scope on the project",
                    self._branch(project, repo),
                ),
                guard(
                    missing,
                    "secrets",
                    "Library Reader role on the project",
                    self._secrets(project),
                ),
                guard(
                    missing,
                    "runners",
                    "Agent Pools (read) scope",
                    self._runners(project, repo),
                ),
            ]
        )
        # shortcut: fork PR approval, the default job token right, keys and collaborators need per-pipeline or other-host reads, they stay None
        return RepoSettings(
            repo.id,
            branch or BranchRules(repo.default_branch),
            None,
            None,
            secrets,
            runners,
            None,
            None,
            missing,
        )

    async def _branch(self, project: str, repo: Repo) -> BranchRules:
        b = repo.default_branch
        if not b:
            return BranchRules("")
        r = await self.call(
            "GET",
            f"{project}/_apis/git/policy/configurations",
            params={"repositoryId": repo.id, "refName": f"refs/heads/{b}"},
        )
        # shortcut: first page of policies only (100), upgrade with the continuation token
        pol = [
            p for p in r.json()["value"] if p.get("isEnabled") and p.get("isBlocking")
        ]  # optional policies protect nothing

        def of(kind: str) -> list[dict]:
            return [p.get("settings") or {} for p in pol if p["type"]["id"] == kind]

        checks = [
            x.get("displayName") or f"build {x.get('buildDefinitionId')}" for x in of(_BUILD_CHECK)
        ]
        checks += [x["statusName"] for x in of(_STATUS_CHECK)]
        mins = of(_MIN_REVIEWERS)
        # force push, deletes and admin bypass are security permissions, not policies: not read
        return BranchRules(
            b,
            bool(pol),
            max((x.get("minimumApproverCount", 0) for x in mins), default=0),
            bool(
                of(_REQUIRED_REVIEWERS)
            ),  # Azure has no CODEOWNERS, a required reviewers policy is the nearest
            any(x.get("resetOnSourcePush") for x in mins),
            tuple(checks),
        )

    async def _secrets(self, project: str) -> tuple[Secret, ...]:
        r = await self.call("GET", f"{project}/_apis/distributedtask/variablegroups")
        out: list[Secret] = []
        for grp in r.json()["value"]:
            names = [n for n, v in (grp.get("variables") or {}).items() if v.get("isSecret")]
            if not names:
                continue
            p = await self.call(
                "GET", f"{project}/_apis/pipelines/pipelinepermissions/variablegroup/{grp['id']}"
            )
            reach: Literal["all", "selected"] = (
                "all" if (p.json().get("allPipelines") or {}).get("authorized") else "selected"
            )
            out += [Secret(n, "org", reach) for n in names]
        return tuple(out)

    async def _runners(self, project: str, repo: Repo) -> tuple[Runner, ...]:
        r = await self.call("GET", f"{project}/_apis/distributedtask/queues")
        return tuple(
            Runner(q["name"], not (q.get("pool") or {}).get("isHosted"), repo.public)
            for q in r.json()["value"]
        )

    async def orgs(self) -> list[OrgSettings]:
        missing: dict[str, str] = {}
        members = None
        # Members live on the vssps host of Azure DevOps Services. Sign-in (MFA) status is Entra ID's, never read.
        if httpx.URL(str(self._http.base_url)).host == "dev.azure.com":
            members = await guard(
                missing, "members", "Project Collection Administrator", self._owners()
            )
        else:
            missing["members"] = "Azure DevOps Services (dev.azure.com) only"
        return [OrgSettings(self._org, members, None, None, missing)]

    async def _owners(self) -> tuple[Member, ...]:
        g = f"https://vssps.dev.azure.com/{enc(self._org)}/_apis/graph"
        pca = None
        token = ""
        for _ in range(MAX_PAGES):  # the group may sit on a later page
            r = await self.call(
                "GET",
                f"{g}/groups",
                params={**_GRAPH, **({"continuationToken": token} if token else {})},
            )
            pca = next(
                (
                    x
                    for x in r.json()["value"]
                    if x["principalName"].endswith("\\Project Collection Administrators")
                ),
                None,
            )
            token = r.headers.get("x-ms-continuationtoken", "")
            if pca or not token:
                break
        if not pca:
            raise PlatformError("not_found", "azure: group not found")  # becomes `missing`
        links = (
            await self.call(
                "GET",
                f"{g}/memberships/{enc(pca['descriptor'])}",
                params={**_GRAPH, "direction": "down"},
            )
        ).json()["value"]
        # shortcut: people added straight to the group; nested groups are not opened
        users = [
            m["memberDescriptor"]
            for m in links
            if m["memberDescriptor"].startswith(("aad.", "msa.", "win."))
        ]
        rows = await gather_limited(
            self.call("GET", f"{g}/users/{enc(d)}", params=_GRAPH) for d in users
        )
        return tuple(
            Member(u.get("mailAddress") or u["principalName"], "owner")
            for u in (r.json() for r in rows)
        )

    async def runs(self, repo: Repo, since: datetime) -> AsyncIterator[Run]:
        project = enc(repo.full_name.split("/")[1])
        since = utc(since)
        params = {
            "repositoryId": repo.id,
            "repositoryType": "TfsGit",
            "statusFilter": "completed",
            "queryOrder": "finishTimeDescending",
            "minTime": since.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "$top": 100,
        }
        token = ""
        for _ in range(MAX_PAGES):
            r = await self.call(
                "GET",
                f"{project}/_apis/build/builds",
                params={**params, **({"continuationToken": token} if token else {})},
            )
            fresh = [
                b for b in r.json()["value"] if (parse_dt(b.get("finishTime")) or since) > since
            ]
            for run in await gather_limited(self._build(project, b) for b in fresh):
                yield run
            token = r.headers.get("x-ms-continuationtoken", "")
            if not token:
                return
        raise PlatformError("unreachable", "too many pages")

    async def _build(self, project: str, b: dict) -> Run:
        r = await self.call("GET", f"{project}/_apis/build/builds/{b['id']}/timeline", allow=(404,))
        recs = r.json().get("records") or [] if r.status_code == 200 else []
        queued = parse_dt(b.get("queueTime"))
        jobs = [x for x in recs if x["type"] == "Job"]
        first = min(
            (x for x in jobs if x.get("startTime")), key=lambda x: x["startTime"], default=None
        )
        out = []
        for j in jobs:
            steps = []
            for t in recs:
                took = seconds(parse_dt(t.get("startTime")), parse_dt(t.get("finishTime")))
                if t["type"] == "Task" and t.get("parentId") == j["id"] and took is not None:
                    steps.append(Step(t["name"], took))
            result = j.get("result") or ""
            out.append(
                Job(
                    j["name"],
                    _STATUS.get(result, "skipped"),
                    queued if j is first else None,  # shortcut: only the first job's wait is known
                    parse_dt(j.get("startTime")),
                    parse_dt(j.get("finishTime")),
                    tuple(steps),
                )
            )
        reason = b.get("reason") or ""
        return Run(
            str(b["id"]),
            b["definition"]["name"],
            b.get("sourceVersion") or "",
            (b.get("sourceBranch") or "").removeprefix("refs/heads/"),
            _EVENT.get(reason, reason),
            _STATUS.get(b.get("result") or "", "skipped"),
            queued or parse_dt(b["finishTime"]),  # type: ignore[arg-type]
            parse_dt(b.get("finishTime")),
            tuple(out),
        )
