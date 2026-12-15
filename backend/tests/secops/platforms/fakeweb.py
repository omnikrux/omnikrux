"""A tiny routing httpx.MockTransport: answers by (method, raw path), records every request."""

from __future__ import annotations

import httpx

TOKEN = "tok-SECRET-0123456789"


class Web:
    def __init__(self):
        self.routes: dict[tuple[str, str], list] = {}
        self.seen: list[httpx.Request] = []

    def on(self, method: str, path: str, *answers):
        """Each answer: an httpx.Response, or a callable(request) -> Response. The last repeats."""
        self.routes[(method, path)] = list(answers)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        key = (request.method, request.url.raw_path.decode().split("?")[0])
        answers = self.routes.get(key)
        if answers is None:
            return httpx.Response(404, json={"message": f"no route {key}"})
        a = answers.pop(0) if len(answers) > 1 else answers[0]
        return a(request) if callable(a) else a

    @property
    def transport(self):
        return httpx.MockTransport(self)

    def bodies(self, method: str, path: str):
        return [
            __import__("json").loads(r.content)
            for r in self.seen
            if r.method == method and r.url.raw_path.decode().split("?")[0] == path
        ]


def ok(body=None, **kw):
    return httpx.Response(200, json=body if body is not None else {}, **kw)
