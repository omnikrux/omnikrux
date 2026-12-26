"""M26: the hub's public `POST /server/report`: the key only in the Authorization header, a wrong
shape never asks Monitoring, only the digest is sent on, and the key is never logged."""

import json
import logging

from fastapi import FastAPI, HTTPException

from omnikrux.appkit import secure_app
from omnikrux.config import Settings
from omnikrux.hub.people.credentials import digest, new_secret
from tests.hub.split import KEYS, bind, serving, split
from tests.hub.test_across import register
from tests.hub.test_ping import take

KEY = new_secret()
URL = "/server/report"
REPORT = {"version": 1, "cpu": 5.0}


def monitoring_fake(known: set[str], status: int = 200) -> FastAPI:
    app = FastAPI()
    secure_app(app, Settings(join_key=KEYS["monitoring"], in_container=False))
    app.state.seen = []

    @app.post("/internal/hub/server-report")
    async def report(body: dict):
        app.state.seen.append(body)
        if status != 200:
            raise HTTPException(status)
        return {"known": body["digest"] in known}

    return app


def bearer(key: str = KEY) -> dict:
    return {"Authorization": f"Bearer {key}"}


async def test_a_known_key_is_passed_on_as_its_digest_only(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    async with split(tmp_path, apps=()) as s:
        sock, fake = bind(), monitoring_fake({digest(KEY)})
        async with serving(fake, [sock]):
            await register(s, "monitoring", sock)
            status, text, r = await take("POST", s.public + URL, json=REPORT, headers=bearer())
            assert (status, text) == (200, "OK")
            assert r.headers["cache-control"] == "no-store" and "set-cookie" not in r.headers
            assert fake.state.seen == [{"digest": digest(KEY), "report": REPORT}]
            assert KEY not in json.dumps(fake.state.seen)
            status, _, _ = await take(
                "POST", s.public + URL, json=REPORT, headers=bearer(new_secret())
            )
            assert status == 401
    assert KEY not in caplog.text


async def test_the_key_counts_only_in_the_header(tmp_path):
    async with split(tmp_path, apps=()) as s:
        sock, fake = bind(), monitoring_fake({digest(KEY)})
        async with serving(fake, [sock]):
            await register(s, "monitoring", sock)
            tries = [
                {"params": {"key": KEY}},
                {"cookies": {"key": KEY}},
                {"headers": {"Authorization": KEY}},
                {"headers": {"Authorization": f"Basic {KEY}"}},
                {"headers": bearer("x" * 44)},
                {"headers": bearer("é" * 43)},
            ]
            for more in tries:
                status, _, _ = await take("POST", s.public + URL, json=REPORT, **more)
                assert status in (401, 429)
            status, _, _ = await take("POST", f"{s.public}{URL}/{KEY}", json=REPORT)
            assert status in (404, 405)
            assert fake.state.seen == []  # none of these asked Monitoring


async def test_size_json_and_version_are_checked_before_monitoring(tmp_path):
    async with split(tmp_path, apps=()) as s:
        sock, fake = bind(), monitoring_fake({digest(KEY)})
        async with serving(fake, [sock]):
            await register(s, "monitoring", sock)
            post = s.public + URL
            big = json.dumps({"version": 1, "pad": "x" * 70_000})
            assert (await take("POST", post, data=big, headers=bearer()))[0] == 413
            for bad in (
                b"not json",
                b'{"version": 1, "cpu": NaN}',
                b'{"version": 1, "cpu": Infinity}',
                b"[1]",
                b'{"version": 2}',
                b'{"version": true}',
                b"{}",
                b"[" * 30_000 + b"]" * 30_000,
            ):
                assert (await take("POST", post, data=bad, headers=bearer()))[0] == 400
            for method in ("GET", "PUT", "DELETE"):
                assert (await take(method, post, headers=bearer()))[0] == 405
            assert fake.state.seen == []


async def test_wrong_keys_lock_out_but_a_right_key_never(tmp_path):
    async with split(tmp_path, apps=()) as s:
        sock = bind()
        async with serving(monitoring_fake({digest(KEY)}), [sock]):
            await register(s, "monitoring", sock)
            post = s.public + URL
            codes = [
                (await take("POST", post, json=REPORT, headers=bearer("a" * 43)))[0]
                for _ in range(7)
            ]
            assert codes == [401] * 5 + [429] * 2
            assert (await take("POST", post, json=REPORT, headers=bearer()))[0] == 200


async def test_monitoring_off_or_failing_gives_503(tmp_path):
    async with split(tmp_path, apps=()) as s:
        post = s.public + URL
        assert (await take("POST", post, json=REPORT, headers=bearer()))[0] == 503
        sock = bind()
        async with serving(monitoring_fake({digest(KEY)}, status=500), [sock]):
            await register(s, "monitoring", sock)
            assert (await take("POST", post, json=REPORT, headers=bearer()))[0] == 503
