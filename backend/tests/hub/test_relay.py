"""The hub relays one app's internal call to another app, and nothing else."""

from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from yarl import URL

from omnikrux.hub.people.store import digest
from omnikrux.joinkey import HEADER
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import Grant, Identity
from tests.hub.split import KEYS, bind, serving
from tests.hub.split import split as split_hub
from tests.hub.test_split import call, heartbeat


def fake_calendar() -> tuple[FastAPI, list]:
    seen: list = []
    api = FastAPI()

    @api.post("/internal/invites")
    async def invites(request: Request):
        seen.append((await request.json(), request.headers.get(HEADER)))
        return JSONResponse({"event_id": "e1"}, status_code=201)

    @api.get("/internal/invites/ready")
    async def ready():
        return {"calendar_name": None}

    @api.post("/internal/invites/cancel")
    async def cancel():
        return JSONResponse({"detail": {"code": "x", "message": "no"}}, status_code=404)

    @api.post("/internal/invites/garbage")
    async def garbage():
        return PlainTextResponse("Internal Server Error", status_code=500)

    @api.post("/internal/accounts/forget")
    async def forget():
        return {"forgotten": True}

    return api, seen


async def register(s, app_id: str, base: str) -> None:
    status, _ = await call(
        "POST",
        f"{s.internal}/internal/apps/heartbeat",
        json=heartbeat(app_id, base),
        headers={HEADER: KEYS[app_id]},
    )
    assert status == 200


def relay(s, path: str, **kwargs):
    return call(
        "POST",
        URL(f"{s.internal}/internal/relay/{path}", encoded=True),
        headers={HEADER: KEYS["email"]},  # Email asks Calendar
        **kwargs,
    )


async def test_relay_forwards_status_body_and_key(tmp_path):
    api, seen = fake_calendar()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await register(s, "calendar", f"http://127.0.0.1:{sock.getsockname()[1]}")
        assert await relay(s, "calendar/invites", json={"ics": "x"}) == (201, {"event_id": "e1"})
        assert seen == [({"ics": "x"}, KEYS["calendar"])]  # Calendar's own key
        status, body = await call(
            "GET",
            f"{s.internal}/internal/relay/calendar/invites/ready",
            headers={HEADER: KEYS["email"]},
        )
        assert (status, body) == (200, {"calendar_name": None})
        status, body = await relay(s, "calendar/invites/cancel", json={"uid": "u"})
        assert (status, body["detail"]["code"]) == (404, "x")  # the app's own answer, as it is


async def test_relay_refusals(tmp_path):
    async with split_hub(tmp_path, apps=()) as s:
        status, body = await relay(s, "calendar/invites", json={})
        assert (status, body["detail"]["code"]) == (404, "app_not_installed")
        await register(s, "calendar", "http://127.0.0.1:1")  # nothing listens there
        status, body = await relay(s, "calendar/invites", json={})
        assert (status, body["detail"]["code"]) == (503, "app_not_responding")
        s.hub.state.directory.get("calendar").last_answer_at -= timedelta(minutes=5)
        status, body = await relay(s, "calendar/invites", json={})
        assert (status, body["detail"]["code"]) == (503, "app_not_responding")
        for path in ("calendar/%2e%2e/apps/heartbeat", "hub/apps/heartbeat", "calendar/a%2F..%2Fb"):
            status, body = await relay(s, path, json={})
            assert (status, body["detail"]["code"]) == (400, "bad_relay_path"), path


async def test_relay_needs_the_join_key(tmp_path):
    async with split_hub(tmp_path, apps=()) as s:
        status, _ = await call("POST", f"{s.internal}/internal/relay/calendar/invites", json={})
        assert status == 401


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
async def test_relay_only_get_and_post(tmp_path, method):
    async with split_hub(tmp_path, apps=()) as s:
        status, _ = await call(
            method, f"{s.internal}/internal/relay/calendar/invites", headers={HEADER: KEYS["email"]}
        )
        assert status == 405


async def test_relay_reaches_only_what_an_app_offers_and_survives_bad_answers(tmp_path):
    api, _ = fake_calendar()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await register(s, "calendar", f"http://127.0.0.1:{sock.getsockname()[1]}")
        status, body = await relay(s, "calendar/accounts/forget", json={})  # a hub-only route
        assert (status, body["detail"]["code"]) == (400, "bad_relay_path")
        status, body = await relay(s, "calendar/invites", data="not json")
        assert (status, body["detail"]["code"]) == (400, "bad_relay_body")
        status, body = await relay(s, "calendar/invites/garbage", json={})  # answers with text
        assert (status, body["detail"]["code"]) == (503, "app_not_responding")
        status, body = await relay(s, "calendar/invites", data="x" * 1_500_001)
        assert (status, body["detail"]["code"]) == (413, "relay_too_large")


async def test_relay_passes_the_person_along(tmp_path):
    api, got = FastAPI(), []

    @api.post("/internal/invites")
    async def invites(request: Request):
        got.append(request.headers.get(IDENTITY_HEADER))
        return JSONResponse({}, status_code=201)

    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        people = s.hub.state.people
        user = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
        await people.add_grant("user", user.id, Grant("operator", "email"))
        await people.add_grant("user", user.id, Grant("viewer", "calendar"))
        # what Email was told: only its own grants
        secret = await people.start_session(user.id, "sso")
        told = Identity(
            "user",
            user.id,
            "Ana",
            "ana@example.com",
            "break_glass",
            (Grant("admin", "email"),),
            ref=people.ref_of(("session", digest(secret))),
        )
        await register(s, "calendar", f"http://127.0.0.1:{sock.getsockname()[1]}")
        url = URL(f"{s.internal}/internal/relay/calendar/invites", encoded=True)
        sent = {HEADER: KEYS["email"], IDENTITY_HEADER: told.encode()}
        assert (await call("POST", url, json={}, headers=sent))[0] == 201
        assert (await call("POST", url, json={}, headers={HEADER: KEYS["email"]}))[0] == 201
        # Calendar hears the person's own Calendar grants, from the hub's records, not Email's word
        assert Identity.decode(got[0]).grants == (Grant("viewer", "calendar"),)
        assert Identity.decode(got[0]).method == "sso"  # the session's, not the header's
        assert got[1] is None  # background work: no person
        gone = Identity("user", "u-gone", "Gone", "gone", "sso", ())
        for bad in ("not-an-identity", gone.encode()):
            headers = {HEADER: KEYS["email"], IDENTITY_HEADER: bad}
            status, body = await call("POST", url, json={}, headers=headers)
            assert (status, body["detail"]["code"]) == (400, "bad_identity")
        assert len(got) == 2


async def test_relay_lets_only_the_named_caller_through(tmp_path):
    """Compliance reads the cluster and Cloud security summaries; no other app may, and
    Compliance reaches nothing else of theirs."""
    api, hits = FastAPI(), []

    @api.get("/internal/security/{cluster}")
    async def security(cluster: str):
        hits.append(cluster)
        return {"cluster": cluster}

    @api.get("/internal/access/{cluster}")
    async def access(cluster: str):
        hits.append(f"access {cluster}")
        return {"bindings": cluster}

    @api.get("/internal/posture/{cluster}/{page}")
    async def posture(cluster: str, page: int):
        return {"posture": cluster, "page": page}

    @api.get("/internal/images/{cluster}/{page}")
    async def images(cluster: str, page: int):
        return {"images": cluster, "page": page}

    @api.get("/internal/evidence")
    async def evidence():
        hits.append("evidence")
        return {"clusters": []}

    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        status, _ = await call(
            "POST",
            f"{s.internal}/internal/apps/heartbeat",
            json=heartbeat(
                "kubernetes", f"http://127.0.0.1:{sock.getsockname()[1]}", prefixes=["/api/watch"]
            ),
            headers={HEADER: KEYS["kubernetes"]},
        )
        assert status == 200

        async def get(path: str, app: str):
            return await call(
                "GET", f"{s.internal}/internal/relay/{path}", headers={HEADER: KEYS[app]}
            )

        assert await get("kubernetes/security/c1", "compliance") == (200, {"cluster": "c1"})
        for app in ("email", "monitoring", "calendar"):
            status, body = await get("kubernetes/security/c1", app)
            assert (status, body["detail"]["code"]) == (403, "relay_not_allowed"), app
            status, body = await get("kubernetes/access/c1", app)
            assert (status, body["detail"]["code"]) == (403, "relay_not_allowed"), app
        assert await get("kubernetes/access/c1", "compliance") == (200, {"bindings": "c1"})
        assert await get("kubernetes/evidence", "compliance") == (200, {"clusters": []})
        # Security's evidence: Compliance only (the app is not installed here, so it is allowed)
        assert (await get("secops/evidence", "compliance"))[1]["detail"][
            "code"
        ] == "app_not_installed"
        for app in ("email", "monitoring", "calendar", "kubernetes"):
            status, body = await get("secops/evidence", app)
            assert (status, body["detail"]["code"]) == (403, "relay_not_allowed"), app
        # running images: Security only
        assert await get("kubernetes/images/c1/1", "secops") == (200, {"images": "c1", "page": 1})
        for app in ("compliance", "email", "monitoring"):
            status, body = await get("kubernetes/images/c1/0", app)
            assert (status, body["detail"]["code"]) == (403, "relay_not_allowed"), app
        # cluster posture: Security only; Security also reads the security and access summaries
        assert await get("kubernetes/posture/c1/2", "secops") == (200, {"posture": "c1", "page": 2})
        for app in ("compliance", "email", "monitoring"):
            status, body = await get("kubernetes/posture/c1/0", app)
            assert (status, body["detail"]["code"]) == (403, "relay_not_allowed"), app
        assert (await get("kubernetes/security/c1", "secops"))[0] == 200
        assert (await get("kubernetes/access/c1", "secops"))[0] == 200
        status, body = await get("kubernetes/evidence", "email")
        assert (status, body["detail"]["code"]) == (403, "relay_not_allowed")
        status, body = await get("kubernetes/clusters", "compliance")
        assert (status, body["detail"]["code"]) == (400, "bad_relay_path")
        # Email still reaches Calendar's invites, and Compliance does not
        status, body = await relay(s, "calendar/invites", json={})
        assert body["detail"]["code"] == "app_not_installed"  # allowed, just not installed
        status, body = await call(
            "POST",
            f"{s.internal}/internal/relay/calendar/invites",
            json={},
            headers={HEADER: KEYS["compliance"]},
        )
        assert (status, body["detail"]["code"]) == (403, "relay_not_allowed")
        assert hits == ["c1", "access c1", "evidence", "c1", "access c1"]


async def test_relay_lets_only_compliance_read_alerting_and_on_call_evidence(tmp_path):
    async with split_hub(tmp_path, apps=()) as s:
        for owner in ("monitoring", "calendar"):
            for app, code in (("compliance", "app_not_installed"), ("email", "relay_not_allowed")):
                _, body = await call(
                    "GET",
                    f"{s.internal}/internal/relay/{owner}/evidence",
                    headers={HEADER: KEYS[app]},
                )
                assert body["detail"]["code"] == code, (owner, app)


def test_cloud_relay_entries_for_security():
    from omnikrux.hub.internal import RELAY_ALLOWED

    infra = RELAY_ALLOWED["infra"]
    assert infra["identity"] == ("secops",)
    assert infra["security"] == ("compliance", "secops")
    assert infra["access"] == ("compliance",) and infra["evidence"] == ("compliance",)


async def test_wazuh_and_machine_relays_are_for_security_alone(tmp_path):
    """Security reaches the Kubernetes Wazuh, Falco and events routes and Cloud's machines,
    agent plans and audit events; no other app does."""
    kube, infra = FastAPI(), FastAPI()

    @kube.get("/internal/falco/{cluster}/state")
    async def falco(cluster: str):
        return {"falco": cluster}

    @kube.post("/internal/events/{cluster}")
    async def events(cluster: str):
        return {"events": cluster}

    @infra.post("/internal/audit-events")
    async def audit_events():
        return {"events": []}

    @kube.get("/internal/wazuh/{cluster}/state")
    async def state(cluster: str):
        return {"cluster": cluster}

    @kube.post("/internal/wazuh/credentials")
    async def credentials():
        return {"read": True}

    @kube.post("/internal/wazuh/find")
    async def found():
        return {"items": []}

    @kube.post("/internal/wazuh/{cluster}/plans/install")
    async def install(cluster: str):
        return {"plan": cluster}

    @infra.get("/internal/machines")
    async def machines():
        return {"machines": []}

    @infra.post("/internal/agents/plan")
    async def agents(request: Request):
        return {"plan": await request.json()}

    k_sock, i_sock = bind(), bind()
    async with (
        split_hub(tmp_path, apps=()) as s,
        serving(kube, [k_sock]),
        serving(infra, [i_sock]),
    ):
        status, _ = await call(
            "POST",
            f"{s.internal}/internal/apps/heartbeat",
            json=heartbeat(
                "kubernetes",
                f"http://127.0.0.1:{k_sock.getsockname()[1]}",
                prefixes=["/api/watch"],
            ),
            headers={HEADER: KEYS["kubernetes"]},
        )
        assert status == 200
        await register(s, "infra", f"http://127.0.0.1:{i_sock.getsockname()[1]}")
        asks = (
            ("GET", "kubernetes/wazuh/c1/state", None, {"cluster": "c1"}),
            ("POST", "kubernetes/wazuh/credentials", {}, {"read": True}),
            ("POST", "kubernetes/wazuh/find", {}, {"items": []}),
            ("POST", "kubernetes/wazuh/c1/plans/install", {}, {"plan": "c1"}),
            ("GET", "infra/machines", None, {"machines": []}),
            ("POST", "infra/agents/plan", {"a": 1}, {"plan": {"a": 1}}),
            ("GET", "kubernetes/falco/c1/state", None, {"falco": "c1"}),
            ("POST", "kubernetes/events/c1", {}, {"events": "c1"}),
            ("POST", "infra/audit-events", {}, {"events": []}),
        )
        for method, path, body, answer in asks:
            url = f"{s.internal}/internal/relay/{path}"
            assert await call(method, url, json=body, headers={HEADER: KEYS["secops"]}) == (
                200,
                answer,
            ), path
            for app in ("compliance", "email", "monitoring"):
                status, got = await call(method, url, json=body, headers={HEADER: KEYS[app]})
                assert (status, got["detail"]["code"]) == (403, "relay_not_allowed"), (path, app)


async def test_relay_keeps_the_assistant_the_assistant(tmp_path):
    # Security plans for the Assistant through Kubernetes: Kubernetes must still see the Assistant
    api, got = FastAPI(), []

    @api.post("/internal/invites")
    async def invites(request: Request):
        got.append(Identity.decode(request.headers[IDENTITY_HEADER]))
        return JSONResponse({}, status_code=201)

    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        people = s.hub.state.people
        user = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
        await people.add_grant("user", user.id, Grant("viewer", "calendar"))
        secret = await people.start_session(user.id, "sso")
        ref = people.assistant_ref(people.ref_of(("session", digest(secret))))
        acting = Identity(
            "assistant", user.id, "Ana", "assistant:ana", "sso", (), owner=user.id, ref=ref
        )
        await register(s, "calendar", f"http://127.0.0.1:{sock.getsockname()[1]}")
        url = URL(f"{s.internal}/internal/relay/calendar/invites", encoded=True)
        sent = {HEADER: KEYS["email"], IDENTITY_HEADER: acting.encode()}
        assert (await call("POST", url, json={}, headers=sent))[0] == 201
        # an app that only claims the Assistant kind, or hands back a person's own ref, is refused
        for fake in (
            replace(acting, ref=None),
            replace(acting, ref=people.ref_of(("session", "x"))),
        ):
            sent = {HEADER: KEYS["email"], IDENTITY_HEADER: fake.encode()}
            assert (await call("POST", url, json={}, headers=sent))[0] in (400, 401)
        (heard,) = got
        assert (heard.kind, heard.person) == ("assistant", user.id)
        assert heard.actor.startswith("assistant:") and heard.grants == (
            Grant("viewer", "calendar"),
        )


async def test_relay_person_needs_their_ref(tmp_path):
    api = FastAPI()
    told: list = []

    @api.post("/internal/invites")
    async def invites(request: Request):
        told.append(Identity.decode(request.headers[IDENTITY_HEADER]))
        return JSONResponse({}, status_code=201)

    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        people = s.hub.state.people
        ana = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
        bob = await people.sso_user("https://idp.example", "u2", "bob@example.com", "Bob", [])
        secret = await people.start_session(bob.id, "sso")
        await register(s, "calendar", f"http://127.0.0.1:{sock.getsockname()[1]}")
        url = URL(f"{s.internal}/internal/relay/calendar/invites", encoded=True)

        async def ask(ref):
            who = Identity("user", ana.id, "Ana", "ana", "break_glass", (), ref=ref)
            return await call(
                "POST",
                url,
                json={},
                headers={HEADER: KEYS["email"], IDENTITY_HEADER: who.encode()},
            )

        status, body = await ask(None)
        assert (status, body["detail"]["code"]) == (400, "bad_identity")
        status, body = await ask(people.ref_of(("session", digest(secret))))  # Bob's ref
        assert (status, body["detail"]["code"]) == (401, "signed_out")
        mine = people.ref_of(("session", digest(await people.start_session(ana.id, "sso"))))
        assert (await ask(mine))[0] == 201
        assert [who.ref for who in told] == [mine]  # what an unlock is asked by


def test_quiet_windows_travel_only_between_monitoring_and_calendar():
    from omnikrux.hub.internal import RELAY_ALLOWED

    assert RELAY_ALLOWED["calendar"]["windows"] == ("monitoring",)
    assert RELAY_ALLOWED["monitoring"]["quiet"] == ("calendar",)


def test_certificate_dates_travel_only_from_monitoring_to_calendar():
    from omnikrux.hub.internal import RELAY_ALLOWED

    assert RELAY_ALLOWED["calendar"]["managed-dates"] == ("monitoring",)
