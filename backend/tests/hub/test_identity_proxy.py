"""X41: the hub tells an app who is calling, never what the browser claims, and closes a
stream once its caller signs out or loses access."""

import aiohttp
from fastapi import FastAPI, Request, WebSocket

from omnikrux.appkit import secure_app
from omnikrux.audit.store import actor_of
from omnikrux.config import Settings
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.security.identity import HEADER, Grant, Identity, identity_of
from tests.hub.split import KEYS, bind, serving, split
from tests.hub.test_split import call, heartbeat

FORGED = Identity("user", "x", "Mallory", "mallory", "sso", (Grant("admin", "email"),)).encode()


def echo_app() -> FastAPI:
    """An app that answers with what the hub told it and the headers it got."""
    app = FastAPI()
    secure_app(app, Settings(join_key=KEYS["email"], in_container=False))

    @app.get("/api/email/who")
    async def who(request: Request) -> dict:
        identity = identity_of(request)
        return {
            "actor": actor_of(request),
            "grants": [g.out() for g in identity.grants] if identity else None,
            "cookie": request.headers.get("cookie"),
            "authorization": request.headers.get("authorization"),
            "ref": identity.ref if identity else None,
        }

    @app.websocket("/api/email/stream")
    async def stream(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_json({"actor": actor_of(websocket)})
        await websocket.receive()  # open until the hub closes it

    return app


async def with_echo(s, stack_sock):
    port = stack_sock.getsockname()[1]
    beat = heartbeat("email", f"http://127.0.0.1:{port}", prefixes=["/api/email"])
    status, body = await call(
        "POST",
        f"{s.internal}/internal/apps/heartbeat",
        json=beat,
        headers={"x-omnikrux-join-key": KEYS["email"]},
    )
    assert status == 200, body


async def test_the_app_hears_the_signed_in_caller_and_never_the_browser(tmp_path):
    sock = bind()
    async with split(tmp_path, apps=()) as s, serving(echo_app(), [sock]):
        await with_echo(s, sock)
        status, body = await call(
            "GET",
            f"{s.public}/api/email/who",
            headers={HEADER: FORGED, "Cookie": f"{SESSION_COOKIE}={s.session}"},
        )
        assert status == 200, body
        assert body["actor"] == "admin (break-glass)"
        assert body["grants"] == [{"role": "admin", "app": "email", "scope": None}]
        assert body["cookie"] is None and body["authorization"] is None

        # Straight to the app with a forged identity: no join key, no answer.
        port = sock.getsockname()[1]
        assert (
            await call("GET", f"http://127.0.0.1:{port}/api/email/who", headers={HEADER: FORGED})
        )[0] == 401


async def test_a_grant_removal_or_sign_out_closes_open_streams(tmp_path):
    sock = bind()
    async with split(tmp_path, apps=()) as s, serving(echo_app(), [sock]):
        await with_echo(s, sock)
        people, streams = s.hub.state.people, s.hub.state.streams
        user = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
        grant = await people.add_grant("user", user.id, Grant("viewer", "email"))
        cookie = {"Cookie": f"{SESSION_COOKIE}={await people.start_session(user.id, 'sso')}"}
        url = f"{s.public}/api/email/stream"
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(url, headers=cookie | {"Origin": s.public}) as ws:
                assert (await ws.receive_json(timeout=10))["actor"] == "ana@example.com"
                await people.remove_grant(grant["id"])
                await streams.check()  # what the minute's round (or the grant route) does
                closed = await ws.receive(timeout=10)
                assert closed.type == aiohttp.WSMsgType.CLOSE and closed.data == 4401

            admin = {"Cookie": f"{SESSION_COOKIE}={s.session}", "Origin": s.public}
            async with http.ws_connect(url, headers=admin) as ws:
                await ws.receive_json(timeout=10)
                status, _ = await call("POST", f"{s.public}/api/hub/signout", headers=admin)
                assert status == 204  # the sign-out checks the streams at once
                closed = await ws.receive(timeout=10)
                assert closed.type == aiohttp.WSMsgType.CLOSE and closed.data == 4401


async def test_an_app_asks_the_hub_whether_a_caller_may_still_use_what_they_opened(tmp_path):
    sock = bind()
    async with split(tmp_path, apps=()) as s, serving(echo_app(), [sock]):
        await with_echo(s, sock)
        people = s.hub.state.people
        user = await people.sso_user("https://idp.example", "u2", "bo@example.com", "Bo", [])
        grant = await people.add_grant("user", user.id, Grant("viewer", "email"))
        cookie = {"Cookie": f"{SESSION_COOKIE}={await people.start_session(user.id, 'sso')}"}
        status, body = await call("GET", f"{s.public}/api/email/who", headers=cookie)
        assert status == 200, body
        ref = body["ref"]
        assert ref and "bo@example.com" not in ref  # sealed by the hub, opaque to the app

        async def check(*refs, key=KEYS["email"]):
            return await call(
                "POST",
                f"{s.internal}/internal/people/check",
                json={"refs": list(refs)},
                headers={"x-omnikrux-join-key": key},
            )

        status, body = await check(ref, "forged")
        assert status == 200, body
        viewer = {"role": "viewer", "app": "email", "cluster": None, "namespace": None}
        assert body["grants"] == {ref: [viewer | {"environment": None}], "forged": None}

        await people.remove_grant(grant["id"])
        assert (await check(ref))[1]["grants"] == {ref: []}
        await call("POST", f"{s.public}/api/hub/signout", headers=cookie)
        assert (await check(ref))[1]["grants"] == {ref: None}
        assert (await check(ref, key="wrong"))[0] == 401
