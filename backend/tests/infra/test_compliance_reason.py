"""With compliance mode on, a protected environment's apply and any secret reveal ask a reason."""

from datetime import UTC, datetime

from omnikrux.infra.models import Plan, Secret
from tests.infra.test_environments import new_env


def switch(infra, on: bool) -> None:
    async def compliance_on() -> bool:
        return on

    infra.app.state.compliance_on = compliance_on


async def ready_plan(infra, env_id: str) -> str:
    async with infra.app.state.sessionmaker() as session:
        plan = Plan(
            id=f"p-{env_id}",
            environment_id=env_id,
            status="ready",
            planfile=b"x",
            changes=[{"action": "create"}],
            destructive=False,
            created_at=datetime.now(UTC),
        )
        session.add(plan)
        await session.commit()
        return plan.id


async def test_a_protected_apply_needs_a_reason(infra, monkeypatch):
    await infra.synced()
    switch(infra, True)
    monkeypatch.setattr(infra.app.state.runs, "start_apply", lambda plan: None)
    env = await new_env(infra.client, "prod")
    url = f"/api/infra/plans/{await ready_plan(infra, env['id'])}/apply"
    before = len(infra.hub.audit)  # creating the environment is on record

    refused = await infra.client.post(url, json={"reason": "  "})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"]["code"] == "reason_required"
    assert len(infra.hub.audit) == before

    done = await infra.client.post(url, json={"reason": "CHG-7"})
    assert done.status_code == 200, done.text
    assert infra.hub.audit[-1]["details"]["reason"] == "CHG-7"


async def test_an_unprotected_apply_asks_nothing(infra, monkeypatch):
    await infra.synced()
    switch(infra, True)
    monkeypatch.setattr(infra.app.state.runs, "start_apply", lambda plan: None)
    env = await new_env(infra.client, "dev")
    done = await infra.client.post(
        f"/api/infra/plans/{await ready_plan(infra, env['id'])}/apply", json={}
    )
    assert done.status_code == 200, done.text
    assert "reason" not in infra.hub.audit[-1]["details"]


async def test_a_reveal_needs_a_reason_only_while_on(infra):
    await infra.synced()
    env = await new_env(infra.client, "dev")
    async with infra.app.state.sessionmaker() as session:
        row = Secret(
            id="s1",
            environment_id=env["id"],
            variable="db_password",
            value=infra.app.state.box.encrypt(b"s3cret"),
            created_at=datetime.now(UTC),
        )
        session.add(row)
        await session.commit()
        url = f"/api/infra/secrets/{row.id}/reveal"

    switch(infra, True)
    before = len(infra.hub.audit)
    refused = await infra.client.post(url)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "reason_required"
    assert len(infra.hub.audit) == before
    assert (await infra.client.post(url, json={"reason": "why"})).json() == {"value": "s3cret"}
    assert infra.hub.audit[-1]["details"]["reason"] == "why"
    assert (await infra.client.get("/api/infra/compliance")).json() == {"on": True}

    switch(infra, False)
    assert (await infra.client.post(url)).status_code == 200
