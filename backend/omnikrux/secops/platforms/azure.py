"""Azure DevOps (cloud organization, or Server by base URL) over REST 7.1.

The base URL is the organization address, for example https://dev.azure.com/acme.
"""

from __future__ import annotations

import base64
from collections.abc import Mapping
from typing import Literal

import httpx

from . import FixPr, PlatformError, Repo
from ._http import Client, decode, enc, gather_limited

_ZERO = "0" * 40
_GIT_NS = "2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87"
_NEEDED = 4 | 16 | 16384  # Contribute, CreateBranch, PullRequestContribute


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
        projects: list[str] = []
        token = ""
        while True:  # projects page with a continuation token in the answer headers
            r = await self.call(
                "GET",
                "_apis/projects",
                params={"$top": 100, **({"continuationToken": token} if token else {})},
            )
            projects += [p["name"] for p in r.json()["value"]]
            token = r.headers.get("x-ms-continuationtoken", "")
            if not token:
                break

        async def one(row: dict) -> Repo:
            ref = row.get("defaultBranch") or ""  # "refs/heads/main"; missing on an empty repo
            head = ""
            if ref:  # shortcut: one call per repo for the head sha, upgrade when an organization passes ~1000 repos
                refs = (
                    await self.call(
                        "GET",
                        f"{enc(row['project']['name'])}/_apis/git/repositories/{row['id']}/refs",
                        params={"filter": ref.removeprefix("refs/")},
                    )
                ).json()["value"]
                head = next((x["objectId"] for x in refs if x["name"] == ref), "")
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
        return await gather_limited(one(row) for r in lists for row in r.json()["value"])

    def _item(self, repo: Repo, path: str, **extra: str) -> dict[str, str]:
        return {
            "path": "/" + path,
            "versionDescriptor.version": repo.head,
            "versionDescriptor.versionType": "commit",
            **extra,
        }

    async def tree(self, repo: Repo) -> list[str]:
        if not repo.head:
            return []
        base = self._base(repo)
        r = await self.call(
            "GET", f"{base}/items", params=self._item(repo, "", recursionLevel="Full")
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
