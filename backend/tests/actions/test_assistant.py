"""The Assistant prepares changes and a person applies them (spec D20): kind "assistant" may plan
but never apply, approve, reject, withdraw or cancel, and its plan is not the person's."""

from dataclasses import replace

import pytest

from tests.actions.clusters import records, target
from tests.actions.test_approvals import as_caller, ask, decide, operator, switch  # noqa: F401

REFUSED = "assistant_not_allowed"


def helper_of(who):
    """The Assistant acting for `who`, as the hub sends it (`/internal/assistant`)."""
    return replace(who, kind="assistant", actor=f"assistant:{who.actor}", owner=who.id)


def scale(env, cluster="dev-a", **extra) -> dict:
    return {"action": "scale", "target": target(env, cluster), "params": {"replicas": 3}, **extra}


async def test_the_assistant_plans_but_neither_it_nor_the_person_applies_that_plan(env, switch):  # noqa: F811
    switch["on"] = False
    pat = operator(env, "pat", "dev-a")
    async with as_caller(env, helper_of(pat)) as helper, as_caller(env, pat) as person:
        r = await helper.post("/api/actions/plan", json=scale(env))
        assert r.status_code == 200, r.text
        assert r.json()["plan_id"] == ""  # a dry run: never stored, so it takes no place
        r = await helper.post("/api/actions/any/apply", json={})
        assert (r.status_code, r.json()["detail"]["code"]) == (403, REFUSED)
        r = await person.post("/api/actions/any/apply", json={})
        assert r.status_code == 404
        r = await helper.post("/api/actions/jobs/j1/cancel")
        assert (r.status_code, r.json()["detail"]["code"]) == (403, REFUSED)
    assert await records(env) == []


@pytest.mark.parametrize("decision", ["approve", "reject", "withdraw"])
async def test_the_assistant_never_decides_a_request(env, switch, decision):  # noqa: F811
    pat, sam = operator(env, "pat"), operator(env, "sam")
    _, r = await ask(env, pat)
    request_id = r.json()["request_id"]
    for who in (pat, sam):  # withdraw would pass as the requester's person, so: refused first
        r = await decide(env, helper_of(who), request_id, decision, "Because")
        assert (r.status_code, r.json()["detail"]["code"]) == (403, REFUSED)


async def test_origin_lands_in_the_audit_record_and_the_chain_holds(env, switch):  # noqa: F811
    switch["on"] = False
    pat = operator(env, "pat", "dev-a")
    origin = {"assistant_proposal": "prop_1-a"}
    async with as_caller(env, pat) as person:
        r = await person.post("/api/actions/plan", json=scale(env, origin=origin))
        assert r.status_code == 200, r.text
        assert r.json()["origin"] == origin
        r = await person.post(f"/api/actions/{r.json()['plan_id']}/apply", json={})
        assert r.status_code == 200, r.text
        for bad in ({"assistant_proposal": "../x"}, {"assistant_proposal": "a" * 65}, {"x": "y"}):
            r = await person.post("/api/actions/plan", json=scale(env, origin=bad))
            assert r.status_code == 422, bad
    [change] = await records(env)
    assert change.details["origin"] == origin
    assert (await env.app.state.audit.check()).intact


async def test_assistant_plans_do_not_fill_the_store(env, switch):  # noqa: F811
    switch["on"] = False
    pat = operator(env, "pat", "dev-a")
    async with as_caller(env, helper_of(pat)) as helper, as_caller(env, pat) as person:
        for _ in range(3):
            r = await helper.post("/api/actions/plan", json=scale(env))
            assert r.status_code == 200 and r.json()["plan_id"] == ""
        assert len(env.app.state.plans._plans) == 0
        assert (await person.post("/api/actions/plan", json=scale(env))).json()["plan_id"]
