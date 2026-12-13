"""With compliance mode on, privileged work asks a reason and the node shell needs Admin."""

import pytest
from fastapi import HTTPException

from omnikrux.appkit import HubClient
from omnikrux.security.identity import Grant
from tests.actions.clusters import apply, plan, records
from tests.actions.test_authorize import as_caller, person

PROD = "prod-east"


def switch(env, on: bool) -> None:
    async def compliance_on() -> bool:
        return on

    env.app.state.compliance_on = compliance_on


async def hub_down() -> bool:
    raise HTTPException(503, detail={"code": "compliance_unknown", "message": "down"})


async def planned(env, cluster: str) -> dict:
    answer = await plan(env, cluster=cluster, params={"replicas": 3})
    assert answer.status_code == 200, answer.text
    return answer.json()


async def apply_it(env, reviewed: dict, **more):
    body = {"confirm_text": reviewed["confirm_text"], **more}
    return await apply(env, reviewed["plan_id"], body)


async def test_production_apply_needs_a_reason_and_keeps_the_review(env):
    switch(env, True)
    reviewed = await planned(env, PROD)

    for blank in ({}, {"reason": "   "}):
        refused = await apply_it(env, reviewed, **blank)
        assert refused.status_code == 422, refused.text
        assert refused.json()["detail"]["code"] == "reason_required"
    assert await records(env) == [] and env.fakes[PROD].patches == []

    done = await apply_it(env, reviewed, reason="  CHG-12 more load  ")
    assert done.status_code == 200, done.text
    [record] = await records(env)
    assert record.details["reason"] == "CHG-12 more load"


@pytest.mark.parametrize(("on", "cluster"), [(False, PROD), (True, "dev-a")])
async def test_no_reason_when_off_or_not_production(env, on, cluster):
    switch(env, on)
    done = await apply_it(env, await planned(env, cluster))
    assert done.status_code == 200, done.text
    [record] = await records(env)
    assert "reason" not in record.details


async def test_a_long_reason_is_refused(env):
    reviewed = await planned(env, PROD)
    assert (await apply_it(env, reviewed, reason="x" * 501)).status_code == 422


async def test_an_unknown_switch_refuses_instead_of_off(env):
    reviewed = await planned(env, PROD)
    env.app.state.compliance_on = hub_down
    assert (await apply_it(env, reviewed)).status_code == 503
    assert await records(env) == []


async def test_a_hub_that_cannot_be_read_is_503():
    with pytest.raises(HTTPException) as refused:
        await HubClient("http://127.0.0.1:1", "k" * 40).compliance_on()
    assert refused.value.status_code == 503


async def test_debug_and_reveal_need_a_reason(env):
    switch(env, True)
    base = f"/api/clusters/{env.ids[PROD]}"
    for url, body in (
        (f"{base}/pods/demo/web-a/debug", {"target": None}),
        (f"{base}/secrets/demo/db/reveal", {"key": "a"}),
        (f"/api/clusters/{env.ids['dev-a']}/secrets/demo/db/reveal", {"key": "a"}),
    ):
        refused = await env.client.post(url, json=body)
        assert refused.status_code == 422, (url, refused.text)
        assert refused.json()["detail"]["code"] == "reason_required"
    assert await records(env) == []

    await env.client.post(f"{base}/secrets/demo/db/reveal", json={"key": "a", "reason": "why"})
    [record] = await records(env)
    assert record.details == {"key": "a", "reason": "why"}


async def test_node_shell_needs_admin_and_a_reason(env):
    switch(env, True)
    cluster = env.ids["dev-a"]
    url = f"/api/clusters/{cluster}/nodes/worker-1/shell"
    async with as_caller(env, person(Grant("operator", "kubernetes", cluster=cluster))) as who:
        refused = await who.post(url, json={"reason": "why"})
        assert refused.status_code == 403, refused.text
        assert "Admin" in refused.json()["detail"]["message"]
    async with as_caller(env, person(Grant("admin", "kubernetes", cluster=cluster))) as who:
        assert (await who.post(url)).json()["detail"]["code"] == "reason_required"
        started = await who.post(url, json={"reason": "why"})
        assert started.status_code == 200, started.text
    [record] = await records(env)
    assert record.details == {"node": "worker-1", "reason": "why"}


async def test_node_shell_is_unchanged_when_off(env):
    switch(env, False)
    cluster = env.ids["dev-a"]
    async with as_caller(env, person(Grant("operator", "kubernetes", cluster=cluster))) as who:
        started = await who.post(f"/api/clusters/{cluster}/nodes/worker-1/shell")
        assert started.status_code == 200, started.text


async def test_a_production_review_says_it_needs_a_reason(env):
    switch(env, True)
    assert (await planned(env, PROD))["needs_reason"] is True
    assert (await planned(env, "dev-a"))["needs_reason"] is False
    switch(env, False)
    assert (await planned(env, PROD))["needs_reason"] is False


async def test_a_create_review_row_says_it_needs_a_reason(env):
    switch(env, True)
    yaml = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: why, namespace: default}\n"
    body = {"cluster_id": env.ids[PROD], "yaml": yaml}
    rows = (await env.client.post("/api/actions/create-review", json=body)).json()["rows"]
    assert [r["needs_reason"] for r in rows] == [True]
