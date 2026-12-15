"""GitLab (gitlab.com, and self-managed by base URL) over REST v4."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

import httpx

from . import FixPr, PlatformError, Repo
from ._http import Client, decode, enc, gather_limited

_DEVELOPER = 30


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
