"""Docker Hub: the Hub API for one namespace (the user name), signed in with a personal access token."""

from __future__ import annotations

import httpx

from ..imagefacts import ImageRef
from ..platforms._http import enc, parse_dt
from . import RegistryError, _Reg, newest_first

_MAX_PAGES = 200


class DockerHub(_Reg):
    kind = "dockerhub"

    def __init__(
        self,
        token: str,
        username: str | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        if not username:
            raise ValueError("a user name is needed")
        self._user = username
        self._token = token
        self._signed_in = False
        super().__init__("https://hub.docker.com/v2", {}, transport=transport)

    def auth(self) -> tuple[str, str]:
        return (self._user, self._token)

    async def _login(self) -> None:
        if self._signed_in:
            return
        r = await self.call(
            "POST", "users/login", json={"username": self._user, "password": self._token}
        )
        self._http.headers["Authorization"] = f"JWT {r.json()['token']}"
        self._signed_in = True

    async def _results(self, url: str, **params: str):
        await self._login()
        page = 1
        for _ in range(_MAX_PAGES):
            r = await self.call(
                "GET", url, params={"page_size": "100", "page": str(page), **params}
            )
            body = r.json()
            for row in body["results"]:
                yield row
            if not body.get("next"):
                return
            page += 1
        raise RegistryError("unreachable", "dockerhub: too many pages")

    async def repositories(self) -> list[str]:
        return [
            f"{self._user}/{r['name']}"
            async for r in self._results(f"repositories/{enc(self._user)}/")
        ]

    async def tags(self, repository: str) -> list[ImageRef]:
        ns, _, name = repository.partition("/")
        refs = [
            ImageRef(
                "docker.io",
                repository,
                t["name"],
                t.get("digest"),
                parse_dt(t.get("tag_last_pushed") or t.get("last_updated")),
            )
            async for t in self._results(
                f"repositories/{enc(ns)}/{enc(name)}/tags", ordering="last_updated"
            )
        ]
        return newest_first(refs)
