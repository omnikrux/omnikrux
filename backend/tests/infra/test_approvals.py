"""Compliance mode's second approver in Cloud: an apply in a protected environment by one person
waits until another person with Operator there approves it. The plan row is made ready here and
the run is a stand-in: the rules, not OpenTofu, are under test."""

import uuid
from datetime import timedelta

import pytest

from omnikrux.infra import approvals
from omnikrux.infra.models import Environment, Plan
from omnikrux.infra.places import STATE_SERVICE
from omnikrux.security.identity import HEADER, Grant, Identity
from tests.infra.conftest import NOW

AZURE = {"kind": "bearer", "token": "t", "expires_at": "2099-01-01T00:00:00+00:00",
         "tenant_id": "ten", "subscription_id": "sub"}  # fmt: skip


def who(pid: str, role: str = "operator", environment: str | None = None, **kw) -> dict:
    kind, method = kw.get("kind", "user"), kw.get("method", "sso")
    grants = (Grant(role, "infra", environment=environment),)
    actor = kw.get("actor", pid)
    identity = Identity(kind, pid, pid.title(), actor, method, grants, owner=kw.get("owner"))
    return {HEADER: identity.encode()}


@pytest.fixture
async def cloud(infra):
    infra.hub.lend["az1"] = AZURE
    infra.hub.compliance = True
    await infra.synced()
    started = infra.started = []
    runs = infra.app.state.runs

    def start_apply(plan) -> None:  # the run, as far as these rules care
        started.append((plan.id, plan.status))
        runs.release(plan.environment_id)

    runs.start_apply = start_apply
    return infra


async def environment(cloud, name: str = "prod") -> dict:
    answer = await cloud.client.post(
        "/api/infra/environments",
        json={"service": "shop", "name": name, "account_id": "az1", "region": "westeurope"},
    )
    assert answer.status_code == 201, answer.text
    return answer.json()


async def ready_plan(cloud, env_id: str) -> str:
    plan_id = uuid.uuid4().hex
    async with cloud.app.state.sessionmaker() as session:
        session.add(
            Plan(
                id=plan_id,
                environment_id=env_id,
                status="ready",
                definitions=[],
                code={},
                changes=[{"action": "create", "key": "web"}],
                output=[],
                planfile=b"sealed",
                created_at=NOW,
            )
        )
        await session.commit()
    return plan_id


WHY = "Price change for the sale"


async def ask(cloud, name: str = "prod", **headers) -> tuple[dict, str]:
    """A ready plan applied with a compliance reason."""
    env = await environment(cloud, name)
    plan_id = await ready_plan(cloud, env["id"])
    url = f"/api/infra/plans/{plan_id}/apply"
    answer = await cloud.client.post(url, json={"reason": WHY}, headers=headers)
    assert answer.status_code == 200, answer.text
    return env, answer.json()


def records(cloud, action: str) -> list[dict]:
    return [r for r in cloud.hub.audit if r["action"] == action]


@pytest.mark.parametrize("case", ["off", "not protected"])
async def test_nothing_waits_outside_compliance_protected(cloud, case):
    if case == "off":
        cloud.hub.compliance = False
    _, plan = await ask(cloud, "prod" if case == "off" else "dev")
    assert plan["status"] == "applying" and plan["approval"] is None
    assert cloud.started == [(plan["id"], "applying")]
    assert records(cloud, "change_request") == []


async def test_a_protected_apply_waits_for_a_second_person(cloud):
    env, plan = await ask(cloud)
    assert plan["status"] == "approval" and cloud.started == []
    approval = plan["approval"]
    assert (approval["requested_by"], approval["decision"]) == ("Tester", None)
    assert approval["expires_at"] == "2026-12-08T10:00:00+00:00"
    assert approval["mine"] is True and approval["can_decide"] is False
    [request] = records(cloud, "change_request")
    assert (request["actor"], request["outcome"], request["message"]) == (
        "tester",
        "succeeded",
        "Waiting for a second person.",
    )
    assert (request["details"]["plan"], request["details"]["reason"]) == (plan["id"], WHY)
    assert approval["requester_reason"] == WHY
    [notice] = cloud.hub.notices
    assert notice["title"] == "Tester asks for approval: apply to shop/prod"
    assert notice["environment"] == env["id"]
    shown = (await cloud.client.get(f"/api/infra/environments/{env['id']}")).json()
    assert shown["status"] == "approval"

    sam = who("sam", environment=env["id"])
    seen = (await cloud.client.get(f"/api/infra/plans/{plan['id']}", headers=sam)).json()
    assert seen["approval"]["mine"] is False and seen["approval"]["can_decide"] is True
    answer = await cloud.client.post(
        f"/api/infra/plans/{plan['id']}/approve", json={"reason": "Checked"}, headers=sam
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "applying"
    assert answer.json()["approval"]["decided_by"] == "Sam"
    assert cloud.started == [(plan["id"], "applying")]
    [change] = records(cloud, "infra_apply")
    assert change["actor"] == "tester"
    assert change["details"]["approved_by"] == "sam"
    assert (change["details"]["reason"], change["details"]["approver_reason"]) == (WHY, "Checked")
    [review] = records(cloud, "change_review")
    assert review["actor"] == "sam"
    assert review["details"] == {
        "request": plan["id"],
        "requester": "tester",
        "decision": "approved",
        "reason": "Checked",
    }
    again = await cloud.client.post(f"/api/infra/plans/{plan['id']}/approve", json={}, headers=sam)
    assert again.status_code == 409


async def test_who_may_not_decide(cloud):
    env, plan = await ask(cloud)
    other = await environment(cloud, "stage")
    refused = {
        "the requester": {},
        "the requester's other sign-in": who("u", "admin"),
        "a token": who("bot", environment=env["id"], kind="token"),
        "a viewer": who("vic", "viewer", env["id"]),
        "an operator elsewhere": who("eve", environment=other["id"]),
    }
    for case, headers in refused.items():
        for decision, body in (("approve", {}), ("reject", {"reason": "no"})):
            answer = await cloud.client.post(
                f"/api/infra/plans/{plan['id']}/{decision}", json=body, headers=headers
            )
            assert answer.status_code in (403, 404), (case, decision, answer.text)
    assert cloud.started == [] and records(cloud, "change_review") == []


async def test_reject_needs_a_reason(cloud):
    env, plan = await ask(cloud)
    sam = who("sam", environment=env["id"])
    url = f"/api/infra/plans/{plan['id']}/reject"
    assert (await cloud.client.post(url, json={}, headers=sam)).status_code == 422
    assert (await cloud.client.post(url, json={"reason": " "}, headers=sam)).status_code == 422
    answer = await cloud.client.post(url, json={"reason": "Not in the freeze"}, headers=sam)
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "cancelled"
    assert answer.json()["approval"]["decision"] == "rejected"
    assert answer.json()["approval"]["reason"] == "Not in the freeze"
    [review] = records(cloud, "change_review")
    assert (review["actor"], review["details"]["decision"]) == ("sam", "rejected")
    late = await cloud.client.post(f"/api/infra/plans/{plan['id']}/approve", json={}, headers=sam)
    assert late.status_code == 409 and cloud.started == []


async def test_the_requester_withdraws_with_cancel(cloud):
    _, plan = await ask(cloud)
    answer = await cloud.client.post(f"/api/infra/plans/{plan['id']}/cancel")
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "cancelled"
    assert answer.json()["approval"]["decision"] == "withdrawn"


async def test_a_token_asks_for_its_maker(cloud):
    """A token's request is its maker's: they see it as theirs and may not approve it."""
    token = who("tok1", kind="token", method="token", owner="sam")
    env, plan = await ask(cloud, **token)
    assert plan["status"] == "approval"
    sam = who("sam", environment=env["id"])
    seen = (await cloud.client.get(f"/api/infra/plans/{plan['id']}", headers=sam)).json()
    assert seen["approval"]["mine"] is True and seen["approval"]["can_decide"] is False
    url = f"/api/infra/plans/{plan['id']}/approve"
    assert (await cloud.client.post(url, json={}, headers=sam)).status_code == 403
    ann = who("ann", environment=env["id"])
    assert (await cloud.client.post(url, json={}, headers=ann)).status_code == 200
    assert cloud.started == [(plan["id"], "applying")]


async def test_only_the_requester_withdraws(cloud):
    env, plan = await ask(cloud)
    sam = who("sam", environment=env["id"])
    answer = await cloud.client.post(f"/api/infra/plans/{plan['id']}/cancel", headers=sam)
    assert answer.status_code == 403, answer.text
    shown = (await cloud.client.get(f"/api/infra/plans/{plan['id']}")).json()
    assert shown["status"] == "approval"


async def test_unprotecting_needs_an_admin_in_compliance_mode(cloud):
    env = await environment(cloud)
    assert env["protected"] is True
    url = f"/api/infra/environments/{env['id']}"
    sam = who("sam", environment=env["id"])
    assert (
        await cloud.client.patch(url, json={"protected": False}, headers=sam)
    ).status_code == 403
    cloud.hub.compliance = False
    answer = await cloud.client.patch(url, json={"protected": False}, headers=sam)
    assert answer.status_code == 200, answer.text


async def test_new_definitions_end_a_waiting_request(cloud):
    env, plan = await ask(cloud)
    block = {"key": "web", "type": "vm", "provider": "azure", "account_id": "az1",
             "region": "westeurope", "core": {"size": "s"}, "extras": {}, "links": []}  # fmt: skip
    url = f"/api/infra/environments/{env['id']}/definitions"
    assert (await cloud.client.put(url, json={"definitions": [block]})).status_code == 200
    shown = (await cloud.client.get(f"/api/infra/plans/{plan['id']}")).json()
    assert shown["status"] == "cancelled"
    sam = who("sam", environment=env["id"])
    late = await cloud.client.post(f"/api/infra/plans/{plan['id']}/approve", json={}, headers=sam)
    assert late.status_code == 409 and cloud.started == []


async def test_a_request_expires_after_a_day(cloud):
    env, plan = await ask(cloud)
    cloud.app.state.clock = lambda: NOW + timedelta(days=1, seconds=1)
    sam = who("sam", environment=env["id"])
    late = await cloud.client.post(f"/api/infra/plans/{plan['id']}/approve", json={}, headers=sam)
    assert late.status_code == 409
    await approvals.expire(cloud.app.state)
    await approvals.expire(cloud.app.state)  # once
    shown = (await cloud.client.get(f"/api/infra/plans/{plan['id']}")).json()
    assert shown["status"] == "cancelled" and shown["approval"]["decision"] == "expired"
    [review] = records(cloud, "change_review")
    assert (review["actor"], review["details"]["decision"]) == ("omnikrux", "expired")


async def test_break_glass_may_approve_and_it_is_flagged(cloud):
    _env, plan = await ask(cloud)
    root = who("root", "admin", method="break_glass")
    answer = await cloud.client.post(
        f"/api/infra/plans/{plan['id']}/approve", json={}, headers=root
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["approval"]["break_glass"] is True
    [change] = records(cloud, "infra_apply")
    [review] = records(cloud, "change_review")
    assert change["details"]["approver_sign_in"] == "break_glass"
    assert review["details"]["approver_sign_in"] == "break_glass"
    shown = (await cloud.client.get(f"/api/infra/plans/{plan['id']}")).json()
    assert shown["approval"]["break_glass"] is True


async def test_an_ordinary_approval_is_not_flagged(cloud):
    env, plan = await ask(cloud)
    sam = who("sam", environment=env["id"])
    answer = await cloud.client.post(f"/api/infra/plans/{plan['id']}/approve", json={}, headers=sam)
    assert answer.json()["approval"]["break_glass"] is False
    [change] = records(cloud, "infra_apply")
    assert "approver_sign_in" not in change["details"]


@pytest.mark.parametrize("now", ["viewer only", "gone", "another environment"])
async def test_a_requester_who_lost_access_ends_the_request(cloud, now):
    env, plan = await ask(cloud)
    cloud.hub.people["u"] = {  # the requester, "tester"
        "viewer only": [{"role": "viewer", "app": "infra", "environment": env["id"]}],
        "gone": None,
        "another environment": [{"role": "operator", "app": "infra", "environment": "other"}],
    }[now]
    sam = who("sam", environment=env["id"])
    url = f"/api/infra/plans/{plan['id']}/approve"
    answer = await cloud.client.post(url, json={}, headers=sam)
    assert answer.status_code == 409, answer.text
    assert answer.json()["detail"]["message"] == "The requester no longer has access."
    assert cloud.started == [] and records(cloud, "infra_apply") == []
    assert cloud.hub.asked[-1] == "u"
    [review] = records(cloud, "change_review")
    assert (review["actor"], review["details"]["decision"]) == ("sam", "no_access")
    assert review["message"] == "The requester no longer has access."
    shown = (await cloud.client.get(f"/api/infra/plans/{plan['id']}")).json()
    assert shown["status"] == "cancelled"
    assert (shown["approval"]["decision"], shown["approval"]["decided_by"]) == ("no_access", "Sam")
    assert "requested_as" not in shown["approval"]
    assert (await cloud.client.post(url, json={}, headers=sam)).status_code == 409


async def test_a_state_buckets_requester_still_needs_admin(cloud):
    env, plan = await ask(cloud)
    async with cloud.app.state.sessionmaker() as session:
        (await session.get(Environment, env["id"])).service = STATE_SERVICE
        await session.commit()
    cloud.hub.people["u"] = [{"role": "operator", "app": "infra"}]  # the requester, lowered
    sam = who("sam", "admin", environment=env["id"])
    url = f"/api/infra/plans/{plan['id']}/approve"
    answer = await cloud.client.post(url, json={}, headers=sam)
    assert answer.status_code == 409, answer.text
    assert answer.json()["detail"]["message"] == "The requester no longer has access."
    assert cloud.started == []


@pytest.mark.parametrize(
    ("now", "status"), [("live", 200), ("revoked or expired", 409), ("maker lost the role", 409)]
)
async def test_a_token_requester_is_checked_as_the_token(cloud, now, status):
    """X60: a token's request is approved once the hub answers for that token, never its maker."""
    token = who("tok1", kind="token", method="token", owner="sam", actor="token ci")
    env, plan = await ask(cloud, **token)
    if now != "live":  # the hub answers None for a revoked or expired token
        cloud.hub.people["tok1"] = None if now == "revoked or expired" else []
    ann = who("ann", environment=env["id"])
    answer = await cloud.client.post(f"/api/infra/plans/{plan['id']}/approve", json={}, headers=ann)
    assert answer.status_code == status, answer.text
    assert cloud.hub.asked == ["tok1"]
    assert cloud.started == ([(plan["id"], "applying")] if status == 200 else [])


async def test_a_requester_check_the_hub_cannot_answer_leaves_the_request(cloud):
    env, plan = await ask(cloud)
    cloud.hub.people = "down"
    sam = who("sam", environment=env["id"])
    url = f"/api/infra/plans/{plan['id']}/approve"
    assert (await cloud.client.post(url, json={}, headers=sam)).status_code == 503
    shown = (await cloud.client.get(f"/api/infra/plans/{plan['id']}")).json()
    assert shown["status"] == "approval" and records(cloud, "change_review") == []
    cloud.hub.people = {}
    assert (await cloud.client.post(url, json={}, headers=sam)).status_code == 200
    assert cloud.started == [(plan["id"], "applying")]


async def test_break_glass_applies_at_once_and_says_so(cloud):
    _, plan = await ask(cloud, **who("root", "admin", method="break_glass"))
    assert plan["status"] == "applying"
    [change] = records(cloud, "infra_apply")
    assert change["details"]["approval"] == "break-glass, no second person"
    [notice] = cloud.hub.notices
    assert notice["level"] == "warning"


async def test_an_unknown_switch_refuses(cloud):
    cloud.hub.compliance = None  # the hub can't answer
    env = await environment(cloud)
    plan_id = await ready_plan(cloud, env["id"])
    answer = await cloud.client.post(f"/api/infra/plans/{plan_id}/apply", json={})
    assert answer.status_code == 503
    shown = (await cloud.client.get(f"/api/infra/plans/{plan_id}")).json()
    assert shown["status"] == "ready" and cloud.started == []
    assert records(cloud, "infra_apply") == []


async def test_the_versioned_api_waits_too(cloud):
    env = await environment(cloud)
    plan_id = await ready_plan(cloud, env["id"])
    answer = await cloud.client.post(f"/api/infra/v1/plans/{plan_id}/apply", json={"reason": WHY})
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "approval" and cloud.started == []
    shown = await cloud.client.get(f"/api/infra/v1/plans/{plan_id}")
    assert shown.status_code == 200 and shown.json()["status"] == "approval"


@pytest.mark.parametrize("by", ["person", "token"])
async def test_a_request_kept_before_x58(cloud, by):
    """Older rows name only the person (`requested_by_id`), not a token's own id, and token
    names are not unique: a person's is checked as them, a token's can't be checked, so it ends."""
    token = who("tok1", kind="token", method="token", owner="sam", actor="token ci")
    env, plan = await ask(cloud, **(token if by == "token" else {}))
    async with cloud.app.state.sessionmaker() as session:
        row = await session.get(Plan, plan["id"])
        row.approval = {k: v for k, v in row.approval.items() if k != "requested_as"}
        await session.commit()
    ann = who("ann", environment=env["id"])
    answer = await cloud.client.post(f"/api/infra/plans/{plan['id']}/approve", json={}, headers=ann)
    if by == "person":
        assert answer.status_code == 200, answer.text
        assert cloud.hub.asked == ["u"] and cloud.started == [(plan["id"], "applying")]
    else:
        assert answer.status_code == 409
        assert answer.json()["detail"]["message"] == "The requester no longer has access."
        assert cloud.hub.asked == [] and cloud.started == []
        [review] = records(cloud, "change_review")
        assert review["details"]["decision"] == "no_access"
