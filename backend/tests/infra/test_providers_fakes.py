"""Small fakes shared by the provider reader tests. No test here: it only holds helpers."""

import json

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.providers.base import Ctx


class FakeHttp:
    """Answers by URL. A value is a reply, a callable(body) or an Exception; a list is used one
    reply per call (the last one repeats)."""

    def __init__(self, routes: dict):
        self.routes = routes
        self.calls: list[tuple[str, str, dict, object]] = []

    async def _answer(self, method, url, headers, body):
        self.calls.append((method, url, headers or {}, body))
        if url not in self.routes:
            raise AssertionError(f"unexpected request {method} {url}")
        answer = self.routes[url]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer):
            answer = answer(body)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def json(self, method, url, *, cloud, action, headers=None, json_body=None, **_):
        return await self._answer(method, url, headers, json_body)

    async def json_page(self, method, url, *, cloud, action, headers=None, data=None, **_):
        """A reply may be (body, next_page) to send OCI's opc-next-page header."""
        answer = await self._answer(method, url, headers, data)
        return answer if isinstance(answer, tuple) else (answer, None)

    async def array_page(self, method, url, *, cloud, action, headers=None, **_):
        """An OCI list call; a list route nobody scripted answers an empty page."""
        if url not in self.routes:
            self.calls.append((method, url, headers or {}, None))
            return [], None
        answer = await self._answer(method, url, headers, None)
        return answer if isinstance(answer, tuple) else (answer, None)

    async def text(self, method, url, *, cloud, action, headers=None, data=None, **_):
        answer = await self._answer(method, url, headers, data)
        return answer if isinstance(answer, str) else json.dumps(answer)


def make_ctx(creds: dict, http=None, aws=None, scope="123456789012") -> Ctx:
    waits: list[float] = []

    async def get_creds():
        return creds

    async def sign(method, url, body):
        return {"authorization": "signed"}

    async def sleep(seconds):
        waits.append(seconds)

    def aws_call(service, operation, action, region, endpoints, keys, **params):
        answer = (aws or {}).get((service, operation), {})
        if callable(answer):
            answer = answer(region, **params)
        if isinstance(answer, Exception):
            raise answer
        return answer

    ctx = Ctx(
        {"id": "a", "provider": "x", "name": "n", "scope": scope},
        get_creds, http, CloudEndpoints(), sign, aws_call, sleep=sleep,
    )  # fmt: skip
    ctx.waits = waits  # type: ignore[attr-defined]
    return ctx
