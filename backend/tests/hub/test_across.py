"""X71: the hub asks every app that shares a topic, for one person, and says which apps did not
answer instead of showing them as having nothing."""

import asyncio

from fastapi import FastAPI, Request

from omnikrux.appkit import secure_app
from omnikrux.config import Settings
from omnikrux.hub import across
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.security.identity import Grant, identity_of
from tests.hub.split import KEYS, bind, serving, split
from tests.hub.test_split import call, heartbeat

ITEM = {
    "id": "a1",
    "severity": "warning",
    "label": "Alert",
    "title": "Disk almost full",
    "detail": None,
    "link": "#/monitoring/alerts/r1",
    "at": "2026-12-17T09:00:00Z",
}


def fake_app(app_id: str, answer) -> FastAPI:
    """An app whose attention answer is `answer` (a dict, an int status, or "slow")."""
    app = FastAPI()
    secure_app(app, Settings(join_key=KEYS[app_id], in_container=False))
    app.state.seen = []

    @app.get("/internal/hub/{topic}")
    async def share(topic: str, request: Request):
        identity = identity_of(request)
        app.state.seen.append(
            {"grants": [g.app for g in identity.grants], "query": dict(request.query_params)}
        )
        if answer == "slow":
            await asyncio.sleep(across.ASK_SECONDS + 1)
        if isinstance(answer, int):
            from fastapi import HTTPException

            raise HTTPException(answer)
        return answer

    return app


async def register(s, app_id: str, sock) -> None:
    prefixes = ["/api/port-forwards"] if app_id == "kubernetes" else [f"/api/{app_id}"]
    beat = heartbeat(app_id, f"http://127.0.0.1:{sock.getsockname()[1]}", prefixes=prefixes)
    status, body = await call(
        "POST",
        f"{s.internal}/internal/apps/heartbeat",
        json=beat,
        headers={"x-omnikrux-join-key": KEYS[app_id]},
    )
    assert status == 200, body


def by_id(body) -> dict:
    return {a["id"]: a for a in body["apps"]}


async def test_answers_gaps_and_bad_answers_are_each_said(tmp_path, monkeypatch):
    monkeypatch.setattr(across, "ASK_SECONDS", 1)
    answers = {
        "monitoring": {"items": [ITEM], "partial": [{"name": "eu-1", "why": "Not reachable."}]},
        "infra": 404,
        "email": 404,  # an older Email without the attention route
        "secops": {"items": [ITEM | {"link": "javascript:alert(1)"}]},
        "compliance": {"items": [ITEM | {"secret": "x"}]},
        "kubernetes": "slow",
    }
    async with split(tmp_path, apps=()) as s:
        socks = {a: bind() for a in answers}
        servers = [serving(fake_app(a, answers[a]), [socks[a]]) for a in answers]
        for server in servers:
            await server.__aenter__()
        try:
            for app_id, sock in socks.items():
                await register(s, app_id, sock)
            status, body = await call("GET", f"{s.public}/api/hub/across/attention")
        finally:
            for server in servers:
                await server.__aexit__(None, None, None)
    assert status == 200, body
    assert body["read_at"].endswith("Z")
    apps = by_id(body)
    assert apps["monitoring"]["state"] == "answered"
    assert apps["monitoring"]["items"][0]["title"] == "Disk almost full"
    assert apps["monitoring"]["partial"] == [{"name": "eu-1", "why": "Not reachable."}]
    assert apps["infra"]["state"] == "not_answered"
    assert "does not share this yet" in apps["infra"]["why"]
    assert apps["email"]["state"] == "not_answered" and apps["email"]["items"] == []
    assert apps["secops"]["state"] == "failed" and apps["secops"]["items"] == []
    assert apps["compliance"]["state"] == "failed"
    assert apps["kubernetes"]["state"] == "not_answered"
    assert "too long" in apps["kubernetes"]["why"]


async def test_only_apps_the_person_uses_are_asked_with_only_their_grants(tmp_path):
    async with split(tmp_path, apps=()) as s:
        socks = {a: bind() for a in ("monitoring", "infra", "calendar")}
        made = {a: fake_app(a, {"items": []}) for a in socks}
        servers = [serving(made[a], [socks[a]]) for a in socks]
        for server in servers:
            await server.__aenter__()
        try:
            for app_id, sock in socks.items():
                await register(s, app_id, sock)
            people = s.hub.state.people
            user = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
            await people.add_grant("user", user.id, Grant("viewer", "monitoring"))
            await people.add_grant("user", user.id, Grant("viewer", "calendar"))
            cookie = {"Cookie": f"{SESSION_COOKIE}={await people.start_session(user.id, 'sso')}"}
            status, body = await call("GET", f"{s.public}/api/hub/across/attention", headers=cookie)
            assert status == 200, body
            assert set(by_id(body)) == {"monitoring", "calendar"}  # infra: no grant
            assert made["monitoring"].state.seen == [
                {"grants": ["monitoring"], "query": {"owners": "1"}}
            ]
            assert made["infra"].state.seen == []

            status, body = await call(
                "GET",
                f"{s.public}/api/hub/across/agenda",
                params={"start": "2026-12-17T00:00:00+01:00", "end": "2026-12-18T00:00:00+01:00"},
                headers=cookie,
            )
            assert status == 200, body
            assert list(by_id(body)) == ["calendar"]
            assert made["calendar"].state.seen[1]["query"] == {
                "start": "2026-12-17T00:00:00+01:00",
                "end": "2026-12-18T00:00:00+01:00",
            }
        finally:
            for server in servers:
                await server.__aexit__(None, None, None)


async def test_an_app_that_stopped_is_not_answered_and_bad_ranges_are_refused(tmp_path):
    async with split(tmp_path, apps=()) as s:
        sock = bind()
        async with serving(fake_app("monitoring", {"items": [ITEM]}), [sock]):
            await register(s, "monitoring", sock)
        # The app is gone; its last heartbeat still says running, so the call itself fails.
        status, body = await call("GET", f"{s.public}/api/hub/across/attention")
        assert status == 200, body
        assert by_id(body)["monitoring"]["state"] == "not_answered"

        for start, end in (
            ("2026-12-17T00:00:00Z", "2026-12-17T00:00:00Z"),
            ("2026-12-17T00:00:00Z", "2026-12-27T00:00:00Z"),
        ):
            status, body = await call(
                "GET", f"{s.public}/api/hub/across/agenda", params={"start": start, "end": end}
            )
            assert status == 400, body
        status, _ = await call(
            "GET",
            f"{s.public}/api/hub/across/agenda",
            params={"start": "2026-12-17T00:00:00", "end": "2026-12-18T00:00:00"},
        )
        assert status == 422  # a time without a zone is refused


async def test_search_asks_search_apps_with_the_trimmed_query_and_refuses_more_than_20(tmp_path):
    hit = {
        "id": "c1",
        "title": "prod-eu-1",
        "detail": None,
        "link": "#kind=pods",
        "group": "Clusters",
    }
    async with split(tmp_path, apps=()) as s:
        socks = {"kubernetes": bind(), "calendar": bind()}
        answers = {"kubernetes": {"items": [hit]}, "calendar": {"items": [hit] * 21}}
        servers = [serving(fake_app(a, answers[a]), [socks[a]]) for a in socks]
        for server in servers:
            await server.__aenter__()
        try:
            for app_id, sock in socks.items():
                await register(s, app_id, sock)
            status, body = await call(
                "GET", f"{s.public}/api/hub/across/search", params={"q": " prod "}
            )
            bad, _ = await call("GET", f"{s.public}/api/hub/across/search", params={"q": "  "})
        finally:
            for server in servers:
                await server.__aexit__(None, None, None)
    assert status == 200, body
    assert by_id(body)["kubernetes"]["items"][0]["group"] == "Clusters"
    assert by_id(body)["calendar"]["state"] == "failed"  # 21 items do not fit the model
    assert bad == 400


async def test_related_leaves_out_the_asking_app_and_refuses_an_unnamed_object(tmp_path):
    item = {"id": "d1", "title": "Pods", "link": "#/monitoring/dashboard/d1", "group": "Dashboards"}
    async with split(tmp_path, apps=()) as s:
        socks = {a: bind() for a in ("monitoring", "secops")}
        made = {a: fake_app(a, {"items": [item]}) for a in socks}
        servers = [serving(made[a], [socks[a]]) for a in socks]
        for server in servers:
            await server.__aenter__()
        try:
            for app_id, sock in socks.items():
                await register(s, app_id, sock)
            url = f"{s.public}/api/hub/across/related"
            status, body = await call(
                "GET",
                url,
                params={
                    "kind": "cloud_resource",
                    "account": "a1",
                    "resource": "arn:x",
                    "from": "secops",
                    "junk": "1",
                },
            )
            assert status == 200, body
            assert list(by_id(body)) == ["monitoring"]
            assert by_id(body)["monitoring"]["items"][0]["group"] == "Dashboards"
            assert made["monitoring"].state.seen[0]["query"] == {
                "kind": "cloud_resource",
                "account": "a1",
                "resource": "arn:x",
            }
            for bad in ({"kind": "workload", "cluster": "c1"}, {"kind": "nope"}, {}):
                status, body = await call("GET", url, params=bad)
                assert status == 400, body
        finally:
            for server in servers:
                await server.__aexit__(None, None, None)


WORK = {
    "id": "task:t1",
    "app": "compliance",
    "title": "Rotate the key",
    "detail": None,
    "due": "2026-12-30",
    "state": "open",
    "owner": {"id": "u1", "name": "Ana"},
    "mine": True,
    "link": "#/compliance/task/t1",
}


async def test_work_asks_only_the_apps_the_person_uses_and_names_one_that_is_down(tmp_path):
    async with split(tmp_path, apps=()) as s:
        socks = {a: bind() for a in ("compliance", "secops")}
        made = {
            "compliance": fake_app("compliance", {"items": [WORK]}),
            "secops": fake_app("secops", 503),
        }
        servers = [serving(made[a], [socks[a]]) for a in socks]
        for server in servers:
            await server.__aenter__()
        try:
            for app_id, sock in socks.items():
                await register(s, app_id, sock)
            people = s.hub.state.people
            user = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
            await people.add_grant("user", user.id, Grant("member", "compliance"))
            cookie = {"Cookie": f"{SESSION_COOKIE}={await people.start_session(user.id, 'sso')}"}
            status, body = await call("GET", f"{s.public}/api/hub/across/work", headers=cookie)
            assert status == 200, body
            assert list(by_id(body)) == ["compliance"]  # no Security grant: Security is never asked
            assert by_id(body)["compliance"]["items"][0]["link"] == "#/compliance/task/t1"
            assert made["secops"].state.seen == []
            await people.add_grant("user", user.id, Grant("viewer", "secops"))
            status, body = await call("GET", f"{s.public}/api/hub/across/work", headers=cookie)
            assert by_id(body)["secops"]["state"] == "failed"
            assert by_id(body)["compliance"]["state"] == "answered"
        finally:
            for server in servers:
                await server.__aexit__(None, None, None)
