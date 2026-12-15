"""Harbor: projects, repositories and artifacts through its v2.0 API (basic auth, a robot account works)."""

from __future__ import annotations

import httpx

from ..imagefacts import ImageRef
from ..platforms._http import enc, parse_dt
from . import _Reg, basic, newest_first


class Harbor(_Reg):
    kind = "harbor"

    def __init__(
        self,
        token: str,
        base_url: str | None = None,
        username: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not base_url or not username:
            raise ValueError("an address and a user name are needed")
        self._auth = (username, token)
        base = base_url.rstrip("/")
        url = httpx.URL(base)
        self._host = url.netloc.decode()
        super().__init__(
            base + "/api/v2.0",
            {"Authorization": basic(*self._auth)},
            transport=transport,
        )

    def auth(self) -> tuple[str, str]:
        return self._auth

    async def repositories(self) -> list[str]:
        out: list[str] = []
        for p in await self.pages("projects", params={"page_size": 100}):
            name = p["name"]
            rows = await self.pages(f"projects/{enc(name)}/repositories", params={"page_size": 100})
            out += [r["name"] for r in rows]
        return out

    async def tags(self, repository: str) -> list[ImageRef]:
        project, _, rest = repository.partition("/")
        # Harbor wants the slashes of the repository name encoded twice
        rows = await self.pages(
            f"projects/{enc(project)}/repositories/{enc(enc(rest))}/artifacts",
            params={"page_size": 100, "with_tag": "true", "sort": "-push_time"},
        )
        refs = [
            ImageRef(
                self._host,
                repository,
                t["name"],
                a["digest"],
                parse_dt(t.get("push_time") or a.get("push_time")),
            )
            for a in rows
            for t in a.get("tags") or []
        ]
        return newest_first(refs)
