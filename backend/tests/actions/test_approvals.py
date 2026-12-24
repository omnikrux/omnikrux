"""Compliance mode's second approver: a change to a production cluster by one signed-in person
waits until another person with Operator there approves it."""

from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import HTTPException

from omnikrux.actions import approvals
from omnikrux.actions.approvals import REQUEST_TTL_SECONDS
from omnikrux.kube.tokens import ClusterUnavailable
from omnikrux.security.identity import SCOPE_KEY, Grant, Identity
from tests.actions.clusters import records, target


def person(pid: str, *grants: Grant, kind: str = "user", method: str = "sso") -> Identity:
    return Identity(kind, pid, pid.title(), f"{pid}@example.test", method, tuple(grants))


def as_caller(env, identity: Identity) -> httpx.AsyncClient:
    async def app(scope, receive, send):
        await env.app(scope | {SCOPE_KEY: identity}, receive, send)

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver")


@pytest.fixture
def switch(env):
    """The compliance switch, on; the notices the app sends; `now`: people's grants as the hub
    has them now, by person id (unlisted: as they asked; None: gone)."""
    state = {"on": True, "notices": [], "now": {}}

    async def compliance_on() -> bool:
        if state["on"] is None:
            raise HTTPException(status_code=503, detail="hub down")
        return state["on"]

    async def notify(body: dict) -> None:
        state["notices"].append(body)

    async def person_now(identity: Identity) -> Identity | None:
        if state["now"] == "down":
            raise HTTPException(status_code=503, detail="hub down")
        if identity.id not in state["now"]:
            return identity
        grants = state["now"][identity.id]
        return None if grants is None else replace(identity, grants=tuple(grants))

    env.app.state.compliance_on = compliance_on
    env.app.state.notify = notify
    env.app.state.person_now = person_now
    return state


def operator(env, pid: str, cluster: str = "prod-east", **kw) -> Identity:
    return person(pid, Grant("operator", "kubernetes", env.ids[cluster]), **kw)


WHY = "Load test at noon"


async def ask(env, who: Identity, cluster: str = "prod-east", replicas: int = 3):
    """Plan a scale of demo/web and apply it as `who` (with a compliance reason); the plan and
    apply answers."""
    body = {"action": "scale", "target": target(env, cluster), "params": {"replicas": replicas}}
    async with as_caller(env, who) as client:
        planned = await client.post("/api/actions/plan", json=body)
        assert planned.status_code == 200, planned.text
        plan_id = planned.json()["plan_id"]
        confirm = planned.json()["confirm_text"]
        applied = await client.post(
            f"/api/actions/{plan_id}/apply", json={"confirm_text": confirm, "reason": WHY}
        )
    return planned.json(), applied


def replicas(env, cluster: str = "prod-east") -> int:
    return env.fakes[cluster].objects["deployments.apps"][("demo", "web")]["spec"]["replicas"]


async def decide(env, who: Identity, request_id: str, decision: str, reason: str | None = None):
    body = {} if reason is None else {"reason": reason}
    async with as_caller(env, who) as client:
        return await client.post(f"/api/actions/requests/{request_id}/{decision}", json=body)


async def listed(env, who: Identity) -> list[dict]:
    async with as_caller(env, who) as client:
        r = await client.get("/api/actions/requests")
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("case", ["off", "development", "no identity", "token is fine too"])
async def test_nothing_waits_outside_compliance_production(env, switch, case):
    if case == "off":
        switch["on"] = False
    if case == "no identity":  # the all-in-one process: as before sign-in
        body = {"action": "scale", "target": target(env, "prod-east"), "params": {"replicas": 3}}
        planned = (await env.client.post("/api/actions/plan", json=body)).json()
        r = await env.client.post(f"/api/actions/{planned['plan_id']}/apply", json={"reason": WHY})
        assert r.json()["outcome"] == "succeeded"
        return
    cluster = "dev-a" if case == "development" else "prod-east"
    who = operator(env, "pat", cluster)
    if case == "token is fine too":
        switch["on"] = False
        who = operator(env, "pat", cluster, kind="token")
    planned, r = await ask(env, who, cluster)
    assert planned["apply_label"] != "Ask for approval"
    assert r.status_code == 200 and r.json()["outcome"] == "succeeded"
    assert replicas(env, cluster) == 3
    assert switch["notices"] == []


async def test_production_change_waits_for_a_second_person(env, switch):
    pat, sam = operator(env, "pat"), operator(env, "sam")
    planned, r = await ask(env, pat)
    assert planned["apply_label"] == "Ask for approval"
    assert any("second person" in w for w in planned["warnings"])
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["outcome"] == "pending" and out["request_id"]
    assert replicas(env) == 2  # nothing changed yet
    [request] = await records(env)
    assert (request.action, request.actor, request.outcome) == (
        "change_request",
        "pat@example.test",
        "succeeded",
    )
    assert request.message == "Waiting for a second person."
    assert request.details["request"] == out["request_id"]
    assert request.details["reason"] == WHY
    [notice] = switch["notices"]
    assert notice["title"].startswith("Pat asks for approval: ")
    assert notice["cluster"] == env.ids["prod-east"] and notice["namespace"] == "demo"
    assert notice["link"] == "/#/kubernetes"

    [mine] = await listed(env, pat)
    assert (mine["status"], mine["mine"], mine["can_decide"]) == ("waiting", True, False)
    [theirs] = await listed(env, sam)
    assert (theirs["mine"], theirs["can_decide"], theirs["requester"]) == (False, True, "Pat")
    assert theirs["requester_reason"] == WHY
    assert theirs["diff"]["after"]  # the reviewer sees what they approve

    r = await decide(env, sam, out["request_id"], "approve", "Looks right")
    assert r.status_code == 200, r.text
    assert r.json()["outcome"] == "succeeded"
    assert replicas(env) == 3
    by_action = {r.action: r for r in await records(env)}
    review, change = by_action["change_review"], by_action["scale"]
    assert (review.action, review.actor) == ("change_review", "sam@example.test")
    assert review.details == {
        "request": out["request_id"],
        "requester": "pat@example.test",
        "decision": "approved",
        "reason": "Looks right",
    }
    assert (change.action, change.actor, change.outcome) == (
        "scale",
        "pat@example.test",
        "succeeded",
    )
    assert change.details["approved_by"] == "sam@example.test"
    assert (change.details["reason"], change.details["approver_reason"]) == (WHY, "Looks right")
    assert change.details["request"] == out["request_id"]
    [mine] = await listed(env, pat)
    assert (mine["status"], mine["decided_by"]) == ("approved", "Sam")
    r = await decide(env, sam, out["request_id"], "approve")  # one decision wins
    assert r.status_code == 409


async def test_who_may_not_decide(env, switch):
    pat = operator(env, "pat")
    _, r = await ask(env, pat)
    request_id = r.json()["request_id"]
    prod = env.ids["prod-east"]
    refused = {
        "the requester": pat,
        "the requester's other sign-in": person("pat", Grant("admin", "kubernetes")),
        "a token": operator(env, "bot", kind="token"),
        "a viewer": person("vic", Grant("viewer", "kubernetes", prod)),
        "an operator elsewhere": operator(env, "eve", "dev-a"),
        "an operator in another namespace": person(
            "nia", Grant("operator", "kubernetes", prod, "other")
        ),
    }
    for case, who in refused.items():
        r = await decide(env, who, request_id, "approve")
        assert r.status_code in (403, 404), case
        r = await decide(env, who, request_id, "reject", "no")
        assert r.status_code in (403, 404), case
    assert await listed(env, refused["a viewer"]) == []
    assert replicas(env) == 2
    assert [r.action for r in await records(env)] == ["change_request"]


async def test_a_token_asks_for_its_maker(env, switch):
    """A token's request is its maker's: they see it and may withdraw it, never approve it."""
    prod = env.ids["prod-east"]
    bot = Identity(
        "token", "tok1", "ci", "token ci", "token", (Grant("operator", "kubernetes", prod),),
        owner="pat",
    )  # fmt: skip
    _, r = await ask(env, bot)
    assert r.status_code == 200, r.text
    request_id = r.json()["request_id"]
    pat = operator(env, "pat")
    [shown] = await listed(env, pat)
    assert shown["mine"] is True and shown["can_decide"] is False
    assert (await decide(env, pat, request_id, "approve")).status_code == 403
    assert replicas(env) == 2
    assert (await decide(env, pat, request_id, "withdraw")).status_code == 200


@pytest.mark.parametrize("now", ["live", "revoked or expired", "maker lost the role"])
async def test_a_token_request_is_checked_as_the_token(env, switch, now):
    """X60: approving a token's request checks that token as the hub has it now (its maker,
    unlisted here, still has access: only the token's answer decides)."""
    prod = env.ids["prod-east"]
    bot = Identity(
        "token", "tok1", "ci", "token ci", "token", (Grant("operator", "kubernetes", prod),),
        owner="pat",
    )  # fmt: skip
    _, r = await ask(env, bot)
    request_id = r.json()["request_id"]
    switch["now"]["tok1"] = {
        "live": [Grant("operator", "kubernetes", prod)],
        "revoked or expired": None,
        "maker lost the role": [],
    }[now]
    r = await decide(env, operator(env, "sam"), request_id, "approve")
    if now == "live":
        assert r.status_code == 200, r.text
        assert replicas(env) == 3
    else:
        assert r.status_code == 409 and "requester no longer has access" in r.text
        assert replicas(env) == 2


async def test_break_glass_applies_at_once_and_says_so(env, switch):
    root = operator(env, "root", method="break_glass")
    _, r = await ask(env, root)
    assert r.json()["outcome"] == "succeeded"
    assert replicas(env) == 3
    [change] = await records(env)
    assert change.details["approval"] == "break-glass, no second person"
    [notice] = switch["notices"]
    assert notice["level"] == "warning" and notice["cluster"] == env.ids["prod-east"]


async def test_break_glass_may_approve_and_it_is_flagged(env, switch):
    pat = operator(env, "pat")
    _, r = await ask(env, pat)
    request_id = r.json()["request_id"]
    root = operator(env, "root", method="break_glass")
    r = await decide(env, root, request_id, "approve")
    assert r.status_code == 200 and replicas(env) == 3
    by_action = {r.action: r for r in await records(env)}
    assert by_action["change_review"].details["approver_sign_in"] == "break_glass"
    assert by_action["scale"].details["approver_sign_in"] == "break_glass"
    [shown] = await listed(env, pat)
    assert shown["status"] == "approved" and shown["break_glass"] is True


async def test_an_ordinary_approval_is_not_flagged(env, switch):
    pat = operator(env, "pat")
    _, r = await ask(env, pat)
    assert (await decide(env, operator(env, "sam"), r.json()["request_id"], "approve")).is_success
    by_action = {r.action: r for r in await records(env)}
    assert "approver_sign_in" not in by_action["change_review"].details
    assert "approver_sign_in" not in by_action["scale"].details
    [shown] = await listed(env, pat)
    assert shown["break_glass"] is False


@pytest.mark.parametrize("now", ["viewer only", "gone", "other namespace"])
async def test_a_requester_who_lost_access_ends_the_request(env, switch, now):
    pat, sam = operator(env, "pat"), operator(env, "sam")
    _, r = await ask(env, pat)
    request_id = r.json()["request_id"]
    prod = env.ids["prod-east"]
    switch["now"]["pat"] = {
        "viewer only": [Grant("viewer", "kubernetes", prod)],
        "gone": None,
        "other namespace": [Grant("operator", "kubernetes", prod, "other")],
    }[now]
    r = await decide(env, sam, request_id, "approve")
    assert r.status_code == 409, r.text
    assert "requester no longer has access" in r.text
    assert replicas(env) == 2  # nothing ran
    reviews = [x for x in await records(env) if x.action == "change_review"]
    assert [(x.actor, x.details["decision"]) for x in reviews] == [
        ("sam@example.test", "no_access")
    ]
    assert [x.action for x in await records(env)].count("scale") == 0
    [shown] = await listed(env, pat)
    assert shown["status"] == "failed"
    assert shown["message"] == "The requester no longer has access."
    assert (await decide(env, sam, request_id, "approve")).status_code == 409


async def test_a_requester_check_the_hub_cannot_answer_leaves_the_request(env, switch):
    pat, sam = operator(env, "pat"), operator(env, "sam")
    _, r = await ask(env, pat)
    request_id = r.json()["request_id"]
    switch["now"] = "down"
    assert (await decide(env, sam, request_id, "approve")).status_code == 503
    assert replicas(env) == 2
    switch["now"] = {}
    [shown] = await listed(env, sam)
    assert shown["status"] == "waiting" and shown["can_decide"] is True
    assert (await decide(env, sam, request_id, "approve")).status_code == 200
    assert replicas(env) == 3


async def test_the_requester_is_checked_with_grants_as_they_are_now(env, switch):
    """A requester whose grant moved to the whole cluster still may: the check is the same one
    as when they asked, with today's grants."""
    pat, sam = operator(env, "pat"), operator(env, "sam")
    _, r = await ask(env, pat)
    switch["now"]["pat"] = [Grant("admin", "kubernetes")]
    assert (await decide(env, sam, r.json()["request_id"], "approve")).status_code == 200
    assert replicas(env) == 3


async def test_reject_needs_a_reason_and_withdraw_is_the_requesters(env, switch):
    pat, sam = operator(env, "pat"), operator(env, "sam")
    _, r = await ask(env, pat)
    first = r.json()["request_id"]
    assert (await decide(env, sam, first, "reject")).status_code == 422
    assert (await decide(env, sam, first, "reject", "  ")).status_code == 422
    assert (await decide(env, sam, first, "reject", "x" * 501)).status_code == 422
    r = await decide(env, sam, first, "reject", "Not during the freeze")
    assert r.status_code == 200, r.text
    assert (await decide(env, sam, first, "approve")).status_code == 409

    _, r = await ask(env, pat, replicas=4)
    second = r.json()["request_id"]
    assert (await decide(env, sam, second, "withdraw")).status_code == 403
    assert (await decide(env, pat, second, "withdraw")).status_code == 200
    assert replicas(env) == 2

    statuses = {x["id"]: (x["status"], x["reason"]) for x in await listed(env, pat)}
    assert statuses == {first: ("rejected", "Not during the freeze"), second: ("withdrawn", None)}
    reviews = [r for r in reversed(await records(env)) if r.action == "change_review"]
    assert [(r.actor, r.details["decision"]) for r in reviews] == [
        ("sam@example.test", "rejected"),
        ("pat@example.test", "withdrawn"),
    ]


async def test_a_request_expires_after_a_day(env, switch):
    pat, sam = operator(env, "pat"), operator(env, "sam")
    _, r = await ask(env, pat)
    request_id = r.json()["request_id"]
    approvals = env.app.state.approvals
    later = datetime.now(UTC) + timedelta(seconds=REQUEST_TTL_SECONDS + 1)
    approvals.clock = lambda: later
    assert (await decide(env, sam, request_id, "approve")).status_code == 409
    await approvals.sweep(env.app.state.audit)
    await approvals.sweep(env.app.state.audit)  # once
    review = [r for r in await records(env) if r.action == "change_review"]
    assert [(r.actor, r.details["decision"]) for r in review] == [("omnikrux", "expired")]
    [mine] = await listed(env, pat)
    assert mine["status"] == "expired"
    assert replicas(env) == 2


async def test_approve_keeps_the_precondition(env, switch):
    _, r = await ask(env, operator(env, "pat"))
    env.fakes["prod-east"].objects["deployments.apps"][("demo", "web")]["spec"]["replicas"] = 5
    r = await decide(env, operator(env, "sam"), r.json()["request_id"], "approve")
    assert r.status_code == 409
    assert replicas(env) == 5
    [mine] = await listed(env, operator(env, "pat"))
    assert mine["status"] == "failed" and "changed since" in mine["message"]


async def test_an_unknown_switch_refuses(env, switch):
    pat = operator(env, "pat")
    body = {"action": "scale", "target": target(env, "prod-east"), "params": {"replicas": 3}}
    async with as_caller(env, pat) as client:
        plan_id = (await client.post("/api/actions/plan", json=body)).json()["plan_id"]
        switch["on"] = None  # the hub can't be reached
        r = await client.post(f"/api/actions/{plan_id}/apply", json={"confirm_text": "web"})
        assert r.status_code == 503
        r = await client.post("/api/actions/plan", json=body)
        assert r.status_code == 503
    assert replicas(env) == 2 and await records(env) == []


async def test_the_approver_follows_a_drain_read_only(env, switch, monkeypatch):
    from omnikrux.actions import nodes
    from tests.actions.test_nodes import pod, seed

    monkeypatch.setattr(nodes, "RETRY_SECONDS", 0.01)
    monkeypatch.setattr(nodes, "POLL_SECONDS", 0.01)
    seed(env, pod("web-1"), cluster="prod-east")
    pat, sam, olga = operator(env, "pat"), operator(env, "sam"), operator(env, "olga")
    body = {
        "action": "drain",
        "target": target(env, "prod-east", kind_key="nodes", namespace=None, name="worker"),
    }
    async with as_caller(env, pat) as client:
        planned = (await client.post("/api/actions/plan", json=body)).json()
        r = await client.post(
            f"/api/actions/{planned['plan_id']}/apply",
            json={"confirm_text": planned["confirm_text"], "reason": WHY},
        )
    request_id = r.json()["request_id"]
    r = await decide(env, sam, request_id, "approve")
    assert r.status_code == 200, r.text
    assert r.json()["outcome"] == "started"
    job_id = r.json()["job_id"]
    [shown] = await listed(env, sam)
    assert shown["job_id"] == job_id
    [mine] = await listed(env, pat)
    assert mine["job_id"] == job_id
    [other] = await listed(env, olga)
    assert other["job_id"] is None  # only the requester and the approver follow it
    for who, status in ((sam, 200), (pat, 200), (olga, 404)):
        async with as_caller(env, who) as client:
            assert (await client.get(f"/api/actions/jobs/{job_id}")).status_code == status
    async with as_caller(env, sam) as client:  # read only: the approver can't stop it
        assert (await client.post(f"/api/actions/jobs/{job_id}/cancel")).status_code == 404


async def test_apply_refused_when_cluster_turned_production(env, switch):
    from omnikrux.clusters.models import Environment

    who = operator(env, "pat", "dev-a")
    body = {"action": "scale", "target": target(env, "dev-a"), "params": {"replicas": 3}}
    async with as_caller(env, who) as client:
        planned = (await client.post("/api/actions/plan", json=body)).json()
        await env.app.state.registry.set_environment(env.ids["dev-a"], Environment.PRODUCTION)
        r = await client.post(f"/api/actions/{planned['plan_id']}/apply", json={"reason": WHY})
    assert r.status_code == 409 and "environment changed" in r.json()["detail"]
    assert replicas(env, "dev-a") == 2
    planned, applied = await ask(
        env, who, "dev-a"
    )  # planned afresh: now it waits for a second person
    assert applied.json()["outcome"] == "pending"


async def test_waiting_approval_refused_when_the_environment_changed(env, switch):
    from omnikrux.clusters.models import Environment

    pat, sam = operator(env, "pat"), operator(env, "sam")
    _, r = await ask(env, pat)
    request_id = r.json()["request_id"]
    await env.app.state.registry.set_environment(env.ids["prod-east"], Environment.DEVELOPMENT)
    r = await decide(env, sam, request_id, "approve", "Looks right")
    assert r.status_code == 409 and "environment changed" in r.json()["detail"]
    assert replicas(env) == 2


async def test_a_lookup_that_fails_leaves_the_request_waiting(env, switch, monkeypatch):
    pat, sam = operator(env, "pat"), operator(env, "sam")
    _, r = await ask(env, pat)
    request_id = r.json()["request_id"]
    registry = env.app.state.registry
    real, check = registry.get, approvals._requester_may

    async def down(cluster_id):
        monkeypatch.setattr(registry, "get", real)
        raise ClusterUnavailable("down")

    async def then_down(state, req):
        allowed = await check(state, req)
        monkeypatch.setattr(registry, "get", down)
        return allowed

    monkeypatch.setattr(approvals, "_requester_may", then_down)
    with suppress(ClusterUnavailable):
        assert (await decide(env, sam, request_id, "approve")).status_code >= 500
    monkeypatch.setattr(approvals, "_requester_may", check)

    [shown] = await listed(env, sam)
    assert shown["status"] == "waiting"
    assert (await decide(env, sam, request_id, "approve")).status_code == 200
    assert replicas(env) == 3


async def test_an_expiry_that_breaks_leaves_the_request_waiting(env, switch, monkeypatch):
    await ask(env, operator(env, "pat"))
    store = env.app.state.approvals
    [req] = store.all()
    store.clock = lambda: req.expires_at

    async def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(approvals, "_review", broken)
    with pytest.raises(RuntimeError):
        await store.sweep(env.app.state.audit)
    assert req.status == "waiting"
