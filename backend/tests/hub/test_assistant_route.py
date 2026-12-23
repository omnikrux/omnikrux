"""The hub lets the Assistant read and plan in another app for one signed-in person, and nothing
else (spec D20): `/internal/assistant/{app}/{path}`."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from yarl import URL

from omnikrux.hub.people.credentials import digest
from omnikrux.joinkey import HEADER
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import Grant, Identity, can
from tests.hub.split import KEYS, bind, serving
from tests.hub.split import split as split_hub
from tests.hub.test_split import call, heartbeat


def fake_kubernetes() -> tuple[FastAPI, list]:
    seen: list = []
    api = FastAPI()

    @api.get("/api/kubernetes/{rest:path}")
    async def read(rest: str, request: Request):
        seen.append(("GET", request.url.path, request.url.query, request.headers))
        if rest == "huge":
            return {"blob": "x" * 5_000_000}
        if rest == "boom":
            return PlainTextResponse("Internal Server Error", status_code=500)
        return {"read": rest}

    @api.post("/api/actions/plan")
    async def plan(request: Request):
        seen.append(("POST", request.url.path, await request.json(), request.headers))
        return {"plan_id": "p1"}

    return api, seen


async def signed_in(s, *grants: Grant) -> tuple[Identity, str, str]:
    """A person with a session: what the Assistant was told about them, and the session key."""
    people = s.hub.state.people
    user = await people.sso_user("https://idp.example", "u1", "ana@example.com", "Ana", [])
    for grant in grants:
        await people.add_grant("user", user.id, grant)
    key = digest(await people.start_session(user.id, "sso"))
    told = await people.session_by_key(key)
    ref = people.ref_of(("session", key))
    return replace(told.for_app("assistant"), ref=ref), key, user.id


def ask(s, method: str, path: str, told: Identity | None, *, key: str | None = None, **kwargs):
    headers = {HEADER: key or KEYS["assistant"]}
    if told is not None:
        headers[IDENTITY_HEADER] = told.encode()
    url = URL(f"{s.internal}/internal/assistant/{path}", encoded=True)
    return call(method, url, headers=headers, **kwargs)


async def started(s, sock) -> None:
    base = f"http://127.0.0.1:{sock.getsockname()[1]}"
    beat = heartbeat("kubernetes", base, prefixes=["/api/kubernetes", "/api/actions"])
    status, _ = await call(
        "POST",
        f"{s.internal}/internal/apps/heartbeat",
        json=beat,
        headers={HEADER: KEYS["kubernetes"]},
    )
    assert status == 200


async def test_reads_and_plans_as_the_assistant_for_the_person(tmp_path):
    api, seen = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await started(s, sock)
        told, _, user_id = await signed_in(
            s, Grant("operator", "kubernetes"), Grant("viewer", "email")
        )
        assert await ask(s, "GET", "kubernetes/kubernetes/pods/my%20pod?n=1", told) == (
            200,
            {"read": "pods/my pod"},
        )
        plan = {"action": "restart", "origin": {"assistant_proposal": "p-1"}}
        assert await ask(s, "POST", "kubernetes/actions/plan", told, json=plan) == (
            200,
            {"plan_id": "p1"},
        )
        (_, path, query, got), (_, _, body, _) = seen
        assert (path, query, body) == ("/api/kubernetes/pods/my pod", "n=1", plan)
        acting = Identity.decode(got[IDENTITY_HEADER])
        assert acting.kind == "assistant"
        assert acting.actor.startswith("assistant:") and acting.actor != told.actor
        assert acting.person == user_id
        assert acting.grants == (Grant("operator", "kubernetes"),)  # that app's, from the hub
        people = s.hub.state.people
        assert acting.credential is None
        # the ref it carries proves the Assistant only: it never opens as the person
        assert acting.ref and await people.by_ref(acting.ref) is None
        assert (await people.by_assistant_ref(acting.ref)).id == user_id
        assert got[HEADER] == KEYS["kubernetes"]  # the app's own key


async def test_a_huge_answer_is_not_read_whole(tmp_path):
    api, _ = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await started(s, sock)
        told, _, _ = await signed_in(s, Grant("viewer", "kubernetes"))
        status, body = await ask(s, "GET", "kubernetes/kubernetes/huge", told)
        assert (status, body["detail"]["code"]) == (413, "answer_too_large")


async def test_grants_are_read_now_not_at_turn_start(tmp_path):
    api, seen = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await started(s, sock)
        people = s.hub.state.people
        told, _, _ = await signed_in(s, Grant("operator", "kubernetes"))
        told = replace(told, grants=(Grant("admin", "kubernetes"),))  # claims more
        (grant,) = [g for g in await people.grants() if g["app"] == "kubernetes"]
        await people.remove_grant(grant["id"])
        assert (await ask(s, "GET", "kubernetes/kubernetes/pods", told))[0] == 200
        assert Identity.decode(seen[0][3][IDENTITY_HEADER]).grants == ()


async def test_signed_out_or_unknown_people_are_refused(tmp_path):
    api, seen = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await started(s, sock)
        told, key, _ = await signed_in(s, Grant("operator", "kubernetes"))
        for bad in (None, replace(told, ref=None)):
            status, body = await ask(s, "GET", "kubernetes/kubernetes/pods", bad)
            assert (status, body["detail"]["code"]) == (400, "bad_identity")
        forged = replace(told, ref="not-a-ref")
        other = replace(told, id="someone-else")
        for bad in (forged, other):
            status, body = await ask(s, "GET", "kubernetes/kubernetes/pods", bad)
            assert (status, body["detail"]["code"]) == (401, "signed_out")
        await s.hub.state.people.end_session(key)
        status, body = await ask(s, "GET", "kubernetes/kubernetes/pods", told)
        assert (status, body["detail"]["code"]) == (401, "signed_out")
        assert seen == []


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "kubernetes/actions/p1/apply"),
        ("POST", "kubernetes/actions/requests/r1/approve"),
        ("POST", "kubernetes/actions/jobs/j1/cancel"),
        ("POST", "kubernetes/actions/create-review"),
        ("DELETE", "kubernetes/actions/p1"),
        ("PUT", "kubernetes/actions/plan"),
        ("PATCH", "kubernetes/kubernetes/pods"),
    ],
)
async def test_only_reads_and_plans(tmp_path, method, path):
    api, seen = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await started(s, sock)
        told, _, _ = await signed_in(s, Grant("admin", "kubernetes"))
        status, body = await ask(s, method, path, told, json={})
        assert (status, body["detail"]["code"]) == (403, "assistant_not_allowed")
        assert seen == []


async def test_path_and_app_refusals(tmp_path):
    api, seen = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        told, _, _ = await signed_in(s, Grant("admin", "kubernetes"))
        status, body = await ask(s, "GET", "kubernetes/kubernetes/pods", told)
        assert (status, body["detail"]["code"]) == (404, "app_not_installed")
        await started(s, sock)
        for path in (
            "kubernetes/kubernetes/%2e%2e/apps",
            "kubernetes/kubernetes/a%2Fb",
            "kubernetes/kubernetes/a%5Cb",
            "kubernetes/kubernetes/",
            "kubernetes/kubernetes//pods",
            "hub/apps",
            "assistant/assistant/chat",
        ):
            status, body = await ask(s, "GET", path, told)
            assert (status, body["detail"]["code"]) == (400, "bad_relay_path"), path
        # a path another app owns, asked of this one
        status, body = await ask(s, "GET", "kubernetes/monitoring/alerts", told)
        assert (status, body["detail"]["code"]) == (403, "assistant_not_allowed")
        status, body = await ask(s, "POST", "kubernetes/actions/plan", told, data="not json")
        assert (status, body["detail"]["code"]) == (400, "bad_relay_body")
        assert seen == []


async def test_only_the_assistant_calls_this_way(tmp_path):
    api, seen = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await started(s, sock)
        told, _, _ = await signed_in(s, Grant("admin", "kubernetes"))
        status, body = await ask(s, "GET", "kubernetes/kubernetes/pods", told, key=KEYS["email"])
        assert (status, body["detail"]["code"]) == (403, "assistant_not_allowed")
        status, _ = await ask(s, "GET", "kubernetes/kubernetes/pods", told, key="x" * 40)
        assert status == 401
        assert seen == []


async def test_the_proxy_hands_the_assistant_a_ref(tmp_path):
    """The Assistant gets the sealed ref with each call from the browser, so it can act for that
    person; other apps (bar Kubernetes and Compliance) never see one."""
    api, got = FastAPI(), []

    @api.get("/api/assistant/hello")
    async def hello(request: Request):
        got.append(Identity.decode(request.headers[IDENTITY_HEADER]))
        return {}

    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        status, _ = await call(
            "POST",
            f"{s.internal}/internal/apps/heartbeat",
            json=heartbeat("assistant", base),
            headers={HEADER: KEYS["assistant"]},
        )
        assert status == 200
        assert (await call("GET", f"{s.public}/api/assistant/hello"))[0] == 200
        (told,) = got
        assert told.ref and await s.hub.state.people.by_ref(told.ref) is not None


async def test_a_token_acts_for_its_maker_with_no_more_than_they_hold(tmp_path):
    """MCP (D30): an agent's token reaches apps as its maker, cut back to what they hold now."""
    api, seen = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await started(s, sock)
        people = s.hub.state.people
        _, _, user_id = await signed_in(
            s, Grant("operator", "kubernetes"), Grant("operator", "assistant")
        )
        _, made = await people.create_token(
            "laptop agent",
            Identity("user", user_id, "Ana", "Ana", "sso"),
            datetime.now(UTC) + timedelta(days=1),
            [Grant("admin", "kubernetes"), Grant("viewer", "assistant")],
        )
        token = await people.token_by_id(made["id"])
        told = replace(token.for_app("assistant"), ref=people.ref_of(("token", made["id"])))
        assert (await ask(s, "GET", "kubernetes/kubernetes/pods", told))[0] == 200
        acting = Identity.decode(seen[0][3][IDENTITY_HEADER])
        assert acting.kind == "assistant" and acting.person == user_id
        assert acting.grants == ()  # admin is more than the maker holds: not kept
        await people.revoke_token(made["id"])
        status, body = await ask(s, "GET", "kubernetes/kubernetes/pods", told)
        assert (status, body["detail"]["code"]) == (401, "signed_out")


async def test_a_personal_agent_reads_each_app_as_its_maker_at_the_tokens_role(tmp_path):
    """X101 ai-R2: a token made for the Assistant alone reads in every app its maker holds now,
    never above the token's role; a role the maker loses is gone at once, and it never writes."""
    apps = ("kubernetes", "monitoring", "email", "calendar")
    seen: list = []
    api = FastAPI()

    @api.get("/api/{app}/{rest:path}")
    async def read(app: str, rest: str, request: Request):
        seen.append((app, Identity.decode(request.headers[IDENTITY_HEADER]).grants))
        return {"read": rest}

    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        for app in apps:
            beat = heartbeat(app, base)
            headers = {HEADER: KEYS[app]}
            url = f"{s.internal}/internal/apps/heartbeat"
            assert (await call("POST", url, json=beat, headers=headers))[0] == 200
        people = s.hub.state.people
        _, _, user_id = await signed_in(
            s,
            Grant("admin", "kubernetes", cluster="c1"),
            Grant("auditor", "monitoring"),
            Grant("operator", "email"),
            Grant("member", "calendar"),
            Grant("operator", "assistant"),
        )
        _, made = await people.create_token(
            "laptop agent",
            Identity("user", user_id, "Ana", "Ana", "sso"),
            datetime.now(UTC) + timedelta(days=1),
            [Grant("viewer", "assistant")],
        )
        token = await people.token_by_id(made["id"])
        assert token.grants == (Grant("viewer", "assistant"),)  # on its own it reaches no app
        told = replace(token.for_app("assistant"), ref=people.ref_of(("token", made["id"])))
        for app in apps:
            assert await ask(s, "GET", f"{app}/{app}/things", told) == (200, {"read": "things"})
        assert dict(seen) == {
            "kubernetes": (Grant("viewer", "kubernetes", cluster="c1"),),
            "monitoring": (Grant("viewer", "monitoring"),),
            "email": (Grant("viewer", "email"),),
            "calendar": (Grant("member", "calendar"),),
        }
        # an Operator token reads and plans with its maker's grants as they are, Admin included
        _, made = await people.create_token(
            "desk agent",
            Identity("user", user_id, "Ana", "Ana", "sso"),
            datetime.now(UTC) + timedelta(days=1),
            [Grant("operator", "assistant")],
        )
        token = await people.token_by_id(made["id"])
        operator = replace(token.for_app("assistant"), ref=people.ref_of(("token", made["id"])))
        seen.clear()
        for app in apps:
            assert (await ask(s, "GET", f"{app}/{app}/things", operator))[0] == 200
        assert dict(seen) == {
            "kubernetes": (Grant("admin", "kubernetes", cluster="c1"),),
            "monitoring": (Grant("auditor", "monitoring"),),
            "email": (Grant("operator", "email"),),
            "calendar": (Grant("member", "calendar"),),
        }
        (grant,) = [g for g in await people.grants() if g["app"] == "email"]
        await people.remove_grant(grant["id"])
        seen.clear()
        assert (await ask(s, "GET", "email/email/things", told))[0] == 200
        assert seen == [("email", ())]  # the maker lost it: the app sees no grant
        status, body = await ask(s, "POST", "email/email/send", told, json={})
        assert (status, body["detail"]["code"]) == (403, "assistant_not_allowed")


async def test_app_500_text_is_an_error_not_unreachable(tmp_path):
    api, _ = fake_kubernetes()
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await started(s, sock)
        told, _, _ = await signed_in(s, Grant("viewer", "kubernetes"))
        status, body = await ask(s, "GET", "kubernetes/kubernetes/boom", told)
        assert (status, body["detail"]["code"]) == (500, "app_error")


def test_relay_waits_longer_than_an_app_search():
    from omnikrux.assistant.packs import HUB_SECONDS
    from omnikrux.email.router import SEARCH_LIMIT
    from omnikrux.hub.internal import ASSISTANT_SECONDS

    assert SEARCH_LIMIT < ASSISTANT_SECONDS < HUB_SECONDS


async def test_an_admins_operator_connection_plans_admin_things_and_no_other_does(tmp_path):
    """X172 point 9: an Operator connection plans with its maker's grants as they are now, Admin
    included; a Viewer connection stays a viewer, and a lost Admin is refused at once."""
    api = FastAPI()

    @api.post("/api/monitoring/setup/plan")
    async def setup(request: Request):
        who = Identity.decode(request.headers[IDENTITY_HEADER])
        if not can(who, "monitoring", "admin"):  # as Monitoring's own route checks it
            return JSONResponse({"detail": "You need Admin on Monitoring."}, status_code=403)
        return {"title": "Set up Checkout"}

    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        beat = heartbeat("monitoring", f"http://127.0.0.1:{sock.getsockname()[1]}")
        url = f"{s.internal}/internal/apps/heartbeat"
        assert (await call("POST", url, json=beat, headers={HEADER: KEYS["monitoring"]}))[0] == 200
        people = s.hub.state.people
        _, _, user_id = await signed_in(
            s, Grant("admin", "monitoring"), Grant("operator", "assistant")
        )
        maker = Identity("user", user_id, "Ana", "Ana", "sso")
        connections = {}
        for role in ("operator", "viewer"):
            _, made = await people.create_token(
                f"{role} agent", maker, datetime.now(UTC) + timedelta(days=1),
                [Grant(role, "assistant")],
            )  # fmt: skip
            token = await people.token_by_id(made["id"])
            connections[role] = replace(
                token.for_app("assistant"), ref=people.ref_of(("token", made["id"]))
            )
        plan = "monitoring/monitoring/setup/plan"
        assert await ask(s, "POST", plan, connections["operator"], json={}) == (
            200,
            {"title": "Set up Checkout"},
        )
        assert (await ask(s, "POST", plan, connections["viewer"], json={}))[0] == 403
        # still only reads and plans
        status, body = await ask(s, "POST", "monitoring/monitoring/setup", connections["operator"],
                                 json={})  # fmt: skip
        assert (status, body["detail"]["code"]) == (403, "assistant_not_allowed")
        # the maker is an Operator now: the same connection is refused at its next call
        (admin,) = [g for g in await people.grants() if g["app"] == "monitoring"]
        await people.remove_grant(admin["id"])
        await people.add_grant("user", user_id, Grant("operator", "monitoring"))
        assert (await ask(s, "POST", plan, connections["operator"], json={}))[0] == 403
