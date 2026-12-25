"""M23: the hub's public `/ping/{secret}`: no sign-in, a wrong shape never asks Monitoring, the
secret is never sent on (only its digest, in a body) and never logged."""

import logging

import aiohttp
from fastapi import FastAPI, HTTPException

from omnikrux.appkit import secure_app
from omnikrux.config import Settings
from omnikrux.hub.people.credentials import digest, new_secret
from omnikrux.serve import HIDE_CALLBACK
from tests.hub.split import KEYS, bind, serving, split
from tests.hub.test_across import register

SECRET = new_secret()


def monitoring_fake(known: set[str], status: int = 200) -> FastAPI:
    app = FastAPI()
    secure_app(app, Settings(join_key=KEYS["monitoring"], in_container=False))
    app.state.seen = []

    @app.post("/internal/hub/ping")
    async def ping(body: dict):
        app.state.seen.append(body)
        if status != 200:
            raise HTTPException(status)
        return {"known": body["digest"] in known}

    return app


async def take(method: str, url: str, **kw):
    async with aiohttp.ClientSession() as http, http.request(method, url, **kw) as r:
        return r.status, await r.text(), r


async def test_known_unknown_shape_and_methods(tmp_path):
    async with split(tmp_path, apps=()) as s:
        sock, fake = bind(), monitoring_fake({digest(SECRET)})
        async with serving(fake, [sock]):
            await register(s, "monitoring", sock)
            status, text, r = await take("GET", f"{s.public}/ping/{SECRET}")
            assert (status, text) == (200, "OK")
            assert "set-cookie" not in r.headers
            assert fake.state.seen == [{"digest": digest(SECRET), "failed": False}]
            # a big body is never read, a query is ignored
            status, text, _ = await take(
                "POST", f"{s.public}/ping/{SECRET}/fail?x=1", data=b"x" * 5_000_000
            )
            assert (status, text) == (200, "OK")
            assert fake.state.seen[-1] == {"digest": digest(SECRET), "failed": True}
            status, text, _ = await take("GET", f"{s.public}/ping/{new_secret()}")
            assert (status, text) == (404, "There is no such address.")
            asked = len(fake.state.seen)
            for bad in ("short", "x" * 44, "é" * 43):
                assert (await take("GET", f"{s.public}/ping/{bad}"))[0] == 404
            assert len(fake.state.seen) == asked  # a wrong shape never asks Monitoring
            for method in ("HEAD", "PUT", "DELETE"):
                assert (await take(method, f"{s.public}/ping/{SECRET}"))[0] == 405
            # the public port does not reach Monitoring's internal route
            status, _, _ = await take("POST", f"{s.public}/internal/hub/ping", json={})
            assert status in (403, 404)


async def test_wrong_tries_lock_one_address_out(tmp_path):
    async with split(tmp_path, apps=()) as s:
        sock = bind()
        async with serving(monitoring_fake(set()), [sock]):
            await register(s, "monitoring", sock)
            codes = [(await take("GET", f"{s.public}/ping/{'a' * 43}"))[0] for _ in range(7)]
    assert codes == [404] * 5 + [429] * 2


async def test_a_right_address_is_never_locked_out_by_wrong_ones(tmp_path):
    async with split(tmp_path, apps=()) as s:
        sock = bind()
        async with serving(monitoring_fake({digest(SECRET)}), [sock]):
            await register(s, "monitoring", sock)
            for _ in range(6):  # an old job still calling a removed address
                await take("GET", f"{s.public}/ping/{'a' * 43}")
            assert (await take("GET", f"{s.public}/ping/{'b' * 43}"))[0] == 429
            assert (await take("GET", f"{s.public}/ping/{SECRET}"))[0] == 200


async def test_monitoring_off_or_failing_gives_503_so_curl_retries(tmp_path):
    async with split(tmp_path, apps=()) as s:
        assert (await take("GET", f"{s.public}/ping/{SECRET}"))[0] == 503  # not installed
        sock = bind()
        async with serving(monitoring_fake({digest(SECRET)}, status=500), [sock]):
            await register(s, "monitoring", sock)
            assert (await take("GET", f"{s.public}/ping/{SECRET}"))[0] == 503


def test_the_access_log_never_holds_the_secret():
    for path in (f"/ping/{SECRET}", f"/ping/{SECRET}/fail", f"/ping/{SECRET}?a=b"):
        record = logging.LogRecord(
            "uvicorn.access",
            20,
            "",
            0,
            '%s - "%s %s HTTP/%s" %d',
            ("c", "GET", path, "1.1", 200),
            None,
        )
        HIDE_CALLBACK.filter(record)
        assert record.args[2] == "/ping/..." and SECRET not in record.getMessage()
