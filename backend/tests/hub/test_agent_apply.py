"""X172: a person's own agent applies its draft without the click once that person turned the
connection's switch off. The hub reads the draft, the pack and the switch itself, and writes
through the app's own route as the token; every other case waits for the click."""

import asyncio
import copy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from omnikrux.hub import agent_apply
from omnikrux.joinkey import HEADER
from omnikrux.kubernetes.assistant_pack import PACK as KUBERNETES
from omnikrux.monitoring.assistant_pack import PACK
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import Grant, Identity
from tests.hub.split import KEYS, bind, serving
from tests.hub.split import split as split_hub
from tests.hub.test_assistant_route import signed_in
from tests.hub.test_split import call, heartbeat

DELETE = {
    "kind": "silence_delete",
    "description": "Remove a silence.",
    "args_schema": {
        "type": "object",
        "properties": {"id": {"type": "string"}},
        "required": ["id"],
        "additionalProperties": False,
    },
    "plan": {"method": "POST", "path": "/api/monitoring/alerts/silences/{id}/delete/plan"},
    "apply": {"method": "DELETE", "path": "/api/monitoring/alerts/silences/{id}"},
    "destructive": True,
}


def fake_apps(
    environment: list[str], *, marked: bool = True, answered: str = "succeeded", write: str = ""
) -> tuple[FastAPI, dict, list]:
    """The Assistant's draft store, Monitoring, Calendar's invites and the action pipeline, on
    one server. `marked`: whether the pack marks its DELETE change destructive."""
    drafts: dict = {}
    seen: list = []
    api = FastAPI()
    pack = copy.deepcopy(PACK) | {"changes": [*PACK["changes"], DELETE | {"destructive": marked}]}

    def who(request: Request) -> Identity:
        return Identity.decode(request.headers[IDENTITY_HEADER])

    @api.get("/internal/hub/drafts/{draft_id}")
    async def draft(draft_id: str):
        return drafts.get(draft_id) or {"detail": "none"}

    @api.get("/api/monitoring/assistant/pack")
    async def get_pack():
        return pack

    @api.get("/api/kubernetes/assistant/pack")
    async def get_kubernetes_pack():
        return KUBERNETES

    @api.post("/api/monitoring/dashboards/plan")
    async def plan_dashboard(request: Request):
        return {"title": "Add dashboard Latency", "changes": []}

    @api.post("/api/monitoring/dashboards")
    async def add_dashboard(request: Request):
        seen.append(("POST", request.url.path, await request.json(), who(request)))
        if write == "slow":  # it was written; the answer comes too late
            await asyncio.sleep(3)
        if write == "broken":
            return JSONResponse({"detail": "Something went wrong."}, status_code=500)
        return {"id": "d1", "title": "Latency"}

    @api.post("/api/monitoring/alerts/silences/{sid}/delete/plan")
    async def plan_delete(sid: str):
        return {"title": f"Remove silence {sid}", "apply": {"version": 3}}

    @api.delete("/api/monitoring/alerts/silences/{sid}")
    async def remove(sid: str, request: Request):
        seen.append(("DELETE", request.url.path, request.url.query, await request.body()))
        return {"id": sid}

    @api.post("/api/actions/plan")
    async def plan_action(request: Request):
        seen.append(("plan", await request.json()))
        label = "Ask for approval" if environment[0] == "staging" else "Restart"  # a 2nd person
        return {"plan_id": "p1", "cluster": {"environment": environment[0]}, "blocked": [],
                "apply_label": label, "needs_person": len(environment) > 1 and environment[1]}  # fmt: skip

    @api.post("/api/actions/p1/apply")
    async def apply_action(request: Request):
        seen.append(("apply", await request.json(), who(request).actor))
        return {"outcome": answered, "message": "Restarted."}

    @api.delete("/api/actions/p1")
    async def discard():
        seen.append(("discard",))

    @api.post("/internal/invites")
    async def invites(request: Request):
        seen.append(("invites", who(request)))
        return {"event_id": "e1"}

    return api, drafts, seen


async def start(s, sock) -> None:
    base = f"http://127.0.0.1:{sock.getsockname()[1]}"
    for app, prefixes in (
        ("assistant", ["/api/assistant"]),
        ("monitoring", ["/api/monitoring"]),
        ("kubernetes", ["/api/kubernetes", "/api/actions"]),
        ("calendar", ["/api/calendar"]),
    ):
        beat = heartbeat(app, base, prefixes=prefixes)
        url = f"{s.internal}/internal/apps/heartbeat"
        assert (await call("POST", url, json=beat, headers={HEADER: KEYS[app]}))[0] == 200


async def agent(s, user_id: str, role: str = "operator") -> tuple[str, Identity]:
    people = s.hub.state.people
    _, made = await people.create_token(
        "laptop agent",
        Identity("user", user_id, "Ana", "Ana", "sso"),
        datetime.now(UTC) + timedelta(days=1),
        [Grant(role, "assistant")],
    )
    token = await people.token_by_id(made["id"])
    return made["id"], replace(token.for_app("assistant"), ref=people.ref_of(("token", made["id"])))


def draft(drafts: dict, user_id: str, token_id: str | None, kind: str, args: dict, **more) -> str:
    now = datetime.now(UTC).replace(tzinfo=None)
    app = more.pop("app", "monitoring")
    route = {
        "dashboard_create": {
            "plan": "/api/monitoring/dashboards/plan",
            "method": "POST",
            "path": "/api/monitoring/dashboards",
        },
        "silence_delete": {
            "plan": DELETE["plan"]["path"],
            "method": "DELETE",
            "path": DELETE["apply"]["path"],
        },
    }.get(kind)
    d = {
        "id": f"d{len(drafts) + 1}",
        "person": user_id,
        "token_id": token_id,
        "app": app,
        "kind": kind,
        "title": "Add dashboard Latency",
        "args": args,
        "route": route,
        "destructive": kind == "silence_delete",
        "state": "waiting",
        "created_at": (now + timedelta(seconds=1)).isoformat() + "Z",
        "expires_at": (now + timedelta(hours=24)).isoformat() + "Z",
    } | more
    drafts[d["id"]] = d
    return d["id"]


def apply(s, draft_id: str, told: Identity | None, key: str | None = None):
    headers = {HEADER: key or KEYS["assistant"]}
    if told is not None:
        headers[IDENTITY_HEADER] = told.encode()
    return call("POST", f"{s.internal}/internal/assistant-apply/{draft_id}", headers=headers)


DASHBOARD = {"owner_kind": "project", "owner_id": "p1", "spec": {"title": "Latency"}}


async def test_it_applies_only_once_the_person_turned_asking_off(tmp_path):
    api, drafts, seen = fake_apps(["development"])
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("admin", "monitoring")
        )
        token_id, told = await agent(s, user_id)
        people = s.hub.state.people
        before = (datetime.now(UTC) - timedelta(minutes=1)).replace(tzinfo=None).isoformat()
        first = draft(
            drafts, user_id, token_id, "dashboard_create", DASHBOARD, created_at=before + "Z"
        )
        status, said = await apply(s, first, told)
        assert (status, said["outcome"]) == (200, "waits")
        assert "Settings, the connection's switch" in said["message"] and seen == []

        await people.set_agent_switches(token_id, False, True)
        # a draft made while it asked never applies, even after the switch is off
        assert (await apply(s, first, told))[1]["outcome"] == "waits" and seen == []
        second = draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD)
        status, said = await apply(s, second, told)
        assert (status, said["outcome"], said["made"]) == (
            200,
            "applied",
            {"id": "d1", "name": "Latency"},
        )
        [(method, path, body, acting)] = seen
        assert (method, path, body) == ("POST", "/api/monitoring/dashboards", DASHBOARD)
        assert acting.kind == "token" and acting.person == user_id
        assert (
            acting.actor == "token laptop agent for ana@example.com"
        )  # "by <connection> for <person>"
        assert acting.grants == (Grant("admin", "monitoring"),)  # what the maker holds now
        # one apply per draft
        assert (await apply(s, second, told))[1]["outcome"] == "refused" and len(seen) == 1

        # turned back on: the next change waits at once
        await people.set_agent_switches(token_id, True, True)
        third = draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD)
        assert (await apply(s, third, told))[1]["outcome"] == "waits" and len(seen) == 1


async def test_two_calls_at_once_apply_it_once(tmp_path):
    api, drafts, seen = fake_apps(["development"])
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("admin", "monitoring")
        )
        token_id, told = await agent(s, user_id)
        await s.hub.state.people.set_agent_switches(token_id, False, True)
        one = draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD)
        answers = await asyncio.gather(*(apply(s, one, told) for _ in range(4)))
        assert sorted(a[1]["outcome"] for a in answers) == [
            "applied",
            "refused",
            "refused",
            "refused",
        ]
        assert len(seen) == 1


async def test_a_delete_waits_while_asking_before_deleting_is_on(tmp_path):
    api, drafts, seen = fake_apps(["development"])
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("admin", "monitoring")
        )
        token_id, told = await agent(s, user_id)
        people = s.hub.state.people
        asked = draft(drafts, user_id, token_id, "silence_delete", {"id": "s1"})
        assert (await apply(s, asked, told))[1]["outcome"] == "waits" and seen == []
        await people.set_agent_switches(token_id, False, True)
        gone = draft(drafts, user_id, token_id, "silence_delete", {"id": "s1"})
        _, said = await apply(s, gone, told)
        assert (said["outcome"], seen) == ("waits", [])
        assert "Ask me before deleting" in said["message"]
        await people.set_agent_switches(token_id, False, False)
        again = draft(drafts, user_id, token_id, "silence_delete", {"id": "s1"})
        assert (await apply(s, again, told))[1]["outcome"] == "applied"
        # no body: the plan's flat `apply` is the query string
        assert seen == [("DELETE", "/api/monitoring/alerts/silences/s1", "version=3", b"")]


async def test_a_delete_the_pack_forgot_to_mark_still_counts_as_deleting(tmp_path):
    api, drafts, seen = fake_apps(["development"], marked=False)
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("admin", "monitoring")
        )
        token_id, told = await agent(s, user_id)
        people = s.hub.state.people
        await people.set_agent_switches(token_id, False, True)
        unmarked = {"destructive": False}
        gone = draft(drafts, user_id, token_id, "silence_delete", {"id": "s1"}, **unmarked)
        _, said = await apply(s, gone, told)
        assert (said["outcome"], seen) == ("waits", [])
        assert "Ask me before deleting" in said["message"]
        await people.set_agent_switches(token_id, False, False)
        again = draft(drafts, user_id, token_id, "silence_delete", {"id": "s1"}, **unmarked)
        assert (await apply(s, again, told))[1]["outcome"] == "applied"
        assert [x[0] for x in seen] == ["DELETE"]


def relay_on(s, acting: Identity):
    """The app written to (here as Email) asks Calendar for the same person."""
    headers = {HEADER: KEYS["email"], IDENTITY_HEADER: acting.encode()}
    return call("POST", f"{s.internal}/internal/relay/calendar/invites", json={}, headers=headers)


async def test_the_app_written_to_relays_on_with_the_makers_rights(tmp_path):
    api, drafts, seen = fake_apps(["development"])
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("admin", "monitoring")
        )
        people = s.hub.state.people
        on_calendar = await people.add_grant("user", user_id, Grant("operator", "calendar"))
        token_id, told = await agent(s, user_id)
        await people.set_agent_switches(token_id, False, True)
        made = draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD)
        assert (await apply(s, made, told))[1]["outcome"] == "applied"
        acting = seen[0][3]  # what Monitoring was told for the write
        assert acting.actor == "token laptop agent for ana@example.com"
        assert (await relay_on(s, acting))[0] == 200
        _, heard = seen[-1]
        assert heard.grants == (Grant("operator", "calendar"),)
        assert heard.actor == "token laptop agent for ana@example.com" and heard.person == user_id
        # the maker lost the role there: none; asking back on, or the token revoked: no one
        await people.remove_grant(on_calendar["id"])
        assert (await relay_on(s, acting))[0] == 200 and seen[-1][1].grants == ()
        await people.set_agent_switches(token_id, True, True)
        assert (await relay_on(s, acting))[0] == 401
        await people.set_agent_switches(token_id, False, True)
        assert (await relay_on(s, acting))[0] == 200
        await people.revoke_token(token_id)
        assert (await relay_on(s, acting))[0] == 401
        # the ref works only through the relay, never as the Assistant's own call
        assert (await people.for_agent(acting.ref)) is None


async def test_a_plain_token_ref_still_has_only_its_own_grants_downstream(tmp_path):
    api, _, seen = fake_apps(["development"])
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("operator", "calendar")
        )
        token_id, told = await agent(s, user_id)
        await s.hub.state.people.set_agent_switches(token_id, False, True)
        assert (await relay_on(s, told))[0] == 200
        _, heard = seen[-1]
        assert (heard.grants, heard.actor) == ((), "token laptop agent")


async def test_kubernetes_goes_through_the_pipeline_and_production_waits(tmp_path, monkeypatch):
    environment = ["development"]
    api, drafts, seen = fake_apps(environment)
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("operator", "kubernetes")
        )
        token_id, told = await agent(s, user_id)
        args = {
            "action": "restart",
            "target": {"cluster_id": "c1", "kind_key": "deployments.apps", "name": "web"},
            "params": {},
        }
        asked = draft(drafts, user_id, token_id, "restart", args, app="kubernetes", route=None)
        assert (await apply(s, asked, told))[1]["outcome"] == "waits" and seen == []
        await s.hub.state.people.set_agent_switches(token_id, False, True)
        # a restart disturbs running pods, so it counts as deleting while that switch is on
        held = draft(drafts, user_id, token_id, "restart", args, app="kubernetes", route=None)
        assert (await apply(s, held, told))[1]["outcome"] == "waits"
        seen.clear()
        await s.hub.state.people.set_agent_switches(token_id, False, False)
        one = draft(drafts, user_id, token_id, "restart", args, app="kubernetes", route=None)
        _, said = await apply(s, one, told)
        assert said["outcome"] == "applied", said
        assert said["made"] == {"name": "web"}
        assert seen[0] == ("plan", {**args, "origin": {"assistant_proposal": one}})
        assert seen[1] == ("apply", {}, "token laptop agent for ana@example.com")
        seen.clear()
        environment[0] = "production"
        two = draft(drafts, user_id, token_id, "restart", args, app="kubernetes", route=None)
        _, said = await apply(s, two, told)
        assert said["outcome"] == "waits" and "production" in said["message"]
        assert [e[0] for e in seen] == ["plan", "discard"]  # planned, let go, never applied
        seen.clear()
        environment[0] = "staging"  # a plan a second person approves waits for the person too
        three = draft(drafts, user_id, token_id, "restart", args, app="kubernetes", route=None)
        _, said = await apply(s, three, told)
        assert said["outcome"] == "waits" and "second person" in said["message"]
        assert [e[0] for e in seen] == ["plan", "discard"]
        seen.clear()
        # a plan that can give rights or open something waits for the person, asking off or not
        environment[:] = ["development", True]
        four = draft(drafts, user_id, token_id, "restart", args, app="kubernetes", route=None)
        _, said = await apply(s, four, told)
        assert said["outcome"] == "waits" and "give more rights" in said["message"]
        assert [e[0] for e in seen] == ["plan", "discard"]
        seen.clear()
        # a forged draft whose action is not its change's never reaches the pipeline
        environment[:] = ["development"]
        drain = {**args, "action": "drain"}
        forged = draft(drafts, user_id, token_id, "restart", drain, app="kubernetes", route=None)
        assert (await apply(s, forged, told))[1]["outcome"] == "refused" and seen == []
        # a claim refused after planning lets that plan go (here: the hourly limit)
        monkeypatch.setattr(agent_apply, "APPLY_LIMIT", 1)
        four = draft(drafts, user_id, token_id, "restart", args, app="kubernetes", route=None)
        assert (await apply(s, four, told))[1]["outcome"] == "waits"
        assert [e[0] for e in seen] == ["plan", "discard"]


async def test_these_drafts_are_refused(tmp_path):
    api, drafts, seen = fake_apps(["development"])
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        told_person, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("admin", "monitoring")
        )
        token_id, told = await agent(s, user_id)
        await s.hub.state.people.set_agent_switches(token_id, False, False)
        past = (datetime.now(UTC) - timedelta(minutes=1)).replace(tzinfo=None).isoformat() + "Z"
        cases = {
            "another person's": draft(drafts, "someone", token_id, "dashboard_create", DASHBOARD),
            "the window's": draft(drafts, user_id, None, "dashboard_create", DASHBOARD),
            "expired": draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD,
                             expires_at=past),
            "dismissed": draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD,
                               state="dismissed"),
            "another route": draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD,
                                   route={"plan": "/api/monitoring/dashboards/plan",
                                          "method": "DELETE", "path": "/api/monitoring/x"}),
            "unknown": "nope",
        }  # fmt: skip
        for why, draft_id in cases.items():
            status, said = await apply(s, draft_id, told)
            assert (status, said["outcome"]) == (200, "refused"), why
        # only the Assistant calls, for a person's own agent, never for the window's person
        assert (await apply(s, "d1", told, key=KEYS["monitoring"]))[0] == 403
        assert (await apply(s, "d2", told_person))[0] == 403
        assert (await apply(s, "d1", None))[0] == 400
        # a viewer connection never applies
        _, viewer = await agent(s, user_id, "viewer")
        assert (await apply(s, "d2", viewer))[0] == 403
        # an ended token is no one
        await s.hub.state.people.revoke_token(token_id)
        mine = draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD)
        assert (await apply(s, mine, told))[0] == 401
        assert seen == []


async def test_above_the_hourly_limit_changes_wait(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_apply, "APPLY_LIMIT", 2)
    api, drafts, seen = fake_apps(["development"])
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("admin", "monitoring")
        )
        token_id, told = await agent(s, user_id)
        await s.hub.state.people.set_agent_switches(token_id, False, True)
        outcomes = []
        for _ in range(3):
            d = draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD)
            outcomes.append((await apply(s, d, told))[1])
        assert [o["outcome"] for o in outcomes] == ["applied", "applied", "waits"]
        assert "2 changes in the last hour" in outcomes[2]["message"] and len(seen) == 2


async def test_asking_turned_back_on_stops_a_change_already_on_its_way(tmp_path):
    async with split_hub(tmp_path, apps=()) as s:
        _, _, user_id = await signed_in(s, Grant("operator", "assistant"))
        token_id, _ = await agent(s, user_id)
        people = s.hub.state.people
        await people.set_agent_switches(token_id, False, True)
        # read again at the claim, right before the write
        assert await people.claim_apply("d1", token_id, "monitoring", 60, deletes=True) == "asks"
        await people.set_agent_switches(token_id, True, False)
        assert await people.claim_apply("d2", token_id, "monitoring", 60, deletes=False) == "asks"
        assert await people.agent_switches(token_id) == (None, True)  # asks before deleting too
        await people.set_agent_switches(token_id, False, False)
        assert await people.claim_apply("d3", token_id, "monitoring", 60, deletes=True) is None
        assert await people.claim_apply("d3", token_id, "monitoring", 60, deletes=True) == "taken"


def test_h0012_keeps_every_existing_token_asking_and_goes_back(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    from omnikrux.db import HUB_CHAIN, upgrade_chain

    engine = create_engine(f"sqlite:///{tmp_path / 'h.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, HUB_CHAIN, "h0011")
        conn.execute(text(
            "INSERT INTO hub_tokens (id, name, hash, created_by, created_by_id, created_at, "
            "expires_at) VALUES ('t1', 'laptop', 'h', 'ana', 'u1', '2026-12-20', '2027-01-20')"
        ))  # fmt: skip
        upgrade_chain(conn, HUB_CHAIN)
        row = conn.execute(text("SELECT applies_since, asks_delete FROM hub_tokens")).one()
        assert tuple(row) == (None, 1)  # asks before applying, and before deleting
        config = Config()
        config.set_main_option("script_location", str(HUB_CHAIN))
        config.attributes["connection"] = conn
        command.downgrade(config, "h0011")
        assert "hub_agent_applies" not in inspect(conn).get_table_names()
        assert conn.execute(text("SELECT id FROM hub_tokens")).scalars().all() == ["t1"]
    engine.dispose()


@pytest.mark.parametrize(
    ("environment", "outcome"),
    [
        ("production", "waits"),
        ("unknown", "waits"),
        (None, "waits"),
        ("development", "applied"),
    ],
)
async def test_only_a_cluster_known_not_to_be_production_is_changed(tmp_path, environment, outcome):
    said, seen = await kubernetes_apply(tmp_path, [environment])
    assert said["outcome"] == outcome
    assert ("apply" in [e[0] for e in seen]) == (outcome == "applied")


@pytest.mark.parametrize(
    ("answered", "outcome", "word"),
    [("succeeded", "applied", "Applied:"), ("started", "applied", "Started:"),
     ("pending", "waits", "second person")],
)  # fmt: skip
async def test_what_the_pipeline_answered_is_what_the_agent_is_told(
    tmp_path, answered, outcome, word
):
    said, _ = await kubernetes_apply(tmp_path, ["development"], answered)
    assert said["outcome"] == outcome and word in said["message"]


async def kubernetes_apply(tmp_path, environment, answered="succeeded"):
    api, drafts, seen = fake_apps(environment, answered=answered)
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("operator", "kubernetes")
        )
        token_id, told = await agent(s, user_id)
        await s.hub.state.people.set_agent_switches(token_id, False, False)
        args = {
            "action": "restart",
            "target": {"cluster_id": "c1", "kind_key": "deployments.apps", "name": "web"},
            "params": {},
        }
        one = draft(drafts, user_id, token_id, "restart", args, app="kubernetes", route=None)
        return (await apply(s, one, told))[1], seen


@pytest.mark.parametrize("how", ["slow", "broken"])
async def test_a_write_with_no_clear_answer_is_told_as_not_known(tmp_path, monkeypatch, how):
    api, drafts, seen = fake_apps(["development"], write=how)
    monkeypatch.setattr(agent_apply, "ASSISTANT_SECONDS", 1)
    sock = bind()
    async with split_hub(tmp_path, apps=()) as s, serving(api, [sock]):
        await start(s, sock)
        _, _, user_id = await signed_in(
            s, Grant("operator", "assistant"), Grant("admin", "monitoring")
        )
        token_id, told = await agent(s, user_id)
        await s.hub.state.people.set_agent_switches(token_id, False, True)
        one = draft(drafts, user_id, token_id, "dashboard_create", DASHBOARD)
        _, said = await apply(s, one, told)
        assert said["outcome"] == "unknown" and len(seen) == 1
