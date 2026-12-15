"""Azure Container Registry: the catalog and tag list of the registry API, plus ACR's tag details."""

from __future__ import annotations

import httpx

from ..imagefacts import ImageRef
from ..platforms import PlatformError
from ..platforms._http import enc, parse_dt
from . import _Reg, basic, newest_first


class Acr(_Reg):
    kind = "acr"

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
        self._host = httpx.URL(base_url).netloc.decode()
        super().__init__(
            base_url.rstrip("/"),
            {"Authorization": basic(*self._auth)},
            transport=transport,
        )

    def auth(self) -> tuple[str, str]:
        return self._auth

    async def repositories(self) -> list[str]:
        return await self.pages("v2/_catalog", "repositories", params={"n": 100})

    async def tags(self, repository: str) -> list[ImageRef]:
        path = "/".join(enc(p) for p in repository.split("/"))
        try:  # ACR's own call gives digest and push time
            rows = await self.pages(
                f"acr/v1/{path}/_tags", "tags", params={"n": 100, "orderby": "timedesc"}
            )
            refs = [
                ImageRef(
                    self._host,
                    repository,
                    t["name"],
                    t.get("digest"),
                    parse_dt(t.get("lastUpdateTime") or t.get("createdTime")),
                )
                for t in rows
            ]
        except PlatformError as e:  # a token that may only pull still lists names
            if e.code not in ("forbidden", "not_found"):
                raise
            refs = []
            async for page in self.each_page(f"v2/{path}/tags/list", "tags", params={"n": 100}):
                refs += [ImageRef(self._host, repository, n, None) for n in page or []]
        return newest_first(refs)
