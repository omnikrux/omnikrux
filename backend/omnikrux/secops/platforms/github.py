"""GitHub (github.com, and Enterprise Server by base URL) over the REST API."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

import httpx

from . import FixPr, PlatformError, Repo
from ._http import Client, decode, enc, gather_limited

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
        rows = await self.pages("user/repos", params={"per_page": 100})

        async def one(row: dict) -> Repo:
            branch = row.get("default_branch") or ""
            head = ""
            if branch:  # shortcut: one call per repo for the head sha, upgrade to GraphQL when orgs pass ~1000 repos
                try:
                    r = await self.call(
                        "GET",
                        f"repos/{row['full_name']}/commits/{enc(branch)}",
                        headers={"Accept": "application/vnd.github.sha"},
                    )
                    head = r.text.strip()
                except PlatformError as e:
                    if e.code not in ("not_found", "conflict"):  # an empty repo has no commit
                        raise
            return Repo(
                str(row["id"]),
                row["full_name"],
                branch,
                head,
                not row["private"],
                bool(row["archived"]),
                row["html_url"],
            )

        return await gather_limited(one(r) for r in rows)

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
        perms = r.json().get("permissions") or {}
        return bool(perms.get("push"))

    async def open_fix(
        self, repo: Repo, branch: str, title: str, body: str, files: Mapping[str, str]
    ) -> FixPr:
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
            await self.call("DELETE", f"repos/{repo.full_name}/git/refs/heads/{branch}")
        except PlatformError:
            pass  # best effort: an orphan branch is harmless

    async def fix_state(self, repo: Repo, number: str) -> Literal["open", "merged", "closed"]:
        d = (await self.call("GET", f"repos/{repo.full_name}/pulls/{enc(number)}")).json()
        return "merged" if d.get("merged") else d["state"]
