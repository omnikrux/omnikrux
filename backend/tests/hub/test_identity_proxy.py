"""X41: the hub tells an app who is calling, never what the browser claims, and closes a
stream once its caller signs out or loses access."""

from datetime import UTC, datetime, timedelta

import aiohttp
from fastapi import FastAPI, Request, Response, WebSocket

from omnikrux.appkit import secure_app
from omnikrux.audit.store import actor_of
from omnikrux.config import Settings
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.security.identity import HEADER, Grant, Identity, identity_of
from tests.hub.split import KEYS, bind, serving, split
from tests.hub.test_split import call, heartbeat

FORGED = Identity("user", "x", "Mallory", "mallory", "sso", (Grant("admin", "email"),)).encode()


# A path each app may claim (the hub refuses a heartbeat for another app's paths).
PREFIX = {"email": "/api/email", "kubernetes": "/api/port-forwards"}


def echo_app(app_id: str = "email") -> FastAPI:
    """An app that answers with what the hub told it and the headers it got."""
    app = FastAPI()
    secure_app(app, Settings(join_key=KEYS[app_id], in_container=False))

    @app.get(f"{PREFIX[app_id]}/who")
    async def who(request: Request) -> dict:
        identity = identity_of(request)
        return {
            "actor": actor_of(request),
            "grants": [g.out() for g in identity.grants] if identity else None,
            "cookie": request.headers.get("cookie"),
            "authorization": request.headers.get("authorization"),
            "ref": identity.ref if identity else None,
        }

    @app.get(f"{PREFIX[app_id]}/cookie")
    async def cookie() -> Response:
        response = Response("{}")
        response.set_cookie(SESSION_COOKIE, "x")
        return response

    @app.get("/apps/email/entry.js")
    async def entry() -> Response:
        return Response("alert('from the app')")

    @app.websocket(f"{PREFIX[app_id]}/stream")
    async def stream(websocket: WebSocket) -> None:
        await websocket.accept()
        await websocket.send_json({"actor": actor_of(websocket)})
        await websocket.receive()  # open until the hub closes it

    return app


async def with_echo(s, stack_sock, app_id: str = "email"):
    port = stack_sock.getsockname()[1]
    beat = heartbeat(app_id, f"http://127.0.0.1:{port}", prefixes=[PREFIX[app_id]])
    status, body = await call(
        "POST",
        f"{s.internal}/internal/apps/heartbeat",
        json=beat,
        headers={"x-omnikrux-join-key": KEYS[app_id]},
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
        assert body["ref"]  # sealed for the apps that check the caller again (relay, listeners)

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
    async with split(tmp_path, apps=()) as s, serving(echo_app("kubernetes"), [sock]):
        await with_echo(s, sock, "kubernetes")
        people = s.hub.state.people
        user = await people.sso_user("https://idp.example", "u2", "bo@example.com", "Bo", [])
        grant = await people.add_grant("user", user.id, Grant("viewer", "kubernetes"))
        cookie = {"Cookie": f"{SESSION_COOKIE}={await people.start_session(user.id, 'sso')}"}
        status, body = await call("GET", f"{s.public}/api/port-forwards/who", headers=cookie)
        assert status == 200, body
        ref = body["ref"]
        assert ref and "bo@example.com" not in ref  # sealed by the hub, opaque to the app

        async def check(*refs, key=KEYS["kubernetes"]):
            return await call(
                "POST",
                f"{s.internal}/internal/people/check",
                json={"refs": list(refs)},
                headers={"x-omnikrux-join-key": key},
            )

        status, body = await check(ref, "forged")
        assert status == 200, body
        viewer = {"role": "viewer", "app": "kubernetes", "cluster": None, "namespace": None}
        assert body["grants"] == {ref: [viewer | {"environment": None}], "forged": None}

        await people.remove_grant(grant["id"])
        assert (await check(ref))[1]["grants"] == {ref: []}
        await call("POST", f"{s.public}/api/hub/signout", headers=cookie)
        assert (await check(ref))[1]["grants"] == {ref: None}
        assert (await check(ref, key="wrong"))[0] == 401


async def test_an_app_asks_the_hub_for_grants_by_id_signed_in_or_not(tmp_path):
    """X58: an approval checks the requester again, hours later and maybe signed out."""
    async with split(tmp_path, apps=()) as s:
        people = s.hub.state.people
        user = await people.sso_user("https://idp.example", "u3", "cy@example.com", "Cy", [])
        grant = await people.add_grant("user", user.id, Grant("operator", "kubernetes"))
        await people.add_grant("user", user.id, Grant("admin", "email"))
        cookie = {"Cookie": f"{SESSION_COOKIE}={await people.start_session(user.id, 'sso')}"}

        async def by_id(*ids, key=KEYS["kubernetes"]):
            status, body = await call(
                "POST",
                f"{s.internal}/internal/people/check",
                json={"refs": [], "ids": list(ids)},
                headers={"x-omnikrux-join-key": key},
            )
            return body["by_id"] if status == 200 else status

        operator = {"role": "operator", "app": "kubernetes", "cluster": None, "namespace": None}
        assert await by_id(user.id, "nobody") == {  # the caller's app only
            user.id: [operator | {"environment": None}],
            "nobody": None,
        }
        await call("POST", f"{s.public}/api/hub/signout", headers=cookie)
        assert (await by_id(user.id))[user.id] == [operator | {"environment": None}]
        await people.remove_grant(grant["id"])
        assert await by_id(user.id) == {user.id: []}
        assert await by_id(user.id, key="wrong") == 401


async def test_who_could_answer_counts_a_role_from_a_group_after_a_day_away(tmp_path):
    """C17: an approver off since yesterday is still the approver; nobody gets in with it."""
    async with split(tmp_path, apps=()) as s:
        people = s.hub.state.people
        user = await people.sso_user("https://idp.example", "u5", "ed@example.com", "Ed", ["ops"])
        await people.start_session(user.id, "sso")
        await people.add_grant("group", "ops", Grant("admin", "calendar"))

        async def roles(**more):
            status, body = await call(
                "POST",
                f"{s.internal}/internal/people/check",
                json={"refs": [], "ids": [user.id, "nobody"], **more},
                headers={"x-omnikrux-join-key": KEYS["calendar"]},
            )
            assert status == 200 and body["by_id"]["nobody"] is None
            return [g["role"] for g in body["by_id"][user.id]]

        assert await roles() == ["admin"]
        clock = people._clock
        people._clock = lambda: clock() + timedelta(days=2)
        assert await roles() == [] and await roles(standing=True) == ["admin"]


async def test_a_token_is_checked_by_id_as_itself(tmp_path):
    """X60: a token's change request is checked again as that token: gone once it is revoked or
    expired, and never more than its maker still holds."""
    async with split(tmp_path, apps=()) as s:
        people = s.hub.state.people
        user = await people.sso_user("https://idp.example", "u4", "di@example.com", "Di", [])
        maker = Identity("user", user.id, "Di", "di@example.com", "sso")
        held = await people.add_grant("user", user.id, Grant("operator", "infra"))
        later = datetime.now(UTC) + timedelta(days=1)
        _, ci = await people.create_token("ci", maker, later, [Grant("operator", "infra")])

        async def by_id(*ids):
            status, body = await call(
                "POST",
                f"{s.internal}/internal/people/check",
                json={"refs": [], "ids": list(ids)},
                headers={"x-omnikrux-join-key": KEYS["infra"]},
            )
            assert status == 200
            return body["by_id"]

        operator = {"role": "operator", "app": "infra"} | dict.fromkeys(
            ("cluster", "namespace", "environment")
        )
        assert await by_id(ci["id"]) == {ci["id"]: [operator]}
        clock, people._clock = people._clock, lambda: later + timedelta(seconds=1)
        assert await by_id(ci["id"]) == {ci["id"]: None}  # expired
        people._clock = clock
        await people.remove_grant(held["id"])
        assert await by_id(ci["id"]) == {ci["id"]: []}  # its maker lost the role
        await people.add_grant("user", user.id, Grant("operator", "infra"))
        await people.revoke_token(ci["id"])
        assert await by_id(ci["id"]) == {ci["id"]: None}


async def test_app_cannot_set_hub_cookie(tmp_path):
    sock = bind()
    async with split(tmp_path, apps=()) as s, serving(echo_app(), [sock]):
        await with_echo(s, sock)
        async with (
            aiohttp.ClientSession() as http,
            http.get(
                f"{s.public}/api/email/cookie", headers={"Cookie": f"{SESSION_COOKIE}={s.session}"}
            ) as answer,
        ):
            assert answer.status == 200 and "set-cookie" not in answer.headers
            assert answer.headers["content-security-policy"] == "sandbox"  # never runs as the hub


async def test_app_ui_served_by_hub(tmp_path):
    ui = tmp_path / "ui"
    (ui / "email").mkdir(parents=True)
    (ui / "email" / "entry.js").write_text("console.log('hub')")
    sock = bind()
    async with split(tmp_path, apps=(), ui_root=ui) as s, serving(echo_app(), [sock]):
        await with_echo(s, sock)
        async with aiohttp.ClientSession() as http:
            got = await http.get(f"{s.public}/apps/email/entry.js")
            text = await got.text()
        assert got.status == 200 and "hub" in text and "from the app" not in text
        assert (await call("GET", f"{s.public}/apps/email/other.js"))[0] == 404
        assert (await call("POST", f"{s.public}/apps/email/entry.js"))[0] in (404, 405)
