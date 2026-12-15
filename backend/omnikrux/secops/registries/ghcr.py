"""GHCR: the registry has no catalog, so packages come from the GitHub API (read:packages)."""

from __future__ import annotations

import httpx

from ..imagefacts import ImageRef
from ..platforms import PlatformError
from ..platforms._http import enc, parse_dt
from ..platforms.github import _api_url
from . import RegistryError, _Reg, newest_first


class Ghcr(_Reg):
    kind = "ghcr"

    def __init__(
        self,
        token: str,
        base_url: str | None = None,
        username: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._user = username or "oauth"  # GHCR accepts any user name with a token
        self._owner: dict[str, str] = {}  # repository -> API path of its owner
        self._token = token
        self.skipped: list[str] = []  # orgs the token could not list: "not checked", never "empty"
        super().__init__(
            _api_url(base_url),
            {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            transport=transport,
        )

    def auth(self) -> tuple[str, str]:
        return (self._user, self._token)

    async def repositories(self) -> list[str]:
        out: list[str] = []
        owners = [("user", None)]
        for org in await self.pages("user/orgs", params={"per_page": 100}):
            owners.append((f"orgs/{enc(org['login'])}", org["login"]))
        for path, org in owners:
            try:
                rows = await self.pages(
                    f"{path}/packages", params={"package_type": "container", "per_page": 100}
                )
            except PlatformError as e:
                # an org that blocks the token must not hide the rest; the user's own list must work
                if org is None or e.code not in ("forbidden", "not_found"):
                    raise
                self.skipped.append(org)
                continue
            for p in rows:
                repo = f"{p['owner']['login']}/{p['name']}".lower()
                self._owner[repo] = path
                out.append(repo)
        return out

    async def tags(self, repository: str) -> list[ImageRef]:
        owner, _, name = repository.partition("/")
        path = self._owner.get(repository)
        if path is None:  # tags asked before repositories: org first, then a user
            for path in (f"orgs/{enc(owner)}", f"users/{enc(owner)}"):
                try:
                    return await self._versions(path, repository, name)
                except PlatformError as e:
                    if e.code != "not_found":
                        raise
            raise RegistryError("not_found", "ghcr: not_found")
        return await self._versions(path, repository, name)

    async def _versions(self, path: str, repository: str, name: str) -> list[ImageRef]:
        rows = await self.pages(
            f"{path}/packages/container/{enc(name)}/versions", params={"per_page": 100}
        )
        refs = [
            ImageRef(
                "ghcr.io",
                repository,
                tag,
                v["name"],
                parse_dt(v.get("created_at")),
            )
            for v in rows
            for tag in v["metadata"]["container"]["tags"]
        ]
        return newest_first(refs)
